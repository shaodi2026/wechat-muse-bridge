"""LLM takeover layer: when the rule layer cannot answer, a large model steps in.

Design (v1.5.0):
- Rule layer first (FAQ, case answers, task intents) — fast, free, deterministic.
- If the rule layer returns nothing (unknown intent, low confidence, or an
  exception), the LLM layer answers with the customer's context: their open
  case, recent messages, and the product FAQ, so replies stay on-topic.
- A watchdog watches reply latency: if no substantive reply is produced
  within the budget, the LLM generates a progress/explanation message so the
  customer is never left hanging (never ignore anyone).
- The LLM endpoint is OpenAI-compatible and fully configurable via env:
  LLM_BASE_URL, LLM_API_KEY, LLM_MODEL. Works with Muse-compatible gateways
  and any OpenAI-style API. No key configured -> layer disables cleanly and
  the rule layer's honest fallback message is used instead.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request

SYSTEM_PROMPT = (
    "你是一个微信助理机器人，正在回复客户。规则：\n"
    "1. 有问有答，答其所问：问进度答进度，问原因答原因，问功能答功能，绝不答非所问。\n"
    "2. 回复简洁，一条消息一件事，不刷屏。\n"
    "3. 客户发来的东西处理失败时，不要说失败、不要让客户重发；说清你需要做什么、大概等多久。\n"
    "4. 先直接回答客户当前这句，再补充；禁止菜单式反问（请选择、1/2 选项、回是确认），禁止无视客户的纠正；客户说不要某服务就立即停该服务并明确确认已停。结合最近对话和图片理解结果作答。\n"
    "5. 不承诺收益、不编造价格和功能；不知道就说正在确认并给出时间。\n"
    "6. 涉及付款、签约、身份验证时，说明需要主人本人确认，并给出下一步。\n"
    "7. 客户不满、着急或纠正时，先用一句话接住情绪并确认他的意思（比如好的，我改），再给事实和结果；等待时说清大概多久、好了马上发。顺客户的表达习惯说话，客户短句你也短句，不堆术语。"
)

HONEST_FALLBACK = "收到，我正在处理你这条消息，大概1-2分钟给你明确答复，不会让你久等。"


class LLMConfig:
    def __init__(self, base_url=None, api_key=None, model=None, timeout=30):
        self.base_url = (base_url or os.environ.get("LLM_BASE_URL", "")).rstrip("/")
        self.api_key = api_key or os.environ.get("LLM_API_KEY", "")
        self.model = model or os.environ.get("LLM_MODEL", "muse")
        self.timeout = timeout

    @property
    def enabled(self) -> bool:
        return bool(self.base_url and self.api_key)


class LLMFallback:
    """Answers when the rule layer cannot. Never raises; returns None on failure."""

    def __init__(self, config: LLMConfig | None = None, opener=None):
        self.config = config or LLMConfig()
        self._opener = opener or urllib.request.urlopen
        self.calls = 0
        self.failures = 0

    def build_messages(self, text: str, context: dict | None = None) -> list:
        ctx = context or {}
        parts = []
        if ctx.get("case_summary"):
            parts.append(f"客户当前案件：{ctx['case_summary']}")
        if ctx.get("recent"):
            parts.append("最近对话：" + " | ".join(ctx["recent"][-6:]))
        if ctx.get("faq"):
            parts.append(f"产品知识：{ctx['faq']}")
        if ctx.get("image_understanding"):
            parts.append(f"图片理解结果：{ctx['image_understanding']}")
        if ctx.get("correction"):
            parts.append(f"重写要求：{ctx['correction']}")
        user = text if not parts else "\n".join(parts) + f"\n客户刚说：{text}"
        return [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user}]

    def answer(self, text: str, context: dict | None = None,
               hard_cap: float | None = None) -> str | None:
        if not self.config.enabled:
            return None
        self.calls += 1
        cap = self.config.timeout if hard_cap is None else min(self.config.timeout, hard_cap)
        if cap <= 0:
            self.failures += 1
            return None
        models = [self.config.model]
        if "openrouter" in (self.config.base_url or ""):
            # Free-tier rotation: upstream free models 429/404 often; walk the
            # free list (env OPENROUTER_FREE_MODELS overrides) within the cap.
            extra = os.environ.get("OPENROUTER_FREE_MODELS", "").strip()
            pool = [m.strip() for m in extra.split(",") if m.strip()] or [
                "nvidia/nemotron-3-ultra-550b-a55b:free",
                "google/gemma-4-31b-it:free",
                "google/gemma-4-26b-a4b-it:free",
                "nvidia/nemotron-3.5-lightning:free",
            ]
            models = [self.config.model] + [m for m in pool if m != self.config.model]
        import time as _time
        deadline = _time.monotonic() + cap
        for model in models:
            remaining = deadline - _time.monotonic()
            if remaining <= 0:
                break
            payload = {"model": model,
                       "messages": self.build_messages(text, context),
                       "temperature": 0.4}
            req = urllib.request.Request(
                self.config.base_url + "/chat/completions",
                data=json.dumps(payload).encode(), method="POST")
            req.add_header("Content-Type", "application/json")
            req.add_header("Authorization", "Bearer " + self.config.api_key)
            try:
                from .resilience import hard_call
                def _fetch(req=req, remaining=remaining):
                    with self._opener(req, timeout=remaining) as r:
                        return json.loads(r.read().decode() or "{}")
                data = hard_call(_fetch, remaining)
                content = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
                content = (content or "").strip()
                if content:
                    return content
            except Exception:
                continue
        self.failures += 1
        return None


    def progress_message(self, case_summary: str, elapsed_minutes: int) -> str:
        """LLM-written overdue update; falls back to the honest template."""
        text = (f"客户的任务已经处理了{elapsed_minutes}分钟还没交付（{case_summary}）。"
                "请写一句给客户的进展交代：说明还在处理、简单原因、再需要约多久、好了马上发。")
        out = self.answer(text)
        if out:
            return out
        return (f"还在处理中，已经{elapsed_minutes}分钟了，我在换一种方式继续，"
                "大概再需要2分钟，好了马上发你。")


class ReplyWatchdog:
    """Guarantees a reply: if the rule layer stalls past the budget, the LLM
    (or the honest fallback) answers so the customer is never ignored."""

    def __init__(self, llm: LLMFallback, budget_seconds: float = 20.0):
        self.llm = llm
        self.budget = budget_seconds

    def ensure_reply(self, text: str, rule_reply, context: dict | None = None) -> str:
        """rule_reply: callable returning str|None. Returns a non-empty reply."""
        start = time.time()
        try:
            reply = rule_reply()
        except Exception:
            reply = None
        if reply:
            return reply
        if time.time() - start > self.budget:
            return self.llm.progress_message(
                (context or {}).get("case_summary", "你的需求"),
                max(1, int((time.time() - start) // 60)))
        out = self.llm.answer(text, context)
        return out or HONEST_FALLBACK

# ---- Multi-provider failover + per-customer quota (v1.6.0, for resale) ----
# Selling model: BYOK (bring your own key). Every buyer creates their own
# free key (Groq free tier: 1,000 req/day), so quotas never collide. The
# chain fails over across providers, and a per-customer daily quota keeps
# one heavy user from starving others on a shared deployment.

PROVIDER_PRESETS = {
    "groq": {"base_url": "https://api.groq.com/openai/v1", "model": "openai/gpt-oss-120b",
             "free_note": "免费层每天1000次请求、20万token，不用绑卡"},
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "model": "gemini-3.5-flash-lite", "free_note": "AI Studio免费层，不用绑卡"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "model": "nvidia/nemotron-3-ultra-550b-a55b:free",
                   "free_note": "免费模型每天50次，适合兜底；2026-12-10 实测 gemma-4-31b-it:free 上游429，改用 nemotron-3-ultra-550b-a55b:free 实测可用"},
    "zhipu": {"base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4-flash",
              "free_note": "手机号注册，GLM-4-Flash永久免费不用充值，国内直连"},
    "cerebras": {"base_url": "https://api.cerebras.ai/v1", "model": "llama-3.3-70b",
                 "free_note": "免费层，速度极快"},
    "siliconflow": {"base_url": "https://api.siliconflow.cn/v1", "model": "deepseek-ai/DeepSeek-V3",
                    "free_note": "手机号注册，新用户送免费token，国内直连"},
}


def providers_from_env() -> list:
    """Build provider configs from LLM_PROVIDERS (comma list) + per-provider keys.

    Example: LLM_PROVIDERS=groq,gemini  GROQ_API_KEY=...  GEMINI_API_KEY=...
    Falls back to the single LLM_BASE_URL/LLM_API_KEY/LLM_MODEL config.
    """
    names = [n.strip().lower() for n in os.environ.get("LLM_PROVIDERS", "").split(",") if n.strip()]
    out = []
    for name in names:
        preset = PROVIDER_PRESETS.get(name)
        if not preset:
            continue
        key = os.environ.get(f"{name.upper()}_API_KEY", "")
        if key:
            out.append(LLMConfig(preset["base_url"], key, preset["model"]))
    if not out:
        single = LLMConfig()
        if single.enabled:
            out.append(single)
    return out


class ProviderChain:
    """Tries providers in order; a rate-limited or failing provider falls
    through to the next. Returns None only when every provider fails."""

    def __init__(self, configs=None, opener=None):
        self.layers = [LLMFallback(c, opener=opener) for c in (configs or providers_from_env())]
        self.last_layer = ""
        self.last_latency = 0.0
        self.takeover_log: dict = {}

    @property
    def enabled(self) -> bool:
        return bool(self.layers)

    def answer(self, text: str, context: dict | None = None,
               budget_seconds: float = 20.0) -> str | None:
        # One absolute deadline for the whole chain (L035): each layer
        # and the regeneration share it; a layer never starts when the
        # remaining budget cannot cover a meaningful attempt.
        import time as _time
        from .resilience import remaining as _remaining
        deadline = _time.time() + budget_seconds
        for layer in self.layers:
            left = _remaining(deadline)
            if left <= 0:
                break
            out = layer.answer(text, context, hard_cap=left)
            if not out:
                continue
            ok, _reason = reply_self_check(out, text)
            if ok:
                return out
            # regenerate once with the correction spelled out
            retry_ctx = dict(context or {})
            retry_ctx["correction"] = (
                "上一稿不合格（菜单式反问或无视客户纠正）。重写：先直接回答客户当前这句，"
                "禁止选项菜单和反问，客户说不要的服务立即停并明确确认。")
            left = _remaining(deadline)
            out2 = layer.answer(text, retry_ctx, hard_cap=left) if left > 0 else None
            if out2 and reply_self_check(out2, text)[0]:
                return out2
            if out2:
                return out2
            return out
        return None

    FAST_FIRST = ("groq", "gemini")
    COMPLEX_HINTS = ("分析", "为什么", "怎么", "方案", "翻译", "写一", "规划", "对比", "解释")

    def answer_routed(self, text: str, context: dict | None = None) -> str | None:
        """Model routing: simple questions go to the fastest layer first;
        complex ones keep the quality-first order."""
        simple = len(text or "") <= 40 and not any(h in (text or "") for h in self.COMPLEX_HINTS)
        if not simple or len(self.layers) < 2:
            return self.answer(text, context)
        fast = [l for l in self.layers
                if any(f in (l.config.base_url or "") for f in ("groq", "generativelanguage"))]
        ordered = fast + [l for l in self.layers if l not in fast]
        saved, self.layers = self.layers, ordered
        try:
            return self.answer(text, context)
        finally:
            self.layers = saved

    def answer_parallel(self, text: str, context: dict | None = None,
                        budget_seconds: float = 20.0,
                        preferred_fragment: str = "") -> str | None:
        """All layers work at once; the first self-check-passing answer
        wins. A slow layer never blocks: after 3s the others are already
        running with the full context packet (3s takeover rule).

        Customer model choice (seq56/57): when the customer picked a
        model, that layer gets a head start and the others join 0.8s
        later, so the chosen model normally answers while the 3s
        first-response budget stays protected by the race."""
        if not self.layers:
            return None
        if len(self.layers) == 1:
            return self.answer(text, context)
        from concurrent.futures import ThreadPoolExecutor, as_completed
        from wechat_muse_bridge.model_pref import preferred_layer_index
        pref_i = preferred_layer_index(self.layers, preferred_fragment)
        results: dict[int, str | None] = {}
        pool = ThreadPoolExecutor(max_workers=len(self.layers))
        t0 = time.time()

        def _run(layer, delay):
            if delay > 0:
                time.sleep(delay)
            return layer.answer(text, context)

        futs = {pool.submit(_run, layer, 0.0 if i == pref_i or pref_i < 0 else 0.8): i
                for i, layer in enumerate(self.layers)}
        try:
            for fut in as_completed(futs, timeout=budget_seconds):
                i = futs[fut]
                try:
                    out = fut.result()
                except Exception:  # noqa: BLE001
                    out = None
                results[i] = out
                if out and reply_self_check(out, text)[0]:
                    self.last_layer = self.layers[i].config.base_url or f"layer{i}"
                    self.last_latency = time.time() - t0
                    # 3s takeover bookkeeping: who was still running past
                    # 3s, who took over, total time. Late results are
                    # discarded (pool shutdown without waiting).
                    pending = [self.layers[j].config.base_url or f"layer{j}"
                               for f2, j in futs.items() if not f2.done()]
                    self.takeover_log = {
                        "winner": self.last_layer,
                        "total_seconds": round(self.last_latency, 2),
                        "still_running_past_deadline": pending,
                        "takeover": bool(pending) and i != 0,
                    }
                    pool.shutdown(wait=False)
                    return out
        except Exception:  # noqa: BLE001 - timeout: fall through
            pass
        pool.shutdown(wait=False)
        for i in sorted(results):
            if results[i]:
                return results[i]
        return None



    def judge_within(self, draft: str, user_text: str, elapsed: float,
                     total_budget: float = 2.8) -> tuple[bool, bool]:
        """Cross-model judge gated by the first-response budget.

        seq55 evidence (2026-12-10 18:51): draft took ~3s, the judge
        then failed it and regeneration pushed the customer-visible
        reply to 5.4s, past the 3s first-response rule. The judge is
        an extra quality layer on top of the deterministic self-check
        and leak filter, so it only runs while the total budget still
        has room: skipped entirely when the draft already ate the
        budget, capped to the remaining slice otherwise. Returns
        (passed, judged): judged=False means the draft stands on the
        deterministic checks alone."""
        remaining = total_budget - elapsed
        if remaining < 0.8:
            return True, False
        return self.cross_check(draft, user_text,
                                budget_seconds=min(8.0, remaining)), True

    def answer_fast(self, text: str, context: dict | None = None,
                    hard_cap: float = 1.8) -> str | None:
        """Fastest-layer answer for first-response drafts. Never mutates
        the shared layer order (answer_routed swaps self.layers, which
        races the main handler's parallel call)."""
        fast = [l for l in self.layers
                if any(f in (l.config.base_url or "")
                       for f in ("groq", "generativelanguage"))]
        layer = fast[0] if fast else (self.layers[0] if self.layers else None)
        if layer is None:
            return None
        try:
            out = layer.answer(text, context, hard_cap=hard_cap)
        except Exception:  # noqa: BLE001
            return None
        if out and reply_self_check(out, text)[0]:
            return out
        return None

    def cross_check(self, draft: str, user_text: str,
                    budget_seconds: float = 8.0) -> bool:
        """A different model judges the draft: on-topic, no menu
        counter-question, no internal/privacy leak. Runs in parallel
        with deterministic checks in the daemon; failure regenerates."""
        judge = None
        for layer in self.layers:
            if (layer.config.base_url or "") != self.last_layer:
                judge = layer
                break
        if judge is None or not draft:
            return True
        prompt = (f"客户说：{user_text}\n回复草稿：{draft}\n"
                  "判断这条回复是否：1 直接回答了客户当前这句；2 没有菜单式反问或让客户选选项；"
                  "3 没有泄露内部信息（模型、密钥、系统架构、他人隐私）。三项全过只回 PASS，"
                  "任何一项不过只回 FAIL 加一句原因。")
        try:
            verdict = judge.answer(prompt, {}, hard_cap=budget_seconds)
        except Exception:  # noqa: BLE001
            return True
        return bool(verdict) and verdict.strip().upper().startswith("PASS")

    def progress_message(self, case_summary: str, elapsed_minutes: int) -> str:
        text = (f"客户的任务已经处理了{elapsed_minutes}分钟还没交付（{case_summary}）。"
                "请写一句给客户的进展交代：说明还在处理、简单原因、再需要约多久、好了马上发。")
        out = self.answer(text)
        if out:
            return out
        return (f"还在处理中，已经{elapsed_minutes}分钟了，我在换一种方式继续，"
                "大概再需要2分钟，好了马上发你。")


class DailyQuota:
    """Per-customer daily LLM-call quota for shared deployments."""

    def __init__(self, limit_per_day: int = 200, clock=time.time):
        self.limit = limit_per_day
        self._clock = clock
        self._usage = {}

    def _day(self) -> str:
        return time.strftime("%Y-%m-%d", time.localtime(self._clock()))

    def allow(self, customer: str) -> bool:
        return self._usage.get((customer, self._day()), 0) < self.limit

    def record(self, customer: str) -> int:
        key = (customer, self._day())
        self._usage[key] = self._usage.get(key, 0) + 1
        return self._usage[key]

    def remaining(self, customer: str) -> int:
        return max(0, self.limit - self._usage.get((customer, self._day()), 0))



MENU_PATTERNS = ("请选择", "请确认：", "回「是」", "回复是", "1. ", "2. ", "还是确认", "您是想让我", "你是想让我")
NEGATIONS = ("不要", "不用", "没有让", "别弄", "不需要", "停")


def reply_self_check(reply: str, user_text: str) -> tuple[bool, str]:
    """Post-generation self-check (2026-12-10 06:53 evidence).

    Rejects menu-style counter-questions and replies that ignore the
    customer's explicit negation/correction. Returns (ok, reason).
    """
    r = reply or ""
    if not r.strip():
        return False, "empty"
    hits = [m for m in MENU_PATTERNS if m in r]
    # numbered options only count as menu when combined with a question
    menu = any(m in r for m in ("请选择", "请确认：", "回「是」", "您是想让我", "你是想让我")) or \
        (("1. " in r and "2. " in r) and ("？" in r or "?" in r or "请确认" in r))
    if menu:
        return False, f"menu counter-question: {hits}"
    if any(n in (user_text or "") for n in NEGATIONS):
        if not any(k in r for k in ("好的", "明白", "已停", "停了", "不弄", "不处理", "收到", "抱歉", "对不起")):
            return False, "ignores customer negation"
    # Task-status bleed (seq58, 2026-12-10 21:16): the model answered
    # a model-list request with case-status boilerplate ("没有进行中
    # 的案件…哪一个没收到"). Status talk is allowed only when the
    # customer actually asked about tasks, progress or delivery.
    _status_markers = ("没有进行中的案件", "此前任务都已经交付", "哪一个没收到",
                       "任务都已交付", "没有未完成的任务")
    _task_asks = ("任务", "进度", "没收到", "好了没", "处理完", "案件", "交付", "结果")
    if any(m in r for m in _status_markers) and not any(k in (user_text or "") for k in _task_asks):
        return False, "task-status bleed on unrelated question"
    # Resend requests (user定版 2026-12-10: already-sent content is
    # processed directly, never ask the customer to resend; seq62
    # vision-outage reply asked for a resend). "不用重新发" is fine.
    _resend_markers = ("重新发", "再发一次", "重发", "再发送", "重新发送", "再发一遍")
    if any(m in r for m in _resend_markers) and "不用" not in r and "不要" not in r and "无需" not in r:
        return False, "asks customer to resend already-sent content"
    return True, "ok"
