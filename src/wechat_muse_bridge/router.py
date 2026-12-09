"""Command router: plugin registry with free/Pro gating.

A plugin registers command prefixes (Chinese + English aliases). Incoming
turn text is matched against prefixes; the first match handles the turn.
Handlers return a Reply (text and/or media bytes). Pro-gated plugins check
entitlement through LicenseManager and return an upgrade prompt when locked.
Unmatched text falls through to the chat plugin.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .license import LicenseManager
from .merge import MergedTurn


@dataclass
class Reply:
    text: str = ""
    media: bytes = b""
    media_type: str = ""      # image | video | file
    filename: str = ""


@dataclass
class Plugin:
    name: str
    prefixes: tuple[str, ...]
    handler: object           # callable(ctx, arg) -> Reply | str | None
    pro: bool = False
    help_text: str = ""


@dataclass
class Context:
    sender: str
    turn: MergedTurn
    data_dir: str
    provider: object = None
    licenses: LicenseManager | None = None
    extra: dict = field(default_factory=dict)


class Router:
    def __init__(self, licenses: LicenseManager | None = None,
                 pay_urls: dict | None = None):
        self.plugins: list[Plugin] = []
        self.licenses = licenses
        self.pay_urls = pay_urls or {}
        self.fallback = None

    def register(self, plugin: Plugin) -> Plugin:
        self.plugins.append(plugin)
        return plugin

    def set_fallback(self, handler) -> None:
        self.fallback = handler

    def match(self, text: str) -> tuple[Plugin | None, str]:
        t = text.strip()
        for plugin in self.plugins:
            for prefix in plugin.prefixes:
                if t == prefix:
                    return plugin, ""
                if t.startswith(prefix + " ") or t.startswith(prefix + "：") or t.startswith(prefix + ":"):
                    return plugin, t[len(prefix):].strip(" ：:")
                if t.startswith(prefix) and len(prefix) >= 2 and not prefix.isascii():
                    return plugin, t[len(prefix):].strip(" ：:")
        return None, t

    def dispatch(self, ctx: Context) -> Reply:
        plugin, arg = self.match(ctx.turn.text)
        if plugin is None:
            if self.fallback:
                return self._wrap(self.fallback(ctx, ctx.turn.text))
            return Reply(text="")
        if plugin.pro and self.licenses and not self.licenses.pro_enabled(plugin.name):
            ent = self.licenses.entitlement()
            card = self.licenses.upgrade_prompt(
                feature=plugin.name,
                pay_url_monthly=self.pay_urls.get("monthly", ""),
                pay_url_lifetime=self.pay_urls.get("lifetime", ""),
                pay_url_business=self.pay_urls.get("business", ""),
                pay_url_enterprise=self.pay_urls.get("enterprise", ""))
            if card:
                return Reply(text=card)
            return Reply(text=(f"「{plugin.name}」是 Pro 功能，当前未解锁（{ent.detail}）。"
                               "运行 wechat-muse-bridge license status 查看续费方式。"
                               "核心桥接与基础聊天永久免费。"))
        return self._wrap(plugin.handler(ctx, arg))

    @staticmethod
    def _wrap(result) -> Reply:
        if result is None:
            return Reply()
        if isinstance(result, Reply):
            return result
        return Reply(text=str(result))

    def help_text(self) -> str:
        lines = ["可用命令："]
        for p in self.plugins:
            tier = "Pro" if p.pro else "免费"
            lines.append(f"- {p.prefixes[0]}（{tier}）{p.help_text}")
        return "\n".join(lines)
