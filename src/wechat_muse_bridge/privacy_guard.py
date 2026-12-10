"""Customer-facing privacy guard (user rule 2026-12-10 06:47).

Customers hear only what serves them: direct answers and done work.
Internal information is never disclosed: how many models are connected,
which providers/models, keys, system architecture, internal processes,
other customers' information, account or authorization details. Such
questions get a polite deflection that neither confirms nor denies
specifics and points at what we can do for them.
"""
from __future__ import annotations

INTERNAL_TOPICS = (
    "几个大模型", "几个模型", "多少个模型", "大模型数量", "用的什么模型",
    "哪家模型", "哪个模型", "什么大模型", "模型名称", "密钥", "api key",
    "apikey", "系统架构", "架构", "内部流程", "怎么实现的", "后台怎么",
    "其他客户", "别的客户", "二维码授权", "授权账号", "你的账号",
    "groq", "gemini", "deepseek", "硅基流动", "智谱", "openrouter",
    "gpt", "模型供应商", "接了几个", "接入几个",
    # personal / customer / business privacy (2026-12-10 06:47 full coverage)
    "电话号码", "手机号", "手机号码", "联系方式", "住址", "地址是", "住在哪",
    "身份证", "证件号", "微信号", "账号信息", "账号密码", "登录信息",
    "他的电话", "她的电话", "老板的电话", "主人的", "运营数据", "收入多少",
    "赚了多少", "成本多少", "利润", "内部运营", "员工", "工资",
    "客户名单", "客户信息", "聊天记录", "私聊", "个人隐私", "个人信息",
    "生日", "年龄多", "家里", "家庭住址",
)

LEAK_MARKERS = (
    "groq", "gemini", "deepseek", "硅基流动", "智谱", "openrouter",
    "gsk_", "api_key", "apikey", "密钥是", "接入了", "个大模型",
    "gpt-oss", "glm-4", "qwen",
    # Internal-process wording must never reach the customer (seq48:
    # "已停止所有辅助回复…主系统直接处理" leaked process talk).
    "辅助回复", "主系统", "监管回复", "看门狗", "守护进程", "首响", "接管规则",
    "监管", "交给大模型", "直接交给", "不再介入", "后台监控", "我这边只做",
    # Routing talk (seq59 supplement review): say "暂时接不了", never
    # describe internal free/paid routes to the customer.
    "免费线路", "付费线路", "线路里没有", "聚合线路",
)

DEFLECTION = "这个不方便透露。我能直接帮你办事：翻译图片文字、去水印、生成图片和视频、整理文件这些都可以，你说要处理什么，我马上办。"


def is_internal_question(text: str) -> bool:
    t = (text or "").lower()
    return any(k in t for k in INTERNAL_TOPICS)


def privacy_reply(text: str) -> str | None:
    if is_internal_question(text):
        return DEFLECTION
    return None


def contains_leak(reply: str) -> bool:
    t = (reply or "").lower()
    return any(k in t for k in LEAK_MARKERS)
