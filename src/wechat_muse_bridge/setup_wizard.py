"""Guided LLM-key setup for customers who cannot do it alone (v1.7.0).

Three paths so no customer is stuck:
1. Guided self-setup: step-by-step messages with exact taps; the customer
   only does the Google sign-in tap and pastes the key back through the
   secure entry (never in plain chat logs on our side).
2. Done-for-you: seller walks the customer through live (screen-share or
   chat), customer performs only the sign-in tap; included in Business tier.
3. Managed: customer skips keys entirely; the seller's pooled provider
   account serves them under a per-customer daily quota priced into the
   Business/Enterprise tiers. The rule layer works fully without any key,
   so the product is useful from minute one either way.
"""
from __future__ import annotations

PHONE_STEPS = [
    ("open", "没有谷歌账号没关系，用手机号就行。第1步：打开 open.bigmodel.cn（智谱开放平台），点注册，用手机号收验证码登录。好了回我「好了」。"),
    ("keys", "第2步：登录后点左侧「API Keys」，点创建新密钥。"),
    ("copy", "第3步：复制生成的密钥（只显示一次，别发到群里）。"),
    ("paste", "第4步：把密钥粘贴到我发你的安全输入框提交，提交完回我「好了」，我立刻验证。这个平台的免费模型永久免费，不用充值。"),
    ("verify", "正在验证密钥……通过后大模型接管就生效了。"),
]

STEPS = [
    ("open", "第1步：打开 console.groq.com，点「Continue with Google」，选你自己的 Google 账号登录。登录好了回我「好了」。"),
    ("keys", "第2步：登录后点左侧「API Keys」，再点右上角「Create API Key」。"),
    ("name", "第3步：名字随便填，比如 wechat，点创建。"),
    ("copy", "第4步：页面会显示一串以 gsk_ 开头的密钥，点复制。注意：只显示一次，复制好不要发到群里。"),
    ("paste", "第5步：把密钥粘贴到我发你的安全输入框里提交（不要直接发在聊天里）。提交完回我「好了」，我立刻帮你验证。"),
    ("verify", "正在验证密钥……验证通过后大模型接管就生效了，以后答不上的问题它会接手。"),
]

MANAGED_NOTE = (
    "不想自己弄密钥也可以：商家版和企业版包含托管模型服务，我们统一配置，"
    "你什么都不用做。托管按每人每天的用量配额运行，超了自动切到基础回复，不会停机。"
    "基础功能（去水印、办公、提醒、案件跟进）本来就不需要密钥，装好就能用。"
)


class SetupWizard:
    """Per-customer step state machine for guided key setup."""

    def __init__(self):
        self._state = {}

    def start(self, customer: str, phone: bool = False) -> str:
        self._state[customer] = 0
        self._state[customer + ":phone"] = phone
        steps = PHONE_STEPS if phone else STEPS
        return ("没关系，我一步一步带你弄，大概3分钟。"
                + steps[0][1]
                + "\n实在不想弄也可以选托管版，我直接帮你配好，回我「托管」就行。")

    def advance(self, customer: str, text: str) -> str:
        t = (text or "").strip()
        if "没有谷歌" in t or "没谷歌" in t or "手机号" in t:
            return self.start(customer, phone=True)
        if "托管" in t:
            self._state.pop(customer, None)
            return MANAGED_NOTE
        idx = self._state.get(customer)
        if idx is None:
            return self.start(customer)
        steps = PHONE_STEPS if self._state.get(customer + ":phone") else STEPS
        if idx >= len(steps) - 1:
            self._state.pop(customer, None)
            return steps[-1][1]
        idx += 1
        self._state[customer] = idx
        return steps[idx][1]

    def is_active(self, customer: str) -> bool:
        return customer in self._state

    def looks_like_key(self, text: str) -> bool:
        t = (text or "").strip()
        return t.startswith("gsk_") and len(t) > 20
