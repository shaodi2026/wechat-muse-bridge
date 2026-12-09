"""Command-line interface.

Subcommands:
  qrcode     fetch a login QR code (prints id + URL)
  login      wait for scan confirmation, save session (0600)
  bind       open the owner-binding window (first sender becomes Owner)
  poll       run the daemon loop (long-poll + reply)
  send       send one text message
  proactive  send a proactive push (needs cached context_token)
  health     health check with exit code 0/1/2
  stats      queue + access + license summary
  approve    approve a pending sender (from CLI/main chat only)
  license    activate <key> | status
  demo       offline demo against the built-in mock gateway
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from .daemon import BridgeDaemon, EchoHandler, LlmHandler
from .health import check_health
from .ilink import IlinkClient, IlinkConfig, IlinkError, QrStatus
from .license import LicenseError, LicenseManager
from .queue import MessageQueue
from .security import AccessControl, AuditLog, SessionStore

PAY_URL_MONTHLY = os.environ.get(
    "WMB_PAY_URL_PERSONAL_MONTHLY", "https://dishaodev.gumroad.com/l/wechat-muse-bridge-pro-personal-monthly")
PAY_URL_LIFETIME = os.environ.get(
    "WMB_PAY_URL_PERSONAL_LIFETIME", "https://dishaodev.gumroad.com/l/wechat-muse-bridge-pro-personal-lifetime")
PAY_URL_BUSINESS = os.environ.get(
    "WMB_PAY_URL_BUSINESS", "https://dishaodev.gumroad.com/l/wechat-muse-bridge-business-lifetime")
PAY_URL_ENTERPRISE = os.environ.get(
    "WMB_PAY_URL_ENTERPRISE", "https://dishaodev.gumroad.com/l/wechat-muse-bridge-enterprise-lifetime")


def _data_dir(args) -> str:
    return args.data_dir or os.environ.get("WMB_DATA_DIR", "./data")


def _client(args, store: SessionStore) -> IlinkClient:
    session = store.load()
    config = IlinkConfig(base_url=(session or {}).get("base_url") or IlinkConfig().base_url)
    if getattr(args, "base_url", ""):
        config.base_url = args.base_url
    client = IlinkClient(config)
    if session:
        client.bot_token = session["bot_token"]
        client.account_id = session.get("account_id", "")
        client.login_at = float(session.get("saved_at") or 0)
    return client


def _parts(args):
    d = _data_dir(args)
    store = SessionStore(d)
    client = _client(args, store)
    return (d, store, client, MessageQueue(d), AccessControl(d),
            AuditLog(d), LicenseManager(d))


def _save_qrcode_png(qr: dict, out_path: str) -> str:
    """Save the QR image as PNG when the gateway returns image content.

    qrcode_img_content may be an image URL or a data: URI; both are
    fetched/decoded to PNG bytes. When it is plain text content instead,
    the content is written next to the target as .txt for the user to
    render with any QR tool (documented fallback).
    """
    import base64 as _b64
    import urllib.request as _urlreq
    img = qr.get("qrcode_img_content") or qr.get("qrcode_url") or ""
    data = b""
    if img.startswith("data:"):
        try:
            data = _b64.b64decode(img.split(",", 1)[1])
        except Exception:
            data = b""
    elif img.startswith(("http://", "https://")):
        try:
            with _urlreq.urlopen(img, timeout=30) as resp:
                data = resp.read()
        except Exception:
            data = b""
    if data:
        with open(out_path, "wb") as fh:
            fh.write(data)
        return f"二维码图片已保存: {out_path}（用微信扫码）"
    txt_path = out_path.rsplit(".", 1)[0] + ".txt"
    with open(txt_path, "w", encoding="utf-8") as fh:
        fh.write(img or qr.get("qrcode_id", ""))
    return (f"网关未返回图片内容，已把二维码内容写入 {txt_path}，"
            "可用任意二维码工具渲染后扫码；或打开上方链接扫码。")


def cmd_qrcode(args) -> int:
    _, store, client, *_ = _parts(args)
    qr = client.fetch_qrcode()
    print(f"qrcode_id: {qr['qrcode_id']}")
    if qr.get("qrcode_img_content"):
        print(f"qrcode_img_content: {qr['qrcode_img_content']}")
    if qr["qrcode_url"]:
        print(f"qrcode_url: {qr['qrcode_url']}")
    print(_save_qrcode_png(qr, args.out))
    print("用微信扫码后运行: wechat-muse-bridge login --qrcode-id " + qr["qrcode_id"])
    return 0


def cmd_login(args) -> int:
    _, store, client, *_ = _parts(args)
    qid = args.qrcode_id
    if not qid:
        qid = client.fetch_qrcode()["qrcode_id"]
        print(f"qrcode_id: {qid}（请用微信扫码）")

    def on_status(status: QrStatus):
        print(f"状态: {status.value}")

    result = client.wait_for_login(qid, on_status=on_status)
    store.save(result.bot_token, result.base_url, result.account_id)
    print(f"登录成功，account_id: {result.account_id}")
    print("下一步: wechat-muse-bridge bind，然后在 10 分钟内给机器人发一条消息完成绑定")
    return 0


def cmd_bind(args) -> int:
    _, _, _, _, access, _, licenses = _parts(args)
    if access.owner:
        print(f"已绑定 Owner: {access.owner}")
        return 0
    access.open_bind_window(seconds=args.window)
    print(f"绑定窗口已打开（{args.window} 秒）。请在窗口内给机器人发一条任意消息，"
          "第一个发信人将成为 Owner。")
    print("提示：绑定窗口保存在当前进程内，请随后运行 poll 守护进程完成绑定。")
    return 0


def cmd_poll(args) -> int:
    _, _, client, queue, access, audit, licenses = _parts(args)
    if not client.bot_token:
        print("未登录：先运行 qrcode + login", file=sys.stderr)
        return 2
    if not access.owner:
        access.open_bind_window(seconds=600)
        print("未绑定 Owner：已自动打开 10 分钟绑定窗口，请给机器人发一条消息。")
    if args.echo:
        handler = EchoHandler()
    elif args.llm:
        handler = LlmHandler()
    else:
        from .daemon import RouterHandler
        from .plugins.registry import build_router
        from .provider import default_provider
        router = build_router(_data_dir(args), licenses=licenses,
                              pay_urls={"monthly": PAY_URL_MONTHLY,
                                        "lifetime": PAY_URL_LIFETIME,
                                        "business": PAY_URL_BUSINESS,
                                        "enterprise": PAY_URL_ENTERPRISE})
        handler = RouterHandler(router, data_dir=_data_dir(args),
                                provider=default_provider(),
                                media_fetcher=client.download_media,
                                access=access)
    call_session = getattr(handler, "router", None)
    call_session = getattr(call_session, "call_session", None)
    audio_path = os.environ.get("WMB_CALL_AUDIO_FILE", "")
    audio_source = None
    if audio_path:
        from .plugins.call_analysis import FileAudioSource
        audio_source = FileAudioSource(audio_path)
    daemon = BridgeDaemon(client, queue, access, audit, handler, licenses=licenses,
                          pay_url_monthly=PAY_URL_MONTHLY,
                          pay_url_lifetime=PAY_URL_LIFETIME,
                          pay_url_business=PAY_URL_BUSINESS,
                          pay_url_enterprise=PAY_URL_ENTERPRISE,
                          call_session=call_session,
                          audio_source=audio_source)
    print("守护进程启动（Ctrl+C 停止）")
    try:
        daemon.run_forever(max_cycles=args.max_cycles)
    except KeyboardInterrupt:
        print("已停止")
    print(json.dumps(daemon.stats, ensure_ascii=False))
    return 0


def cmd_send(args) -> int:
    _, _, client, *_ = _parts(args)
    result = client.send_text(args.to, args.text)
    print(f"sent: {result.message_id}")
    return 0


def cmd_proactive(args) -> int:
    _, _, client, queue, access, audit, licenses = _parts(args)
    if licenses and not licenses.pro_enabled("proactive_briefing"):
        print("Pro 功能（主动推送）在试用期/订阅内可用。")
        print(licenses.status_text(PAY_URL_MONTHLY, PAY_URL_LIFETIME, PAY_URL_BUSINESS, PAY_URL_ENTERPRISE))
        return 1
    result = client.proactive_text(args.to, args.text)
    print(f"pushed: {result.message_id}")
    return 0


def cmd_health(args) -> int:
    _, store, client, queue, *_ = _parts(args)
    report = check_health(client, queue, store, probe=not args.no_probe)
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    return report.exit_code


def cmd_stats(args) -> int:
    _, _, _, queue, access, _, licenses = _parts(args)
    out = {
        "queue": queue.stats(),
        "owner": access.owner,
        "allow_from": access.allow_from,
        "pending": access.pending,
        "license": licenses.entitlement().__dict__,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_approve(args) -> int:
    _, _, _, _, access, _, _ = _parts(args)
    if access.approve(args.sender):
        print(f"已批准: {args.sender}")
    else:
        print(f"无需批准（已在白名单）: {args.sender}")
    return 0


def cmd_license(args) -> int:
    _, _, _, _, _, _, licenses = _parts(args)
    if args.action == "activate":
        try:
            payload = licenses.activate(args.key)
        except LicenseError as e:
            print(f"激活失败: {e}", file=sys.stderr)
            return 1
        print(f"激活成功: {payload.kind} (id={payload.license_id})")
        return 0
    if args.action == "scenario":
        if args.key:
            try:
                licenses.set_scenario(args.key)
            except LicenseError as e:
                print(f"错误: {e}", file=sys.stderr)
                return 1
            print(f"使用场景已设为: {args.key}（个人/商家/企业自选，不强制）")
        else:
            print(f"当前场景: {licenses.scenario()}")
        return 0
    print(licenses.status_text(PAY_URL_MONTHLY, PAY_URL_LIFETIME, PAY_URL_BUSINESS, PAY_URL_ENTERPRISE))
    return 0


def cmd_demo(args) -> int:
    """Offline end-to-end demo against the built-in mock gateway."""
    from .mock_server import MockIlinkServer

    server = MockIlinkServer()
    base = server.start()
    try:
        d = _data_dir(args)
        store = SessionStore(d)
        client = IlinkClient(IlinkConfig(base_url=base))
        qr = client.fetch_qrcode()
        print(f"[demo] qrcode_id: {qr['qrcode_id']}")
        result = client.wait_for_login(qr["qrcode_id"], interval=0.05)
        store.save(result.bot_token, result.base_url, result.account_id)
        print(f"[demo] 登录成功 account_id={result.account_id}")
        queue, access, audit = MessageQueue(d), AccessControl(d), AuditLog(d)
        licenses = LicenseManager(d)
        access.open_bind_window(seconds=600)
        from .merge import BurstMerger
        import time as _time
        daemon = BridgeDaemon(client, queue, access, audit, EchoHandler(),
                              licenses=licenses,
                              merger=BurstMerger(window_seconds=0.1))
        server.push_inbound("owner-wx", "你好")
        daemon.poll_once()
        daemon.process_pending()
        server.push_inbound("owner-wx", "帮我记一下")
        server.push_inbound("owner-wx", "明天下午三点开会")
        daemon.poll_once()
        daemon.process_pending()
        _time.sleep(0.15)
        daemon.process_pending()
        server.push_inbound("owner-wx", "那个图上的字去掉")
        daemon.poll_once()
        daemon.process_pending()
        _time.sleep(0.15)
        daemon.process_pending()
        server.push_inbound("stranger-wx", "在吗")
        daemon.poll_once()
        daemon.process_pending()
        _time.sleep(0.15)
        daemon.process_pending()
        for msg in server.outbound:
            text = msg["item_list"][0]["text_item"]["text"]
            print(f"[demo] 机器人回复 -> {msg['to_user_id']}: {text}")
        print(f"[demo] owner={access.owner} pending={list(access.pending)}")
        print(f"[demo] stats={daemon.stats}")
        print(licenses.status_text(PAY_URL_MONTHLY, PAY_URL_LIFETIME, PAY_URL_BUSINESS, PAY_URL_ENTERPRISE))
        return 0
    finally:
        server.stop()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="wechat-muse-bridge",
                                description="把 Muse 个人助理接入微信（官方 iLink 通道）")
    p.add_argument("--data-dir", default="", help="数据目录（默认 ./data 或 $WMB_DATA_DIR）")
    p.add_argument("--base-url", default="", help="iLink 网关地址（默认官方网关）")
    sub = p.add_subparsers(dest="cmd", required=True)
    qc = sub.add_parser("qrcode", help="获取登录二维码（保存 PNG）")
    qc.add_argument("--out", default="qrcode.png", help="二维码 PNG 输出路径")
    lg = sub.add_parser("login", help="等待扫码确认并保存会话")
    lg.add_argument("--qrcode-id", default="")
    bd = sub.add_parser("bind", help="打开 Owner 绑定窗口")
    bd.add_argument("--window", type=int, default=600)
    pl = sub.add_parser("poll", help="运行守护进程")
    pl.add_argument("--llm", action="store_true", help="用 OpenAI 兼容接口 handler")
    pl.add_argument("--echo", action="store_true", help="用 echo 演示 handler（默认走插件路由）")
    pl.add_argument("--max-cycles", type=int, default=0)
    sd = sub.add_parser("send", help="发送一条文本")
    sd.add_argument("--to", required=True)
    sd.add_argument("--text", required=True)
    pr = sub.add_parser("proactive", help="主动推送（Pro）")
    pr.add_argument("--to", required=True)
    pr.add_argument("--text", required=True)
    hl = sub.add_parser("health", help="健康检查（退出码 0/1/2）")
    hl.add_argument("--no-probe", action="store_true")
    sub.add_parser("stats", help="队列/白名单/许可证汇总")
    ap = sub.add_parser("approve", help="批准待批名单中的发信人")
    ap.add_argument("sender")
    lc = sub.add_parser("license", help="许可证管理")
    lc.add_argument("action", choices=["activate", "status", "scenario"])
    lc.add_argument("key", nargs="?", default="")
    sub.add_parser("demo", help="离线演示（内置 mock 网关）")
    return p


_COMMANDS = {
    "qrcode": cmd_qrcode, "login": cmd_login, "bind": cmd_bind,
    "poll": cmd_poll, "send": cmd_send, "proactive": cmd_proactive,
    "health": cmd_health, "stats": cmd_stats, "approve": cmd_approve,
    "license": cmd_license, "demo": cmd_demo,
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return _COMMANDS[args.cmd](args)
    except IlinkError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
