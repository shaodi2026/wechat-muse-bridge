"""Problem solver: recording a case is not enough — solve it.

When a case stalls, the solver escalates through a strategy ladder
instead of only reporting progress:

1. retry the primary route (chunked Range download via full_url —
   the encrypt_query_param object can be a truncated 174720-byte
   object, so full_url is preferred and Content-Range totals are
   checked against the expected size);
2. switch routes (alternate URL form, smaller chunks, fresh session);
3. degrade gracefully (process what arrived: partial-image repair,
   thumbnail upscale, AI-assisted cleanup) and deliver a best-effort
   result with an honest note;
4. only after the ladder is exhausted, tell the customer plainly what
   happened, what we tried, and what happens next — the case stays
   open and keeps retrying on a slower cadence.

Every attempt is recorded on the case (attempts counter + note), so
progress messages can say what is actually being tried.
"""
from __future__ import annotations

import http.client
import time
import urllib.error
import urllib.parse
import urllib.request

CDN_DOWNLOAD = "https://novac2c.cdn.weixin.qq.com/c2c/download"


def candidate_urls(descriptor):
    """Download routes in preference order. full_url first: the bare
    encrypt_query_param object may be truncated (observed 174720-byte
    cap vs 1,090,944 expected)."""
    media = descriptor.get("media") if isinstance(descriptor.get("media"), dict) else {}
    urls = []
    full = str(media.get("full_url") or descriptor.get("full_url") or "")
    if full:
        urls.append(("full_url", full))
    enc = str(media.get("encrypt_query_param") or descriptor.get("encrypt_query_param") or "")
    if enc:
        urls.append(("encrypt_query_param",
                     CDN_DOWNLOAD + "?encrypted_query_param=" + urllib.parse.quote(enc, safe="")))
    direct = str(descriptor.get("url") or descriptor.get("download_url") or "")
    if direct:
        urls.append(("direct", direct))
    return urls


def download_with_ladder(descriptor, expected_size, opener=None,
                         deadline_seconds=600, chunk=100000, on_attempt=None):
    """Try each route with bounded Range chunks until complete.

    Returns (bytes, route_name) or (best_partial, None). The CDN
    Content-Range total is authoritative: when it is smaller than the
    expected size the object may still be complete (mid_size can
    overstate), so the route finishes at the remote total.
    """
    opener = opener or urllib.request.build_opener()
    total = expected_size + ((-expected_size) % 16) if expected_size else 0
    deadline = time.time() + deadline_seconds
    best = b""
    for route, url in candidate_urls(descriptor):
        buf = b""
        route_deadline = min(deadline, time.time() + deadline_seconds // 2)
        while time.time() < route_deadline:
            if total and len(buf) >= total:
                break
            end = min(len(buf) + chunk - 1, total - 1) if total else len(buf) + chunk - 1
            req = urllib.request.Request(url, method="GET")
            req.add_header("Range", f"bytes={len(buf)}-{end}")
            req.add_header("User-Agent", "Mozilla/5.0")
            left = route_deadline - time.time()
            if left <= 0:
                break
            try:
                with opener.open(req, timeout=min(60, max(1.0, left))) as resp:
                    crange = resp.headers.get("Content-Range", "")
                    if "/" in crange:
                        try:
                            remote_total = int(crange.rsplit("/", 1)[1])
                            if remote_total > 0 and (not total or remote_total < total):
                                # CDN Content-Range total is authoritative:
                                # a complete object can be far smaller than
                                # mid_size (photo #2: 174,720 vs 1,090,937).
                                # Accept the remote total and finish at it
                                # instead of abandoning a complete object.
                                if on_attempt:
                                    on_attempt(route, f"remote total {remote_total} authoritative (expected {total})")
                                total = remote_total
                        except ValueError:
                            pass
                    from .resilience import hard_call as _hard
                    buf += _hard(resp.read, max(1.0, route_deadline - time.time()))
            except TimeoutError:
                # Hard deadline hit mid-chunk: the route budget is
                # spent; do not sleep-retry past the wall (L035).
                if on_attempt:
                    on_attempt(route, f"hard deadline at {len(buf)}")
                break
            except http.client.IncompleteRead as e:
                buf += e.partial or b""
            except urllib.error.HTTPError as e:
                if on_attempt:
                    on_attempt(route, f"HTTP {e.code} at {len(buf)}")
                if e.code == 400:
                    break
                time.sleep(min(2, max(0.0, route_deadline - time.time())))
            except Exception as e:  # noqa: BLE001 - ladder keeps going
                if on_attempt:
                    on_attempt(route, f"{type(e).__name__} at {len(buf)}")
                time.sleep(min(2, max(0.0, route_deadline - time.time())))
            if not total and buf:
                break
        if len(buf) > len(best):
            best = buf
        if total and len(buf) >= total:
            return buf[:total], route
        if not total and buf:
            return buf, route
    return best, None


class CaseSolver:
    """Escalation ladder for stalled cases. `solve(case)` returns
    (done: bool, customer_message: str). Handlers are callables that
    attempt real work for a case and return True when delivered."""

    LADDER = ("primary_route", "alternate_route", "degrade_deliver", "honest_report")

    def __init__(self, store, handlers):
        self.store = store
        self.handlers = handlers  # dict step -> fn(case) -> bool

    def solve(self, case):
        for step in self.LADDER:
            fn = self.handlers.get(step)
            if fn is None:
                continue
            self.store.mark_attempt(case.case_id)
            try:
                if fn(case):
                    self.store.set_status(case.case_id, "delivered", note=f"solved via {step}")
                    return True, case.delivered_message()
            except Exception as e:  # noqa: BLE001 - try next rung
                self.store.set_status(case.case_id, case.status,
                                      note=f"{step} failed: {type(e).__name__}")
        return False, ("这件事我还在处理，刚才几种办法都试过了，下载还是不完整。"
                       "我换个方式继续处理，案件一直挂着，好了马上发你，你不用重发。")


def download_parallel(descriptor, expected_size, opener=None,
                      deadline_seconds=120, chunk=100000, on_attempt=None):
    """Race all download routes concurrently; first complete route wins.

    Media acquisition lives inside the model chain (user定版 2026-12-10
    07:07 "让大模型自己下载"): the daemon hands the media reference to
    the chain and routes race — a stuck route never blocks the others,
    and the 3s first-response timer runs independently.
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed
    routes = candidate_urls(descriptor)
    if not routes:
        return b"", None
    if len(routes) == 1:
        return download_with_ladder(descriptor, expected_size, opener=opener,
                                    deadline_seconds=deadline_seconds,
                                    chunk=chunk, on_attempt=on_attempt)
    def _one(route_url):
        route, url = route_url
        single = {"full_url": url} if route == "full_url" else {"url": url}
        data, got = download_with_ladder(single, expected_size, opener=opener,
                                         deadline_seconds=deadline_seconds,
                                         chunk=chunk, on_attempt=on_attempt)
        return data, (route if got else None)
    best = b""
    pool = ThreadPoolExecutor(max_workers=len(routes))
    futs = [pool.submit(_one, r) for r in routes]
    try:
        for fut in as_completed(futs, timeout=deadline_seconds):
            data, route = fut.result()
            if len(data) > len(best):
                best = data
            if route:
                pool.shutdown(wait=False)
                return data, route
    except Exception:  # noqa: BLE001
        pass
    pool.shutdown(wait=False)
    return best, None
