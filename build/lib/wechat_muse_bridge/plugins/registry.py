"""Build the default plugin router (free + Pro tiers)."""

from __future__ import annotations

import os
import re

from ..license import LicenseManager
from ..provider import Provider, ProviderError, default_provider
from ..router import Context, Plugin, Reply, Router
from . import (advisor, call_analysis, creative, daily, gif, intel, office,
               site_service, vault)
from .privacy import PrivacyMode, RecallTracker
from .chat import ChatMemory, chat_reply
from .social import SocialManager


def build_router(data_dir: str, provider: Provider | None = None,
                 licenses: LicenseManager | None = None,
                 pay_urls: dict | None = None) -> Router:
    provider = provider or default_provider()
    router = Router(licenses=licenses, pay_urls=pay_urls)
    social = SocialManager(data_dir)
    ledger = daily.Ledger(data_dir)
    memos = daily.MemoStore(data_dir)
    birthdays = daily.BirthdayStore(data_dir)
    rates = daily.RateProvider()
    weather = daily.WeatherProvider()
    memory = ChatMemory()

    def ctx_provider(ctx: Context):
        return ctx.provider or provider

    # --- free: social management (owner-only controls)
    router.register(Plugin("block", ("屏蔽", "拉黑", "block"),
                           lambda c, a: _block_cmd(social, a), pro=False,
                           help_text="屏蔽 <发信人> / 屏蔽 关键词 <词>（主人）",
                           owner_only=True))
    router.register(Plugin("mute", ("静音", "mute"),
                           lambda c, a: _mute_cmd(social, a), pro=False,
                           help_text="静音 <发信人> / 静音 解除 <发信人>（主人）",
                           owner_only=True))
    router.register(Plugin("quiet", ("免打扰", "quiet"),
                           lambda c, a: _quiet_cmd(social, a), pro=False,
                           help_text="免打扰 23-8 / 免打扰 关（主人）",
                           owner_only=True))
    router.register(Plugin("strict_mode", ("严格模式", "strict"),
                           lambda c, a: _strict_cmd(c, a), pro=False,
                           help_text="严格模式 开/关（主人，默认关）",
                           owner_only=True))
    router.register(Plugin("qrcard", ("名片", "二维码"),
                           lambda c, a: social.qr_card_text(), pro=False,
                           help_text="机器人二维码名片说明"))
    # --- free: daily basics
    router.register(Plugin("ledger", ("记账", "ledger"),
                           lambda c, a: _ledger_cmd(ledger, a), pro=False,
                           help_text="记账 支出 35 午餐 / 记账 汇总"))
    router.register(Plugin("memo", ("备忘", "提醒", "memo"),
                           lambda c, a: _memo_cmd(memos, a), pro=False,
                           help_text="提醒 明天15:00 开会 / 备忘 买牛奶"))
    router.register(Plugin("translate", ("翻译", "translate"),
                           lambda c, a: daily.translate(a, ctx_provider(c)), pro=False,
                           help_text="翻译 <文字>"))
    router.register(Plugin("calc", ("计算", "calc"),
                           lambda c, a: _calc_cmd(a), pro=False,
                           help_text="计算 35*12+8"))
    router.register(Plugin("rate", ("汇率", "rate"),
                           lambda c, a: _rate_cmd(rates, a), pro=False,
                           help_text="汇率 100 USD CNY"))
    router.register(Plugin("phone", ("电话", "呼叫", "phone"),
                           lambda c, a: _phone_cmd(a), pro=False,
                           help_text="电话 张三 13900000000"))
    router.register(Plugin("birthday", ("生日", "纪念日"),
                           lambda c, a: _birthday_cmd(birthdays, a), pro=False,
                           help_text="生日 张三 3-5"))
    router.register(Plugin("weather", ("天气", "weather"),
                           lambda c, a: weather.briefing(a), pro=False,
                           help_text="天气 杭州"))
    # --- Pro: office
    router.register(Plugin("clean_csv", ("清洗", "clean"),
                           lambda c, a: _clean_cmd(a), pro=True,
                           help_text="清洗 <CSV内容>"))
    router.register(Plugin("invoice", ("对账", "发票", "invoice"),
                           lambda c, a: _invoice_cmd(a), pro=True,
                           help_text="对账 <发票CSV>"))
    router.register(Plugin("meeting", ("纪要", "行动项"),
                           lambda c, a: _meeting_cmd(a), pro=True,
                           help_text="纪要 <会议记录>"))
    router.register(Plugin("payroll", ("薪资", "工资"),
                           lambda c, a: _payroll_cmd(a), pro=True,
                           help_text="薪资 20000"))
    router.register(Plugin("tidy", ("整理", "tidy"),
                           lambda c, a: _tidy_cmd(a), pro=True,
                           help_text="整理 <表格数据>"))
    router.register(Plugin("summary", ("摘要", "总结"),
                           lambda c, a: creative.summarize_text(a, ctx_provider(c)), pro=True,
                           help_text="摘要 <长文本>"))
    # --- Pro: creative
    router.register(Plugin("draw", ("画图", "draw"),
                           lambda c, a: creative.draw_image(ctx_provider(c), a), pro=True,
                           help_text="画图 <描述>"))
    router.register(Plugin("edit_image", ("修图",),
                           lambda c, a: creative.edit_image(
                               ctx_provider(c), c.extra.get("image", b""), a), pro=True,
                           help_text="修图 <指令>（先发图）"))
    router.register(Plugin("gif", ("动图", "gif"),
                           lambda c, a: _gif_cmd(a), pro=True,
                           help_text="动图 <文字> / 动图 倒计时"))
    router.register(Plugin("watermark", ("去水印", "watermark"),
                           lambda c, a: _watermark_cmd(c, a), pro=True,
                           help_text="去水印 [右下角|坐标]（先发图/视频，自有媒体）"))
    router.register(Plugin("copy", ("文案",),
                           lambda c, a: _copy_cmd(ctx_provider(c), a), pro=True,
                           help_text="文案 小红书 温馨 橘猫日常"))
    router.register(Plugin("love", ("情话",),
                           lambda c, a: _love_cmd(a), pro=True,
                           help_text="情话 温柔 小美"))
    router.register(Plugin("briefing", ("简报", "briefing"),
                           lambda c, a: daily.daily_briefing(memos, birthdays, weather, ledger),
                           pro=True, help_text="每日简报"))
    router.register(Plugin("help", ("帮助", "help", "菜单"),
                           lambda c, a: router.help_text(), pro=False,
                           help_text="命令列表"))


    # --- enterprise: privacy basics (personal Pro) + vault/intel/site (enterprise)
    def _privacy(ctx):
        return PrivacyMode(ctx.data_dir)

    def _privacy_plugin(ctx, arg):
        pm = _privacy(ctx)
        parts = arg.split()
        if not parts:
            return Reply(f"隐私模式：脱敏 {'开' if pm.masking else '关'}，"
                         f"防窥屏 {'开' if pm.anti_peek else '关'}，"
                         f"金额全显 {'开' if pm.full_amounts else '关'}。"
                         "用法：隐私 脱敏 开/关；隐私 防窥屏 开/关；隐私 金额全显 开/关；"
                         "隐私 预览 <文本>；隐私 撤回")
        if parts[0] == "脱敏" and len(parts) > 1:
            pm.set_masking(parts[1] == "开")
            return Reply(f"脱敏已{'开启' if pm.masking else '关闭'}")
        if parts[0] == "防窥屏" and len(parts) > 1:
            pm.set_anti_peek(parts[1] == "开")
            return Reply(f"防窥屏已{'开启（简报只显示摘要）' if pm.anti_peek else '关闭'}")
        if parts[0] == "金额全显" and len(parts) > 1:
            pm.set_full_amounts(parts[1] == "开")
            return Reply(f"金额全显已{'开启' if pm.full_amounts else '关闭（默认脱敏）'}")
        if parts[0] == "预览":
            return Reply(pm.render(" ".join(parts[1:])))
        if parts[0] == "撤回":
            tracker = RecallTracker(ctx.data_dir)
            alerts = tracker.pending_alerts()
            if not alerts:
                return Reply("暂无新的撤回提醒。")
            return Reply("\n".join(tracker.alert_text(a, pm) for a in alerts))
        return Reply("用法：隐私 脱敏 开/关；隐私 防窥屏 开/关；隐私 预览 <文本>；隐私 撤回")

    def _vault(ctx):
        passphrase = os.environ.get("WMB_VAULT_PASSPHRASE", "")
        if not passphrase:
            return None
        return vault.DataVault(ctx.data_dir, passphrase)

    def _vault_plugin(ctx, arg):
        v = _vault(ctx)
        if v is None:
            return Reply("保险箱未解锁：请先在运行环境设置 WMB_VAULT_PASSPHRASE（口令只用于本地派生加密密钥，不上传）。")
        parts = arg.split()
        if not parts or parts[0] == "概览":
            s = v.summary()
            return Reply(f"保险箱概览：联系人 {s['contacts']}，短信 {s['sms']}，账单 {s['bills']}。"
                         "数据仅来自你自愿导入的文件，可随时导出或一键删除。")
        if parts[0] == "删除全部":
            v.delete_all()
            return Reply("保险箱数据已全部删除（加密文件已移除，审计留痕）。")
        if parts[0] == "审计":
            trail = v.audit_trail()
            return Reply(f"审计记录 {len(trail)} 条，最近：" +
                         "；".join(t["action"] for t in trail[-5:]))
        if parts[0] == "导入联系人":
            n = v.import_contacts_csv(arg[len("导入联系人"):].strip())
            return Reply(f"已导入联系人 {n} 条。")
        if parts[0] == "导入短信":
            n = v.import_sms(arg[len("导入短信"):].strip())
            return Reply(f"已导入短信 {n} 条。")
        return Reply("用法：保险箱 概览 / 导入联系人 <CSV> / 导入短信 <文本> / 审计 / 删除全部")

    def _board_plugin(ctx, arg):
        v = _vault(ctx)
        if v is None:
            return Reply("余额看板需要先解锁保险箱（设置 WMB_VAULT_PASSPHRASE）。")
        parts = arg.split()
        if parts and parts[0] == "录入" and len(parts) >= 3:
            try:
                v.add_balance_manual(parts[1], float(parts[2]))
            except ValueError:
                return Reply("用法：余额 录入 <账户> <金额>")
            return Reply(f"已录入 {parts[1]} 余额。")
        if parts and parts[0] == "导入" and len(parts) >= 2:
            rest = arg.split(None, 2)
            n = v.import_bill(rest[2] if len(rest) > 2 else "", account=parts[1])
            return Reply(f"已导入 {parts[1]} 账单 {n} 笔。")
        return Reply(v.board(_privacy(ctx)))

    def _intel_plugin(ctx, arg):
        return Reply(intel.screening_briefing(intel.STARTER_CATALOGUE,
                                              industry=arg.strip()))

    def _subscribe_plugin(ctx, arg):
        engine = intel.SubscriptionEngine(ctx.data_dir)
        parts = arg.split()
        if parts and parts[0] == "取消" and len(parts) > 1:
            ok = engine.unsubscribe(parts[1])
            return Reply("已取消订阅。" if ok else "没有这个订阅。")
        if parts and parts[0] == "列表":
            kws = [s.keyword for s in engine.subs]
            return Reply("订阅中：" + ("、".join(kws) if kws else "（空）"))
        if parts:
            engine.subscribe(parts[0], industry=parts[1] if len(parts) > 1 else "")
            return Reply(f"已订阅关键词「{parts[0]}」，匹配到公开需求时会推送提醒（先核实真实性再跟进）。")
        return Reply("用法：订阅 <关键词> [行业]；订阅 列表；订阅 取消 <关键词>")

    def _site_plugin(ctx, arg):
        desk = site_service.WorkOrderDesk(ctx.data_dir)
        parts = ctx.turn.text.split()
        if parts and parts[0] in ("建站", "推广"):
            rest = parts[1:]
            if len(rest) < 2:
                return Reply(f"用法：{parts[0]} <行业> <目标> [预算档 included/basic/growth/custom]")
            kind = "site" if parts[0] == "建站" else "promotion"
            tier = rest[2] if len(rest) > 2 else "included"
            try:
                order = desk.create(kind, rest[0], rest[1], tier)
            except site_service.WorkOrderError as e:
                return Reply(str(e))
            return Reply(desk.intake_reply(order))
        if parts and parts[0] == "周报":
            return Reply(site_service.weekly_report(desk))
        if parts and parts[0] == "工单":
            orders = desk.open_orders()
            if not orders:
                return Reply("暂无进行中的工单。发「建站 <行业> <目标>」或「推广 <行业> <目标>」新建。")
            return Reply("\n".join(o.summary() for o in orders))
        return Reply("用法：建站 <行业> <目标>；推广 <行业> <目标>；工单；周报")

    router.register(Plugin("privacy_mask", ("隐私",), _privacy_plugin, pro=True,
                           help_text="隐私 脱敏/防窥屏/预览/撤回"))
    router.register(Plugin("vault", ("保险箱",), _vault_plugin, pro=True,
                           help_text="保险箱 概览/导入/审计/删除全部（企业版）"))
    router.register(Plugin("account_board", ("余额",), _board_plugin, pro=True,
                           help_text="余额 看板/录入/导入（企业版）"))
    router.register(Plugin("money_intel", ("情报",), _intel_plugin, pro=True,
                           help_text="情报 [行业]（企业版）"))
    router.register(Plugin("subscriptions", ("订阅",), _subscribe_plugin, pro=True,
                           help_text="订阅 <关键词>（企业版）"))
    router.register(Plugin("site_service", ("建站", "推广", "工单", "周报"),
                           _site_plugin, pro=True,
                           help_text="建站/推广/工单/周报（企业版）"))

    # --- v1.1.0: call analysis (live = enterprise, recording = personal Pro)
    call_state = {"session": None}

    def _transcriber(ctx):
        return call_analysis.default_transcriber(ctx_provider(ctx))

    def _call_store(ctx):
        return call_analysis.CallStore(ctx.data_dir)

    def _call_live(ctx, arg):
        session = call_state["session"]
        if session is None:
            session = call_analysis.CaptureSession(
                transcriber=_transcriber(ctx))
            call_state["session"] = session
            router.call_session = session
        action = arg.strip()
        if action in ("开始", "start", ""):
            return Reply(session.request_start())
        if action in ("确认", "同意", "confirm"):
            if session.confirm_consent():
                return Reply("已开始陪跑采集。通话中我会实时推送字幕摘要与金额/日期/承诺提醒；"
                             "说「通话陪跑 停止」结束并生成纪要。")
            return Reply("现在不在等待确认状态。先发「通话陪跑 开始」。")
        if action in ("取消", "cancel"):
            session.cancel()
            return Reply("已取消，未采集任何音频。")
        if action in ("暂停", "pause"):
            return Reply("已暂停采集。" if session.pause() else "当前不在采集状态。")
        if action in ("继续", "resume"):
            return Reply("已继续采集。" if session.resume() else "当前不在暂停状态。")
        if action in ("状态", "status"):
            return Reply(session.status_text() + "\n" +
                         session.analyzer.rolling_summary())
        if action in ("停止", "结束", "stop"):
            try:
                notes = session.stop()
            except call_analysis.CallError as e:
                return Reply(str(e))
            _call_store(ctx).save(notes)
            call_state["session"] = None
            router.call_session = None
            return Reply(call_analysis.notes_reply(notes))
        return Reply("用法：通话陪跑 开始 / 确认 / 暂停 / 继续 / 状态 / 停止")

    def _call_recording(ctx, arg):
        audio = ctx.extra.get("media_bytes") or b""
        if not audio:
            return Reply("把通话录音文件发给我，再发「录音分析」，我就转写并生成纪要。"
                         "只分析你本人参与的通话，请先征得对方同意。")
        try:
            notes = call_analysis.analyze_recording(
                audio, filename=ctx.extra.get("filename", ""),
                transcriber=_transcriber(ctx))
        except call_analysis.CallError as e:
            return Reply(str(e))
        _call_store(ctx).save(notes)
        return Reply(call_analysis.notes_reply(notes))

    def _call_notes(ctx, arg):
        store = _call_store(ctx)
        parts = arg.split()
        if not parts or parts[0] == "列表":
            items = store.list_notes()
            if not items:
                return Reply("暂无通话纪要。发录音文件加「录音分析」生成第一条。")
            return Reply("通话纪要：\n" + "\n".join(
                f"- {i['note_id']}（{i['duration']:.0f}秒，行动项 {i['actions']}）"
                for i in items))
        if parts[0] == "查看" and len(parts) > 1:
            notes = store.get(parts[1])
            return Reply(notes.render(with_transcript=True) if notes
                         else f"没有这条纪要：{parts[1]}")
        if parts[0] == "删除" and len(parts) > 1:
            return Reply("已删除这条纪要（加密存储已更新）。"
                         if store.delete(parts[1]) else f"没有这条纪要：{parts[1]}")
        if parts[0] == "导出" and len(parts) > 1:
            try:
                return Reply(text=f"纪要 {parts[1]} 已导出（JSON）。",
                             media=store.export(parts[1]).encode(),
                             media_type="file", filename=f"{parts[1]}.json")
            except call_analysis.CallError as e:
                return Reply(str(e))
        if parts[0] == "清空":
            store.wipe()
            return Reply("全部通话纪要已删除。")
        return Reply("用法：通话纪要 列表 / 查看 <编号> / 删除 <编号> / 导出 <编号> / 清空")

    def _call_keywords(ctx, arg):
        analyzer = call_analysis.IncrementalAnalyzer()
        parts = arg.split()
        store_path = os.path.join(ctx.data_dir, "call-keywords.json")
        keywords = list(call_analysis.DEFAULT_KEYWORDS)
        if os.path.exists(store_path):
            try:
                import json as _json
                keywords = _json.loads(open(store_path, encoding="utf-8").read())
            except Exception:
                pass
        if parts and parts[0] == "添加" and len(parts) > 1:
            if parts[1] not in keywords:
                keywords.append(parts[1])
        elif parts and parts[0] == "删除" and len(parts) > 1:
            keywords = [k for k in keywords if k != parts[1]]
        elif parts and parts[0] not in ("列表",):
            return Reply("用法：通话关键词 列表 / 添加 <词> / 删除 <词>")
        import json as _json
        with open(store_path, "w", encoding="utf-8") as fh:
            fh.write(_json.dumps(keywords, ensure_ascii=False))
        session = call_state.get("session")
        if session is not None:
            session.analyzer.set_keywords(keywords)
        return Reply("通话提醒关键词：" + "、".join(keywords))

    router.register(Plugin("call_live", ("通话陪跑", "陪跑"),
                           _call_live, pro=True,
                           help_text="通话陪跑 开始/确认/停止（企业版）",
                           owner_only=True))
    router.register(Plugin("call_recording", ("录音分析", "录音"),
                           _call_recording, pro=True,
                           help_text="发录音文件后发「录音分析」",
                           owner_only=True))
    router.register(Plugin("call_notes", ("通话纪要",),
                           _call_notes, pro=True,
                           help_text="通话纪要 列表/查看/删除/导出",
                           owner_only=True))
    router.register(Plugin("call_keywords", ("通话关键词",),
                           _call_keywords, pro=True,
                           help_text="通话关键词 列表/添加/删除",
                           owner_only=True))

    # --- v1.1.0: forward advisor + group companion + persona direct chat
    def _advisor_store(ctx):
        return advisor.AdvisorStore(ctx.data_dir)

    def _parse_contact(arg: str) -> tuple[str, str]:
        text = arg.strip()
        if text.startswith("@"):
            parts = text[1:].split(None, 1)
            if len(parts) == 2:
                return parts[0], parts[1]
        return "对方", text

    def _advisor_plugin(ctx, arg):
        store = _advisor_store(ctx)
        contact, text = _parse_contact(arg)
        if not text:
            image = ctx.extra.get("media_bytes") or ctx.extra.get("image") or b""
            if image:
                provider = ctx_provider(ctx)
                if provider is None or not provider.available():
                    return Reply(advisor.OCR_UNAVAILABLE)
                try:
                    text = provider.ocr(image)
                except ProviderError:
                    return Reply(advisor.OCR_UNAVAILABLE)
                if not text.strip():
                    return Reply("截图里没识别到文字，把对方的话复制成文字发我试试。")
            else:
                return Reply("把对方的消息转发给我（或发截图），我分析语气和意图，"
                             "给你 3 条可选回复。格式：参谋 @联系人 <对方的话>")
        style = None
        for s in advisor.STYLES:
            if text.startswith(s):
                style = s
                text = text[len(s):].strip(" ：:")
                break
        store.add_turn(contact, "theirs", text)
        history = store.history(contact)
        analysis = advisor.analyze_message(text, context=history)
        suggestions = advisor.suggest_replies(
            analysis, text, style=style, provider=ctx_provider(ctx),
            context=history)
        store.set_suggestions(contact, suggestions)
        prefs = store.preferences(contact)
        reply = advisor.format_advice(analysis, suggestions, contact)
        if prefs:
            reply += "\n对方偏好记忆：" + "；".join(
                f"{k}：{v}" for k, v in prefs.items())
        return Reply(reply)

    def _relay_plugin(ctx, arg):
        store = _advisor_store(ctx)
        parts = arg.split()
        if not parts or not parts[0].isdigit():
            return Reply("用法：帮我发 <序号> [联系人]（先用「参谋」拿到可选回复）")
        idx = int(parts[0])
        contact = parts[1] if len(parts) > 1 else "对方"
        suggestions = store.last_suggestions(contact)
        if not (1 <= idx <= len(suggestions)):
            return Reply(f"没有第 {idx} 条可选回复，先发「参谋 <对方的话>」生成。")
        chosen = suggestions[idx - 1]["text"]
        marked = advisor.relay_text(chosen)
        store.add_turn(contact, "ours", chosen)
        target = store.sender_id_for(contact)
        if target:
            return Reply(text=f"已以助手身份代发给{contact}（带助手标识，不冒充你）。",
                         relay_to=target, relay_text=marked)
        return Reply(text="代发内容已备好（带助手标识）。对方还没和机器人直聊过，"
                          "你复制下面这条发过去即可：\n" + marked)

    def _advisor_admin(ctx, arg):
        store = _advisor_store(ctx)
        parts = arg.split()
        if parts and parts[0] == "删除" and len(parts) > 1:
            return Reply(f"已删除与{parts[1]}的参谋上下文与偏好记忆。"
                         if store.delete_thread(parts[1])
                         else f"没有{parts[1]}的记录。")
        if parts and parts[0] == "清空":
            store.wipe()
            return Reply("参谋上下文与偏好记忆已全部删除。")
        if parts and parts[0] == "绑定" and len(parts) > 2:
            store.bind_sender(parts[1], parts[2])
            return Reply(f"已把{parts[1]}与直聊账号绑定，代发可直接送达。")
        contacts = store.contacts()
        return Reply("参谋记忆联系人：" + ("、".join(contacts) if contacts else "（空）")
                     + "。用法：参谋记忆 删除 <联系人> / 清空 / 绑定 <联系人> <账号ID>")

    def _persona_plugin(ctx, arg):
        store = _advisor_store(ctx)
        parts = arg.split()
        if len(parts) >= 2 and parts[0] in ("开", "关"):
            store.set_persona(parts[1], parts[0] == "开")
            if parts[0] == "开":
                return Reply(f"已为{parts[1]}开启情话陪聊：对方和机器人直聊时我会温柔陪聊，"
                             "首条消息会表明助手身份，绝不冒充你。")
            return Reply(f"已关闭{parts[1]}的情话陪聊。")
        return Reply("用法：情话陪聊 开 <联系人> / 情话陪聊 关 <联系人>")

    def _group_plugin(ctx, arg):
        context = ctx.extra.get("group_context") or []
        if arg.strip():
            context = list(context) + [arg.strip()]
        if not context:
            return Reply("把群里最近几句发我，或在群里 @我，我给你接话建议。")
        suggestions = advisor.group_suggestions(context,
                                                provider=ctx_provider(ctx))
        lines = ["接话建议（你挑一条发，我不主动插话）："]
        for i, s in enumerate(suggestions, 1):
            lines.append(f"{i}. {s.text}\n   为什么：{s.rationale}")
        return Reply("\n".join(lines))

    router.register(Plugin("advisor", ("参谋", "转发参谋", "转发"),
                           _advisor_plugin, pro=True,
                           help_text="参谋 @联系人 <对方的话>（截图亦可）",
                           owner_only=True))
    router.register(Plugin("advisor_relay", ("帮我发", "代发"),
                           _relay_plugin, pro=True,
                           help_text="帮我发 <序号> [联系人]（助手标识代发）",
                           owner_only=True))
    router.register(Plugin("advisor_admin", ("参谋记忆",),
                           _advisor_admin, pro=True,
                           help_text="参谋记忆 删除/清空/绑定（主人）",
                           owner_only=True))
    router.register(Plugin("persona_chat", ("情话陪聊",),
                           _persona_plugin, pro=True,
                           help_text="情话陪聊 开/关 <联系人>（主人）",
                           owner_only=True))
    router.register(Plugin("group_advice", ("接话",),
                           _group_plugin, pro=True,
                           help_text="接话（群聊上下文接话建议）"))

    def _fallback(ctx, text):
        store = _advisor_store(ctx)
        contact = store.persona_for_sender(ctx.sender)
        if contact:
            reply = chat_reply(memory, ctx.sender, text,
                               ctx_provider(ctx), persona="sweet")
            store.add_turn(contact, "theirs", text)
            store.add_turn(contact, "ours", reply)
            if store.disclose_identity(contact):
                reply = advisor.IDENTITY_LINE + "\n" + reply
            return Reply(reply)
        return Reply(chat_reply(memory, ctx.sender, text, ctx_provider(ctx)))

    router.set_fallback(_fallback)
    router.social = social  # exposed for daemon friend-request handling
    router.memory = memory
    router.call_session = None
    return router


# --------------------------------------------------------------- handlers

def _block_cmd(social: SocialManager, arg: str) -> str:
    parts = arg.split()
    if not parts:
        return f"当前规则：{social.rules_summary()}"
    if parts[0] == "关键词" and len(parts) > 1:
        social.add_keyword(parts[1])
        return f"已添加屏蔽关键词：{parts[1]}"
    if parts[0] == "解除" and len(parts) > 1:
        social.unblock(parts[1])
        return f"已解除屏蔽：{parts[1]}"
    social.block(parts[0])
    return f"已屏蔽：{parts[0]}（其消息将被丢弃）"


def _mute_cmd(social: SocialManager, arg: str) -> str:
    parts = arg.split()
    if not parts:
        return f"静音名单：{social.rules_summary()['muted']}"
    if parts[0] == "解除" and len(parts) > 1:
        social.unmute(parts[1])
        return f"已解除静音：{parts[1]}"
    social.mute(parts[0])
    return f"已静音：{parts[0]}（其消息将不再回复）"


def _strict_cmd(ctx: Context, arg: str) -> str:
    access = ctx.extra.get("access")
    if access is None:
        return "严格模式需要在守护进程中切换（当前运行方式未接入访问控制）。"
    action = arg.strip()
    if action in ("开", "on"):
        access.set_strict_mode(True)
        return "严格模式已开启：陌生人消息只进待批名单、不回复，批准后才放行。"
    if action in ("关", "off"):
        access.set_strict_mode(False)
        return "严格模式已关闭：普通用户默认获得实质回复（免费层），Pro 功能给升级卡。"
    return f"严格模式当前：{'开' if access.strict_mode else '关'}。用法：严格模式 开/关"


def _quiet_cmd(social: SocialManager, arg: str) -> str:
    if arg.strip() in ("关", "off", ""):
        social.clear_quiet_hours()
        return "免打扰已关闭"
    m = re.match(r"(\d{1,2})-(\d{1,2})", arg.strip())
    if not m:
        return "用法：免打扰 23-8（23点到次日8点）"
    social.set_quiet_hours(int(m.group(1)), int(m.group(2)))
    return f"免打扰时段：{m.group(1)}:00-{m.group(2)}:00（只落盘不推送提醒）"


def _ledger_cmd(ledger: daily.Ledger, arg: str) -> str:
    from datetime import datetime
    parts = arg.split()
    if not parts or parts[0] == "汇总":
        now = datetime.now()
        s = ledger.month_summary(now.year, now.month)
        return (f"本月记账：收入 ¥{s['income']}，支出 ¥{s['expense']}，"
                f"净 ¥{s['net']}（{s['count']} 笔）")
    kind = "income" if parts[0] in ("收入", "income") else "expense"
    nums = [p for p in parts if re.fullmatch(r"\d+(\.\d+)?", p)]
    if not nums:
        return "用法：记账 支出 35 午餐 / 记账 收入 5000 工资 / 记账 汇总"
    note = " ".join(p for p in parts if p not in nums and p not in ("支出", "收入"))
    ledger.add(float(nums[0]), note, kind)
    return f"已记账：{'收入' if kind == 'income' else '支出'} ¥{nums[0]} {note}"


def _memo_cmd(memos: daily.MemoStore, arg: str) -> str:
    if not arg.strip():
        pending = memos.pending()
        if not pending:
            return "暂无备忘。用法：提醒 明天15:00 开会"
        return "待办：\n" + "\n".join(f"- {m['text']}" for m in pending)
    ts = daily.parse_remind_time(arg)
    memos.add(arg, remind_at=ts)
    if ts:
        from datetime import datetime
        return f"已设置提醒：{datetime.fromtimestamp(ts).strftime('%m-%d %H:%M')}「{arg}」"
    return f"已记备忘：「{arg}」"


def _calc_cmd(arg: str) -> str:
    try:
        return f"{arg} = {daily.calculate(arg):g}"
    except Exception as e:
        return f"算式无效：{e}"


def _rate_cmd(rates: daily.RateProvider, arg: str) -> str:
    parts = arg.split()
    if len(parts) < 3:
        return "用法：汇率 100 USD CNY"
    try:
        return rates.convert(float(parts[0]), parts[1], parts[2])
    except ValueError:
        return "用法：汇率 100 USD CNY"


def _phone_cmd(arg: str) -> str:
    parts = arg.split()
    if len(parts) < 2:
        return "用法：电话 张三 13900000000"
    return daily.phone_card(parts[0], parts[1])


def _birthday_cmd(store: daily.BirthdayStore, arg: str) -> str:
    parts = arg.split()
    if len(parts) >= 2:
        m = re.match(r"(\d{1,2})[-/](\d{1,2})", parts[1])
        if m:
            store.add(parts[0], int(m.group(1)), int(m.group(2)))
            return f"已记录：{parts[0]} 生日 {m.group(1)}月{m.group(2)}日"
    ups = store.upcoming(days=30)
    if not ups:
        return "近期 30 天无生日/纪念日。用法：生日 张三 3-5"
    return "\n".join(f"- {u['name']} {u['kind']} {u['date']}（还有{u['in_days']}天）" for u in ups)


def _clean_cmd(arg: str) -> Reply:
    if not arg.strip():
        return Reply(text="用法：清洗 <CSV内容>（把表格文本发过来）")
    cleaned, report = office.clean_csv(arg)
    text = (f"清洗完成：{report['rows_in']} 行 -> {report['rows_out']} 行，"
            f"去重 {report['duplicates_removed']}，删空行 {report['empty_rows_removed']}，"
            f"删空列 {report['empty_cols_removed']}。整理后文件见附件。")
    return Reply(text=text, media=cleaned.encode(), media_type="file",
                 filename="cleaned.csv")


def _invoice_cmd(arg: str) -> str:
    if not arg.strip():
        return "用法：对账 <发票CSV，含发票号码/销售方/金额等列>"
    r = office.reconcile_invoices(arg)
    lines = [f"共 {r['count']} 张发票，金额合计 ¥{r['total']}"]
    if r["duplicates"]:
        lines.append(f"重复票行号：{r['duplicates']}")
    else:
        lines.append("未发现重复票")
    return "\n".join(lines)


def _meeting_cmd(arg: str) -> str:
    if not arg.strip():
        return "用法：纪要 <会议记录文本>"
    actions = office.extract_actions(arg)
    if not actions:
        return "未抽取到行动项（需含「某人负责某事」式表述）"
    return "行动项：\n" + "\n".join(
        f"- {a['owner']}：{a['task']}" + (f"（截止 {a['deadline']}）" if a["deadline"] else "")
        for a in actions)


def _payroll_cmd(arg: str) -> str:
    m = re.search(r"\d+(\.\d+)?", arg)
    if not m:
        return "用法：薪资 20000（月薪估算）"
    r = office.estimate_payroll(float(m.group(0)))
    return (f"税前 ¥{r['gross']}，社保公积金 ¥{r['social_total']}，"
            f"个税估算 ¥{r['tax_monthly_estimate']}，到手估算 ¥{r['net_estimate']}。"
            f"\n{r['note']}")


def _tidy_cmd(arg: str) -> Reply:
    if not arg.strip():
        return Reply(text="用法：整理 <表格数据>")
    r = office.tidy_data(arg)
    return Reply(text=f"{r['summary']}\n\n{r['markdown']}",
                 media=r["csv"].encode(), media_type="file", filename="tidy.csv")


def _watermark_cmd(ctx: Context, arg: str) -> Reply:
    from . import watermark as wm
    data = ctx.extra.get("media_bytes") or ctx.extra.get("image") or b""
    mtype = ctx.extra.get("media_type") or "image"
    try:
        out, out_type, filename, report = wm.handle_watermark_command(
            data, mtype, arg)
    except wm.WatermarkError as e:
        return Reply(text=str(e))
    return Reply(text=report, media=out, media_type=out_type,
                 filename=filename)


def _gif_cmd(arg: str) -> Reply:
    text = arg.strip()
    if not text:
        return Reply(text="用法：动图 <文字>（如 动图 HAPPY）/ 动图 倒计时")
    if text in ("倒计时", "countdown"):
        data = gif.countdown_gif()
        return Reply(text="倒计时动图做好了", media=data,
                     media_type="image", filename="countdown.gif")
    data = gif.text_gif(text.upper()[:24])
    return Reply(text=f"动图做好了：{text}", media=data,
                 media_type="image", filename="text.gif")


def _copy_cmd(provider, arg: str) -> str:
    parts = arg.split()
    kind_map = {"朋友圈": "moments", "小红书": "xiaohongshu",
                "广告": "ad", "祝福": "blessing"}
    kind = "moments"
    tone = "warm"
    rest = []
    for p in parts:
        if p in kind_map:
            kind = kind_map[p]
        elif p in ("温馨", "俏皮", "文艺"):
            tone = p
        else:
            rest.append(p)
    return creative.copywriting(kind, " ".join(rest) or "生活", tone, provider)


def _love_cmd(arg: str) -> str:
    parts = arg.split()
    mode, name = "gentle", "你"
    for p in parts:
        if p in ("土味", "温柔", "文艺"):
            mode = p
        else:
            name = p
    import time as _t
    return creative.love_talk(name, mode, seed=int(_t.time()) % 97)
