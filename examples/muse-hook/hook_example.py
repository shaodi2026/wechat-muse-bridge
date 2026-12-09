"""Minimal Muse-hook example: hand a WeChat turn to an external handler
via task/result JSON files, then read the result back.

In production the handler side is Muse itself (a scheduled task or hook
watching the task directory). Here a local function stands in for it.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from wechat_muse_bridge.provider import HookProvider  # noqa: E402


def fake_muse_handler(kind: str, payload):
    """Stand-in for the Muse side: write task file, read result file."""
    work = Path(tempfile.mkdtemp())
    task = {"id": "t1", "kind": kind, "payload": str(payload)}
    (work / "task-t1.json").write_text(json.dumps(task, ensure_ascii=False))
    # Muse side would process here; we simulate its result file.
    result = {"id": "t1", "text": f"已处理（{kind}）：{payload}"}
    (work / "result-t1.json").write_text(json.dumps(result, ensure_ascii=False))
    text = json.loads((work / "result-t1.json").read_text())["text"]
    return text.encode("utf-8") if kind == "image" else text


def main() -> None:
    provider = HookProvider(handler=fake_muse_handler)
    print(provider.chat("帮我总结这份会议纪要"))
    print(provider.image("一只橘猫在窗台上").decode("utf-8"))


if __name__ == "__main__":
    main()
