"""Command router: plugin registry with free/Pro gating.

A plugin registers command prefixes (Chinese + English aliases). Incoming
turn text is matched against prefixes; the first match handles the turn.
Handlers return a Reply (text and/or media bytes). Pro-gated plugins check
entitlement through LicenseManager and return an upgrade prompt when locked.
Unmatched text falls through to the chat plugin.

Reply policy (v1.1.0): public users (anyone who messages the bot) get
substantive free-tier replies; Pro triggers answer with a polite
upgrade card instead of silence. Owner-only plugins (block lists,
call capture, personas) refuse non-owners politely. Sensitive
requests (owner privacy, relayed harassment, impersonation) are
refused before any plugin runs. A Reply may carry a relay: text the
daemon delivers to a third party, always identity-marked as
assistant-sent.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import intent as intent_mod
from . import reply_policy
from .license import LicenseManager
from .merge import MergedTurn


@dataclass
class Reply:
    text: str = ""
    media: bytes = b""
    media_type: str = ""      # image | video | file
    filename: str = ""
    relay_to: str = ""        # third-party sender id for assistant relay
    relay_text: str = ""      # identity-marked text delivered to relay_to


@dataclass
class Plugin:
    name: str
    prefixes: tuple[str, ...]
    handler: object           # callable(ctx, arg) -> Reply | str | None
    pro: bool = False
    help_text: str = ""
    owner_only: bool = False


@dataclass
class Context:
    sender: str
    turn: MergedTurn
    data_dir: str
    provider: object = None
    licenses: LicenseManager | None = None
    extra: dict = field(default_factory=dict)
    is_owner: bool = False
    is_public: bool = False


class Router:
    def __init__(self, licenses: LicenseManager | None = None,
                 pay_urls: dict | None = None):
        self.plugins: list[Plugin] = []
        self.licenses = licenses
        self.pay_urls = pay_urls or {}
        self.fallback = None
        self._pending_options: dict[str, list] = {}

    def register(self, plugin: Plugin) -> Plugin:
        self.plugins.append(plugin)
        return plugin

    def set_fallback(self, handler) -> None:
        self.fallback = handler

    def match(self, text: str) -> tuple[Plugin | None, str]:
        """Longest-prefix match wins, so "参谋记忆" beats "参谋"."""
        t = text.strip()
        best = None  # (prefix_len, plugin, arg)
        for plugin in self.plugins:
            for prefix in plugin.prefixes:
                arg = None
                if t == prefix:
                    arg = ""
                elif t.startswith(prefix + " ") or t.startswith(prefix + "：") or t.startswith(prefix + ":"):
                    arg = t[len(prefix):].strip(" ：:")
                elif t.startswith(prefix) and len(prefix) >= 2 and not prefix.isascii():
                    arg = t[len(prefix):].strip(" ：:")
                if arg is not None and (best is None or len(prefix) > best[0]):
                    best = (len(prefix), plugin, arg)
        if best is None:
            return None, t
        return best[1], best[2]

    def plugin_by_name(self, name: str) -> Plugin | None:
        for plugin in self.plugins:
            if plugin.name == name:
                return plugin
        return None

    def understand(self, text: str) -> intent_mod.IntentGuess:
        """Preliminary understanding of a message (for instant replies)."""
        triggers = {p.name: p.prefixes for p in self.plugins}
        return intent_mod.understand(text, triggers)

    def dispatch(self, ctx: Context) -> Reply:
        refusal = reply_policy.check_sensitive(ctx.turn.text,
                                               is_owner=ctx.is_owner)
        if refusal:
            return Reply(text=refusal)
        # One-word selection of previously offered guessed options.
        pending = self._pending_options.get(ctx.sender)
        if pending:
            chosen = intent_mod.parse_selection(ctx.turn.text, pending)
            if chosen:
                self._pending_options.pop(ctx.sender, None)
                plugin = self.plugin_by_name(chosen)
                if plugin is not None:
                    return self._run(ctx, plugin, "")
        plugin, arg = self.match(ctx.turn.text)
        if plugin is None:
            # Fuzzy understanding: act on the most likely capability,
            # or offer guessed options; never stay silent.
            guess = self.understand(ctx.turn.text)
            if guess.kind == "capability":
                plugin = self.plugin_by_name(guess.capability)
                if plugin is not None:
                    arg = ctx.turn.text.replace(guess.matched, "", 1)
                    arg = arg.strip(" ：:，,。")
                    return self._run(ctx, plugin, arg)
            if guess.kind == "unclear":
                self._pending_options[ctx.sender] = guess.options
                return Reply(text=intent_mod.options_reply(
                    guess, ctx.turn.text))
            if self.fallback:
                return self._wrap(self.fallback(ctx, ctx.turn.text))
            return Reply(text=reply_policy.fallback_reply(ctx.turn.text))
        return self._run(ctx, plugin, arg)

    def _run(self, ctx: Context, plugin: Plugin, arg: str) -> Reply:
        if plugin.pro and ctx.is_public:
            return Reply(text=reply_policy.public_pro_card(plugin.name))
        if plugin.owner_only and not ctx.is_owner:
            return Reply(text="这个命令只有主人能用。"
                              "我可以帮你聊天、翻译、记账、提醒、查天气，直接发消息就行。")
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
            if p.owner_only:
                tier += "·主人"
            lines.append(f"- {p.prefixes[0]}（{tier}）{p.help_text}")
        return "\n".join(lines)
