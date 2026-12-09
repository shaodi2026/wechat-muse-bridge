"""Local mock benchmarks for wechat-muse-bridge.

All numbers are measured against the bundled mock iLink server on this
machine ("本地 mock 实测" / local mock measurements). They say nothing
about the real WeChat gateway latency.

Run: PYTHONPATH=src python3 benchmarks/bench.py
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wechat_muse_bridge import aes  # noqa: E402
from wechat_muse_bridge.ilink import IlinkClient, IlinkConfig  # noqa: E402
from wechat_muse_bridge.license import LicenseManager  # noqa: E402
from wechat_muse_bridge.merge import BurstMerger  # noqa: E402
from wechat_muse_bridge.mock_server import MockIlinkServer  # noqa: E402
from wechat_muse_bridge.plugins import gif, office  # noqa: E402
from wechat_muse_bridge.plugins.registry import build_router  # noqa: E402
from wechat_muse_bridge.queue import MessageQueue, QueuedMessage  # noqa: E402
from wechat_muse_bridge.router import Context  # noqa: E402
from wechat_muse_bridge.merge import MergedTurn  # noqa: E402


def bench_poll_throughput(n=2000):
    server = MockIlinkServer()
    base = server.start()
    try:
        client = IlinkClient(IlinkConfig(base_url=base))
        qr = client.fetch_qrcode()
        client.wait_for_login(qr["qrcode_id"], interval=0.005)
        for i in range(n):
            server.push_inbound("u1", f"msg {i}")
        start = time.perf_counter()
        got = 0
        while got < n:
            msgs = client.get_updates()
            got += len(msgs)
        elapsed = time.perf_counter() - start
        return n / elapsed
    finally:
        server.stop()


def bench_merge_latency():
    now = [0.0]
    merger = BurstMerger(window_seconds=0.05, max_batch=2000, clock=lambda: now[0])
    start = time.perf_counter()
    for i in range(1000):
        merger.add(QueuedMessage(msg_id=str(i), sender="u", text="x"))
    now[0] += 1
    turns = merger.poll()
    elapsed = time.perf_counter() - start
    assert turns and len(turns[0].messages) == 1000
    return elapsed * 1000  # ms for 1000 messages


def bench_queue_recovery(n=5000):
    with tempfile.TemporaryDirectory() as d:
        q = MessageQueue(d)
        for i in range(n):
            q.enqueue(QueuedMessage(msg_id=f"m{i}", sender="u", text="x" * 40))
        start = time.perf_counter()
        q2 = MessageQueue(d)
        pending = q2.pending()
        elapsed = time.perf_counter() - start
        assert len(pending) == n
        return elapsed


def bench_aes_throughput():
    key = bytes(range(16))
    data = bytes(1024 * 256)
    start = time.perf_counter()
    aes.encrypt_ecb(key, data)
    elapsed = time.perf_counter() - start
    return len(data) / elapsed / 1024  # KiB/s


def bench_gif():
    start = time.perf_counter()
    data = gif.text_gif("HELLO")
    elapsed = time.perf_counter() - start
    return elapsed * 1000, len(data)


def bench_csv_clean(rows=10000):
    lines = ["name,amount,note"]
    for i in range(rows):
        lines.append(f"user{i % 5000},{i % 5000}, note {i % 5000} ")
    text = "\n".join(lines)
    start = time.perf_counter()
    _, report = office.clean_csv(text)
    elapsed = time.perf_counter() - start
    return rows / elapsed, report["duplicates_removed"]


def bench_router():
    with tempfile.TemporaryDirectory() as d:
        licenses = LicenseManager(d)
        licenses.record_first_binding()
        router = build_router(d, licenses=licenses)
        turn = MergedTurn(sender="u", messages=[
            QueuedMessage(msg_id="1", sender="u", text="计算 6*7")])
        ctx = Context(sender="u", turn=turn, data_dir=d, licenses=licenses)
        start = time.perf_counter()
        for _ in range(500):
            router.dispatch(ctx)
        elapsed = time.perf_counter() - start
        return elapsed / 500 * 1000  # ms per dispatch


def bench_watermark():
    from wechat_muse_bridge.plugins import watermark as wm
    w, h = 320, 240
    pixels = [((x * 255) // w, (y * 255) // h, 128)
              for y in range(h) for x in range(w)]
    rect = wm.Rect(240, 200, 70, 32)
    for y in range(rect.y, rect.y + rect.h):
        for x in range(rect.x, rect.x + rect.w):
            pixels[y * w + x] = (255, 255, 255)
    start = time.perf_counter()
    wm.inpaint(pixels, w, h, rect)
    return (time.perf_counter() - start) * 1000


def bench_call_streaming(chunks=300):
    """Live co-pilot: synthetic chunk -> transcript + incremental
    analysis latency (mock transcriber, local)."""
    from wechat_muse_bridge.plugins import call_analysis as ca
    session = ca.CaptureSession(
        transcriber=ca.MockTranscriber(),
        analyzer=ca.IncrementalAnalyzer(["合同", "付款", "交付"]))
    session.request_start()
    session.confirm_consent()
    frames = [ca.synthesize_chunk(0, 2, "对方",
                                  f"第{i}段聊合同报价 {1000 + i} 元和付款安排")
              for i in range(chunks)]
    start = time.perf_counter()
    for frame in frames:
        session.feed(frame)
    elapsed = time.perf_counter() - start
    return elapsed / chunks * 1000, chunks / elapsed


def bench_call_recording(segments=120):
    """Recording analysis: 1-hour synthetic call -> full notes."""
    from wechat_muse_bridge.plugins import call_analysis as ca
    lines = [(i * 30, i * 30 + 25, "对方",
              f"第{i}段确认报价 {5000 + i} 元，下周三交付")
             for i in range(segments)]
    audio = ca.synthesize_audio(lines)
    start = time.perf_counter()
    notes = ca.analyze_recording(audio)
    elapsed = time.perf_counter() - start
    return elapsed * 1000, len(notes.key_numbers)


def bench_intent(n=2000):
    """Instant-reply intent understanding latency."""
    with tempfile.TemporaryDirectory() as d:
        licenses = LicenseManager(d)
        licenses.record_first_binding()
        router = build_router(d, licenses=licenses)
        samples = ["那个图上的字去掉", "杭州会不会下雨", "帮我弄一下",
                   "算一下 6*7", "你好", "怎么回她这句话", "花了 50 块"]
        start = time.perf_counter()
        for i in range(n):
            router.understand(samples[i % len(samples)])
        elapsed = time.perf_counter() - start
        return elapsed / n * 1000


def bench_advisor(n=500):
    """Forward advisor: analysis + 3 styled suggestions latency."""
    from wechat_muse_bridge.plugins import advisor
    samples = ["今天好累，不想说话", "周末一起看电影吗", "想你了",
               "对不起，昨天是我的错"]
    start = time.perf_counter()
    for i in range(n):
        text = samples[i % len(samples)]
        analysis = advisor.analyze_message(text)
        advisor.suggest_replies(analysis, text)
    elapsed = time.perf_counter() - start
    return elapsed / n * 1000


def main():
    print("wechat-muse-bridge benchmarks (local mock measurements / 本地 mock 实测)")
    rate = bench_poll_throughput()
    print(f"- mock long-poll throughput: {rate:,.0f} msg/s")
    ms = bench_merge_latency()
    print(f"- burst merge 1000 msgs: {ms:.1f} ms")
    rec = bench_queue_recovery()
    print(f"- queue crash recovery (5000 msgs): {rec * 1000:.1f} ms")
    kib = bench_aes_throughput()
    print(f"- AES-128-ECB encrypt throughput: {kib:,.0f} KiB/s")
    gif_ms, gif_bytes = bench_gif()
    print(f"- text GIF encode: {gif_ms:.1f} ms ({gif_bytes} bytes)")
    csv_rate, dups = bench_csv_clean()
    print(f"- CSV clean throughput: {csv_rate:,.0f} rows/s (dupes removed: {dups})")
    router_ms = bench_router()
    print(f"- router dispatch latency: {router_ms:.2f} ms/msg")
    wm_ms = bench_watermark()
    print(f"- watermark inpaint 320x240 (70x32 region): {wm_ms:.1f} ms")
    call_ms, call_rate = bench_call_streaming()
    print(f"- call co-pilot streaming (mock ASR): {call_ms:.2f} ms/chunk "
          f"({call_rate:,.0f} chunks/s)")
    rec_ms, rec_numbers = bench_call_recording()
    print(f"- 1h recording analysis: {rec_ms:.0f} ms "
          f"({rec_numbers} key numbers extracted)")
    intent_ms = bench_intent()
    print(f"- intent understanding latency: {intent_ms:.3f} ms/msg")
    advisor_ms = bench_advisor()
    print(f"- advisor analysis + 3 suggestions: {advisor_ms:.2f} ms")


if __name__ == "__main__":
    main()
