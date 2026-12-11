"""Concurrent message dispatch: one slow message never blocks others.

Evidence (2026-12-10 06:59): the daemon handled messages serially, so a
slow vision call or image-download retry queued every later message;
repeated deploys/restarts compounded the stall. Rules:
- each message runs on a bounded thread pool, independent of others;
- messages from the same customer keep their order (per-customer lock);
- a first-response timer fires if no reply lands within the budget;
- after a restart, unreplied inbox messages are dispatched immediately.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor


class MessageDispatcher:
    def __init__(self, handler, first_response=None, workers: int = 8,
                 first_response_seconds: float = 3.0):
        self.handler = handler
        self.first_response = first_response
        self.first_response_seconds = first_response_seconds
        self._pool = ThreadPoolExecutor(max_workers=workers)
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._replied: set[str] = set()
        self._seen: set[str] = set()
        self._replied_guard = threading.Lock()
        self.errors: list[tuple[str, Exception]] = []

    def _customer_lock(self, customer: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(customer, threading.Lock())

    def mark_replied(self, message_id: str) -> None:
        with self._replied_guard:
            self._replied.add(str(message_id))

    def _first_response_timer(self, msg: dict) -> None:
        time.sleep(self.first_response_seconds)
        mid = str(msg.get("message_id", ""))
        with self._replied_guard:
            if mid in self._replied:
                return
        if self.first_response:
            try:
                self.first_response(msg)
            except Exception as e:  # noqa: BLE001
                self.errors.append((mid, e))

    def submit(self, msg: dict):
        mid = str(msg.get("message_id", ""))
        customer = str(msg.get("from_user_id", ""))
        # Duplicate-submit dedupe (self-test 2026-12-11 S11): the
        # same message_id submitted twice (restart catch-up racing
        # the poll loop, or a redelivered update) must produce one
        # customer-visible reply stream, not two handler runs.
        with self._replied_guard:
            if mid and mid in self._seen:
                return None
            if mid:
                self._seen.add(mid)
        if self.first_response:
            threading.Thread(target=self._first_response_timer, args=(msg,),
                             daemon=True).start()

        def _run():
            with self._customer_lock(customer):
                try:
                    self.handler(msg)
                except Exception as e:  # noqa: BLE001
                    self.errors.append((mid, e))
                finally:
                    self.mark_replied(mid)

        return self._pool.submit(_run)

    def shutdown(self, wait: bool = True) -> None:
        self._pool.shutdown(wait=wait)
