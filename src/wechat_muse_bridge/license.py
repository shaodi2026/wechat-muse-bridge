"""Pro licensing: 60-day trial, offline RSA license keys, grace period.

Business model (open-core):
- Core bridge (QR login, text send/receive, whitelist, basic daemon) is MIT
  and free forever.
- Pro features (proactive briefings, media send/receive, multi-sender
  whitelist management, advanced burst-merge policy, health alerts,
  briefing templates) run on a 60-day trial starting at first successful
  owner binding. After the trial: 7-day grace (Pro still works, daily
  reminder), then Pro locks. Basic chat and data export never lock.
- Pricing: CNY 10/month or CNY 99 lifetime (~USD 2/mo, USD 15 lifetime).

License keys are offline-verifiable: payload JSON + RSA PKCS#1 v1.5
SHA-256 signature, verified with Python's built-in big-int `pow` (zero
dependencies). The repository ships only the public key; the private key
lives with the seller (see tools/keygen.py).

Trial clock integrity: the first-binding timestamp is stored with an
HMAC-SHA256 over its contents using a machine-local secret, so casual date
editing is detected. Reinstalling resets the trial — a known, documented
boundary (README states it plainly).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

# --- product constants -----------------------------------------------------

PRODUCT = "wechat-muse-bridge-pro"
TRIAL_DAYS = 60
GRACE_DAYS = 7
REMINDER_DAYS = (50, 55, 59)
# Monthly lifecycle: proactive renewal reminders this many days before the
# license expires (each fires once per license), then daily reminders
# through the 7-day grace, one lock notice, and instant restore on renewal.
MONTHLY_REMINDER_DAYS_BEFORE = (3, 1)
# Upgrade prompts (locked feature hit / usage threshold) repeat at most
# once per category per this window, so upsells never spam the owner.
UPGRADE_PROMPT_COOLDOWN_SECONDS = 86400

TIER_BENEFITS = {
    "personal": "单机器人、个人使用、Pro 全功能（办公自动化、创作生成、私密防护、主动简报、录音分析、转发参谋）",
    "business": "商用授权、多发信人白名单扩容、客服话术模板包、优先更新",
    "enterprise": "多机器人实例、加密保险箱、账户管家、赚钱情报、建站推广工单、实时通话陪跑分析、专属部署支持",
}
TIER_PRICE_TEXT = {
    "personal": "个人版 ¥10/月 或 ¥99 买断",
    "business": "商家版 ¥299 买断",
    "enterprise": "企业版 $999 买断",
}
PRICE_MONTHLY_CNY = 10
PRICE_LIFETIME_CNY = 99
PRICE_BUSINESS_CNY = 299
PRICE_ENTERPRISE_USD = 999

LICENSE_TYPES = ("personal_monthly", "personal_lifetime",
                 "business_lifetime", "enterprise_lifetime")
_LEGACY_TYPES = {"monthly": "personal_monthly", "lifetime": "personal_lifetime"}

# Feature matrix by tier. Personal covers all Pro plugins; business adds
# commercial-use features; enterprise adds multi-instance + enterprise kit.
TIER_FEATURES = {
    "personal": frozenset({
        "proactive_briefing", "media", "multi_sender", "merge_advanced",
        "health_alerts", "briefing_templates", "clean_csv", "invoice",
        "meeting", "payroll", "tidy", "summary", "draw", "edit_image",
        "gif", "copy", "love", "briefing", "watermark", "privacy_mask",
        "anti_peek", "recall_alerts",
        # v1.1.0: recording analysis + forward advisor (personal Pro)
        "call_recording", "call_notes", "call_keywords",
        "advisor", "advisor_relay", "group_advice", "persona_chat"}),
    "business": frozenset({
        "multi_sender_expanded", "cs_templates", "commercial_use",
        "priority_updates"}),
    "enterprise": frozenset({
        "multi_instance", "enterprise_templates", "priority_support",
        "deployment_assist", "vault", "account_board", "money_intel",
        "subscriptions", "site_service",
        # v1.1.0: live call co-pilot analysis (enterprise)
        "call_live"}),
}
TIER_ORDER = {"personal": 0, "business": 1, "enterprise": 2}

# Usage thresholds that trigger an upgrade hint (never a hard block on
# personal core features). Stated plainly in README.
USAGE_DAILY_MESSAGES = 500
USAGE_SENDERS = 20

SCENARIOS = ("personal", "business", "enterprise")

# RSA public key (seller private key is NOT in this repository).
PUBLIC_KEY_N = 29117401056203852606344696374922947884083009501956714514372412773948654128169512907715155631339852078391827573009315568976841410612224090602738632563683468308587117389553503168845797777501839393710876115613279408771402824368831959203849482547416483198538546763931027216490496289004134700622961549039794697252704476098801350776308334958348107365659983199163425571984681497339144754206970733347655457472477478187307300104783140317725829470335053646677521772406813428128661370044874505677844857525603162723223533178099488573582437595361804697931462425452441304388699418146122327993512600427844442652705002284686002764987
PUBLIC_KEY_E = 65537

_SHA256_DIGESTINFO_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")

PRO_FEATURES = (
    "proactive_briefing",
    "media",
    "multi_sender",
    "merge_advanced",
    "health_alerts",
    "briefing_templates",
    # plugin names gated as Pro (router checks these)
    "clean_csv", "invoice", "meeting", "payroll", "tidy", "summary",
    "draw", "edit_image", "gif", "copy", "love", "briefing", "watermark",
)

FREE_FEATURES = (
    "core_bridge", "chat", "block", "quiet", "qrcard", "ledger", "memo",
    "translate", "calc", "rate", "phone", "birthday", "weather", "help",
)


class LicenseError(Exception):
    pass


# --- key encoding / verification --------------------------------------------

def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


@dataclass
class LicensePayload:
    kind: str            # "monthly" | "lifetime"
    expires_at: float    # epoch seconds; 0 for lifetime
    license_id: str
    issued_at: float

    @property
    def tier(self) -> str:
        return self.kind.split("_")[0]

    def is_expired(self, now: float) -> bool:
        return self.kind.endswith("_monthly") and now > self.expires_at


def verify_license_key(key: str, public_n: int = PUBLIC_KEY_N,
                       public_e: int = PUBLIC_KEY_E) -> LicensePayload:
    """Verify an offline license key. Raises LicenseError on any problem."""
    key = key.strip()
    if key.count(".") != 1:
        raise LicenseError("malformed key: expected <payload>.<signature>")
    payload_b64, sig_b64 = key.split(".")
    try:
        payload_raw = _b64u_decode(payload_b64)
        sig_raw = _b64u_decode(sig_b64)
        payload = json.loads(payload_raw.decode("utf-8"))
    except Exception as e:
        raise LicenseError(f"malformed key encoding: {e}")
    if payload.get("product") != PRODUCT:
        raise LicenseError("key is for a different product")
    kind = _LEGACY_TYPES.get(payload.get("type"), payload.get("type"))
    if kind not in LICENSE_TYPES:
        raise LicenseError(f"unknown license type: {kind!r}")
    # RSA PKCS#1 v1.5 verify
    k = (public_n.bit_length() + 7) // 8
    if len(sig_raw) != k:
        raise LicenseError("signature length mismatch")
    m = pow(int.from_bytes(sig_raw, "big"), public_e, public_n)
    em = m.to_bytes(k, "big")
    digest = hashlib.sha256(payload_raw).digest()
    expected_tail = _SHA256_DIGESTINFO_PREFIX + digest
    if not em.startswith(b"\x00\x01") or not em.endswith(expected_tail):
        raise LicenseError("signature verification failed")
    ps = em[2:-len(expected_tail) - 1]
    if em[-len(expected_tail) - 1] != 0x00 or any(b != 0xFF for b in ps) or len(ps) < 8:
        raise LicenseError("signature padding invalid")
    return LicensePayload(
        kind=kind,
        expires_at=float(payload.get("exp") or 0),
        license_id=str(payload.get("id") or ""),
        issued_at=float(payload.get("iat") or 0),
    )


# --- trial + entitlement state machine ---------------------------------------

@dataclass
class Entitlement:
    state: str           # trial | grace | locked | licensed | unbound
    pro_enabled: bool
    trial_days_left: int
    detail: str
    tier: str = "personal"


class LicenseManager:
    def __init__(self, data_dir: str | Path, clock=time.time,
                 public_n: int = PUBLIC_KEY_N, public_e: int = PUBLIC_KEY_E):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.trial_path = self.dir / "trial.json"
        self.license_path = self.dir / "license.json"
        self.secret_path = self.dir / ".trial-secret"
        self.reminders_path = self.dir / "reminders.json"
        self.prompts_path = self.dir / "upgrade_prompts.json"
        self._clock = clock
        self._n = public_n
        self._e = public_e

    # trial record with HMAC integrity
    def _secret(self) -> bytes:
        if self.secret_path.exists():
            return bytes.fromhex(self.secret_path.read_text(encoding="ascii").strip())
        secret = secrets.token_bytes(32)
        fd = os.open(self.secret_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, secret.hex().encode("ascii"))
            os.fsync(fd)
        finally:
            os.close(fd)
        return secret

    def _trial_hmac(self, bound_at: float) -> str:
        msg = f"{PRODUCT}|{bound_at:.3f}".encode()
        return hmac.new(self._secret(), msg, hashlib.sha256).hexdigest()

    def record_first_binding(self) -> float:
        """Stamp trial start at first successful owner binding (idempotent)."""
        existing = self._read_trial()
        if existing is not None:
            return existing
        bound_at = self._clock()
        data = {"bound_at": bound_at, "hmac": self._trial_hmac(bound_at)}
        self.trial_path.write_text(json.dumps(data), encoding="utf-8")
        return bound_at

    def _read_trial(self) -> float | None:
        if not self.trial_path.exists():
            return None
        try:
            data = json.loads(self.trial_path.read_text(encoding="utf-8"))
            bound_at = float(data["bound_at"])
        except (json.JSONDecodeError, KeyError, TypeError, ValueError, OSError):
            raise LicenseError("trial record corrupted")
        if not hmac.compare_digest(str(data.get("hmac", "")), self._trial_hmac(bound_at)):
            raise LicenseError("trial record tampered (HMAC mismatch)")
        return bound_at

    # license activation
    def activate(self, key: str) -> LicensePayload:
        payload = verify_license_key(key, self._n, self._e)
        if payload.is_expired(self._clock()):
            raise LicenseError("this monthly key has already expired")
        self.license_path.write_text(json.dumps({
            "key": key.strip(),
            "type": payload.kind,
            "exp": payload.expires_at,
            "id": payload.license_id,
            "activated_at": self._clock(),
        }), encoding="utf-8")
        return payload

    def _read_license(self) -> LicensePayload | None:
        if not self.license_path.exists():
            return None
        try:
            data = json.loads(self.license_path.read_text(encoding="utf-8"))
            return verify_license_key(str(data["key"]), self._n, self._e)
        except (LicenseError, KeyError, json.JSONDecodeError, OSError):
            return None

    # entitlement
    def entitlement(self) -> Entitlement:
        now = self._clock()
        lic = self._read_license()
        if lic is not None:
            if lic.kind.endswith("_lifetime"):
                return Entitlement("licensed", True, 0,
                                   f"{lic.tier} lifetime license active",
                                   tier=lic.tier)
            if not lic.is_expired(now):
                days = int((lic.expires_at - now) // 86400)
                return Entitlement("licensed", True, days,
                                   f"monthly license active, {days} days left",
                                   tier=lic.tier)
            grace_end = lic.expires_at + GRACE_DAYS * 86400
            if now <= grace_end:
                return Entitlement("grace", True, 0,
                                   "monthly license expired; 7-day grace",
                                   tier=lic.tier)
            return Entitlement("locked", False, 0, "monthly license expired",
                               tier=lic.tier)
        bound_at = self._read_trial()
        if bound_at is None:
            return Entitlement("unbound", True, TRIAL_DAYS,
                               "trial starts at first owner binding")
        if now < bound_at:
            # Clock moved backwards: stay conservative, keep Pro on, warn.
            return Entitlement("trial", True, TRIAL_DAYS,
                               "clock anomaly detected (time before trial start); "
                               "please check system time")
        elapsed_days = (now - bound_at) / 86400
        if elapsed_days < TRIAL_DAYS:
            left = int(TRIAL_DAYS - elapsed_days)
            return Entitlement("trial", True, left, f"trial: {left} days left")
        if elapsed_days < TRIAL_DAYS + GRACE_DAYS:
            return Entitlement("grace", True, 0,
                               "trial ended; 7-day grace, please subscribe")
        return Entitlement("locked", False, 0,
                           "trial ended; Pro locked (core bridge stays free)")

    def pro_enabled(self, feature: str = "") -> bool:
        if feature and feature not in PRO_FEATURES and not any(
                feature in feats for feats in TIER_FEATURES.values()):
            return True  # core features are never gated
        ent = self.entitlement()
        if not ent.pro_enabled:
            return False
        if not feature:
            return True
        need = min((t for t, feats in TIER_FEATURES.items() if feature in feats),
                   key=lambda t: TIER_ORDER[t], default="personal")
        return TIER_ORDER[ent.tier] >= TIER_ORDER[need]

    # scenario self-selection + usage-triggered upgrade hints
    def set_scenario(self, scenario: str) -> None:
        if scenario not in SCENARIOS:
            raise LicenseError(f"unknown scenario: {scenario!r}")
        path = self.dir / "scenario.json"
        path.write_text(json.dumps({"scenario": scenario}), encoding="utf-8")

    def scenario(self) -> str:
        path = self.dir / "scenario.json"
        if path.exists():
            try:
                s = json.loads(path.read_text(encoding="utf-8")).get("scenario")
                if s in SCENARIOS:
                    return s
            except (json.JSONDecodeError, OSError):
                pass
        return "personal"

    def usage_hint(self, daily_messages: int, sender_count: int,
                   multi_instance: bool = False) -> str:
        """Transparent upgrade hint when usage crosses stated thresholds."""
        ent = self.entitlement()
        if multi_instance and TIER_ORDER[ent.tier] < TIER_ORDER["enterprise"]:
            return ("检测到多机器人实例：企业版支持多实例与专属部署支持"
                    "（$999 买断）。个人/商家档基础功能不受影响。")
        if sender_count > USAGE_SENDERS and TIER_ORDER[ent.tier] < TIER_ORDER["business"]:
            return (f"发信人已达 {sender_count} 个（个人档建议上限 {USAGE_SENDERS}）："
                    "商家版含多发信人白名单扩容与客服模板包（¥299 买断）。")
        if daily_messages > USAGE_DAILY_MESSAGES and TIER_ORDER[ent.tier] < TIER_ORDER["business"]:
            return (f"今日消息已达 {daily_messages} 条（个人档建议上限 "
                    f"{USAGE_DAILY_MESSAGES}）：商家版面向客服场景（¥299 买断）。")
        return ""

    # reminder scheduling (deduped milestones)
    def _read_reminders(self) -> set[str]:
        if not self.reminders_path.exists():
            return set()
        try:
            return set(json.loads(self.reminders_path.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError):
            return set()

    def _save_reminders(self, done: set[str]) -> None:
        self.reminders_path.write_text(json.dumps(sorted(done)), encoding="utf-8")

    def due_reminders(self) -> list[str]:
        """Milestone keys due now, each returned at most once per license.

        Trial: day 50/55/59 milestones + daily through the grace week.
        Monthly license: one reminder 3 days and 1 day before expiry,
        daily through the 7-day grace, one notice when Pro locks. Keys
        carry the license id, so a renewed key starts a fresh schedule.
        """
        now = self._clock()
        done = self._read_reminders()
        due: list[str] = []
        lic = self._read_license()
        if lic is not None:
            if lic.kind.endswith("_lifetime"):
                return []
            lid = lic.license_id or "monthly"
            exp = lic.expires_at
            # Pre-expiry reminders catch up during grace if the daemon was
            # offline across the milestone (still once per license).
            if now <= exp + GRACE_DAYS * 86400:
                for days_before in MONTHLY_REMINDER_DAYS_BEFORE:
                    key = f"monthly-exp-{lid}-minus{days_before}"
                    if now >= exp - days_before * 86400 and key not in done:
                        due.append(key)
            if exp <= now <= exp + GRACE_DAYS * 86400:
                grace_day = int((now - exp) // 86400) + 1
                key = f"monthly-grace-{lid}-day-{grace_day}"
                if key not in done:
                    due.append(key)
            elif now > exp + GRACE_DAYS * 86400:
                key = f"monthly-locked-{lid}"
                if key not in done:
                    due.append(key)
            if due:
                self._save_reminders(done | set(due))
            return due
        bound_at = self._read_trial()
        if bound_at is None:
            return []
        elapsed = (now - bound_at) / 86400
        for day in REMINDER_DAYS:
            key = f"trial-day-{day}"
            if elapsed >= day and key not in done:
                due.append(key)
        if TRIAL_DAYS <= elapsed < TRIAL_DAYS + GRACE_DAYS:
            grace_day = int(elapsed - TRIAL_DAYS) + 1
            key = f"grace-day-{grace_day}"
            if key not in done:
                due.append(key)
        if due:
            self._save_reminders(done | set(due))
        return due

    def reminder_text(self, key: str, pay_url_monthly: str = "",
                      pay_url_lifetime: str = "", pay_url_business: str = "",
                      pay_url_enterprise: str = "") -> str:
        """Owner-facing text for a due reminder key (pushed via WeChat)."""
        ent = self.entitlement()
        prices = (f"{TIER_PRICE_TEXT['personal']}，{TIER_PRICE_TEXT['business']}，"
                  f"{TIER_PRICE_TEXT['enterprise']}。")
        links = []
        for label, url in (("个人月付", pay_url_monthly),
                           ("个人买断", pay_url_lifetime),
                           ("商家版", pay_url_business),
                           ("企业版", pay_url_enterprise)):
            if url:
                links.append(f"{label}：{url}")
        activate = ("续费后新密钥会邮件送达，在电脑上运行 "
                    "wechat-muse-bridge license activate <新密钥> 即可恢复全部 Pro 功能，无需重装。")
        if key.startswith("monthly-exp-"):
            days = key.rsplit("minus", 1)[-1]
            head = f"【续费提醒】你的月付订阅将在 {days} 天后到期（{ent.detail}）。"
        elif key.startswith("monthly-grace-"):
            head = ("【续费提醒】月付订阅已到期，当前处于 7 天宽限期，"
                    "Pro 功能仍可用；宽限结束后 Pro 将自动锁定。")
        elif key.startswith("monthly-locked-"):
            head = ("【订阅到期】宽限期已结束，Pro 功能已自动锁定；"
                    "核心桥接、基础聊天与数据导出不受影响。")
        elif key.startswith("grace-day-"):
            head = "【Pro 试用提醒】试用已结束，当前处于 7 天宽限期，Pro 功能仍可用。"
        else:
            head = f"【Pro 试用提醒】{ent.detail}。"
        parts = [head, prices]
        parts.extend(links)
        parts.append(activate)
        parts.append("核心桥接功能永久免费，不受影响。取消月付后可用到当期结束，再进入宽限与锁定流程。")
        return "\n".join(parts)

    # upgrade prompt card (locked feature / usage threshold), throttled
    def _read_prompts(self) -> dict:
        if not self.prompts_path.exists():
            return {}
        try:
            data = json.loads(self.prompts_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (json.JSONDecodeError, OSError):
            return {}

    def _needed_tier(self, feature: str) -> str:
        return min((t for t, feats in TIER_FEATURES.items() if feature in feats),
                   key=lambda t: TIER_ORDER[t], default="personal")

    def upgrade_prompt(self, feature: str = "", daily_messages: int = 0,
                       sender_count: int = 0, multi_instance: bool = False,
                       pay_url_monthly: str = "", pay_url_lifetime: str = "",
                       pay_url_business: str = "",
                       pay_url_enterprise: str = "") -> str:
        """Upgrade card text, or "" when nothing to prompt / throttled.

        Triggers: a locked Pro feature was used, or a stated usage
        threshold was crossed. Each category prompts at most once per
        UPGRADE_PROMPT_COOLDOWN_SECONDS.
        """
        ent = self.entitlement()
        category = ""
        target = ""
        reason = ""
        if feature and not self.pro_enabled(feature):
            category = f"locked:{feature}"
            target = self._needed_tier(feature)
            reason = f"「{feature}」是 Pro 功能，当前未解锁"
        elif multi_instance and TIER_ORDER[ent.tier] < TIER_ORDER["enterprise"]:
            category = "usage:multi"
            target = "enterprise"
            reason = "检测到多机器人实例需求"
        elif sender_count > USAGE_SENDERS and TIER_ORDER[ent.tier] < TIER_ORDER["business"]:
            category = "usage:senders"
            target = "business"
            reason = f"发信人已达 {sender_count} 个（个人档建议上限 {USAGE_SENDERS}）"
        elif daily_messages > USAGE_DAILY_MESSAGES and TIER_ORDER[ent.tier] < TIER_ORDER["business"]:
            category = "usage:messages"
            target = "business"
            reason = f"今日消息已达 {daily_messages} 条（个人档建议上限 {USAGE_DAILY_MESSAGES}）"
        if not category:
            return ""
        now = self._clock()
        prompts = self._read_prompts()
        last = float(prompts.get(category) or 0)
        if now - last < UPGRADE_PROMPT_COOLDOWN_SECONDS:
            return ""
        prompts[category] = now
        self.prompts_path.write_text(json.dumps(prompts), encoding="utf-8")
        tier_names = {"personal": "个人版", "business": "商家版", "enterprise": "企业版"}
        lines = [
            "【升级提示】" + reason + "。",
            f"当前档位：{tier_names.get(ent.tier, ent.tier)}（{ent.state}，{ent.detail}）",
            f"目标档位：{tier_names[target]}——{TIER_BENEFITS[target]}",
            f"价格：{TIER_PRICE_TEXT[target]}",
        ]
        url_map = {"personal": (("个人月付", pay_url_monthly),
                                ("个人买断", pay_url_lifetime)),
                   "business": (("商家版", pay_url_business),),
                   "enterprise": (("企业版", pay_url_enterprise),)}
        for label, url in url_map[target]:
            if url:
                lines.append(f"{label}：{url}")
        lines.append("激活：wechat-muse-bridge license activate <密钥>")
        lines.append("核心桥接与基础聊天永久免费；此提示 24 小时内最多出现一次。")
        return "\n".join(lines)

    def status_text(self, pay_url_monthly: str = "", pay_url_lifetime: str = "",
                    pay_url_business: str = "", pay_url_enterprise: str = "") -> str:
        ent = self.entitlement()
        lines = [f"State: {ent.state}", f"Tier: {ent.tier}",
                 f"Scenario: {self.scenario()}",
                 f"Pro enabled: {ent.pro_enabled}", ent.detail]
        if ent.state in ("trial", "grace", "locked"):
            lines.append(f"个人版: CNY {PRICE_MONTHLY_CNY}/月 或 CNY {PRICE_LIFETIME_CNY} 买断")
            lines.append(f"商家版: CNY {PRICE_BUSINESS_CNY} 买断（商用授权+客服模板）")
            lines.append(f"企业版: USD {PRICE_ENTERPRISE_USD} 买断（多实例+部署支持）")
            for label, url in (("Personal monthly", pay_url_monthly),
                               ("Personal lifetime", pay_url_lifetime),
                               ("Business", pay_url_business),
                               ("Enterprise", pay_url_enterprise)):
                if url:
                    lines.append(f"{label}: {url}")
            lines.append("Activate: wechat-muse-bridge license activate <key>")
        return "\n".join(lines)
