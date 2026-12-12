# Changelog

## 1.8.46 — 2026-12-12
- Round-interval ALERT rate limit (daily patrol): the supervisor
  invokes the watchdog every ~30s, so a >900s cron-round gap
  re-alerted on every invocation until the next round completed
  (287 identical lines). The same last_round now alerts at most
  once per 600s (round-alert.state); a new completed round
  resets the throttle. Tests: test_watchdog_interval +1.

## 1.8.45 — 2026-12-11
- Egress proxy env fix (LOP-121): a daemon launched from the
  systemd supervisor chain inherited no https_proxy and every
  poll died with SSL WRONG_VERSION_NUMBER (314 failures, ~26
  min inbound-dead with a fresh heartbeat). The watchdog now
  snapshots proxy env to a 0600 proxy.env when present and
  sources it when absent; the supervisor unit loads it via
  EnvironmentFile. Recovery is judged by business evidence
  (poll errors stop), not heartbeat freshness. Tests:
  test_watchdog_proxy (2).

## 1.8.44 — 2026-12-11
- Independent supervision (round311 VM-replacement death went
  undiscovered for 28 min because cron rounds coalesced with the
  outage): wmb-supervisor systemd service runs the watchdog every
  30s, decoupled from cron scheduling; the cron watchdog
  reinstalls it after VM replacement wipes /etc. Brake long-death
  override: a daemon confirmed dead with heartbeat >900s restarts
  despite the >=2/hour brake (brake stops loops, not recovery).
  Watchdog timestamps fixed to UTC (VM replacement flipped local
  time CST->UTC and broke window math); rounds log parsed as
  Asia/Shanghai. Tests: brake 7, interval 6.

## 1.8.43 — 2026-12-11
- Self-test round 3 fixes: MessageDispatcher dedupes duplicate
  message_id submissions (S11 produced 3 replies for one message);
  text-only messages now carry an explicit no-attachment note so
  the model asks for the file instead of claiming receipt (S5).

## 1.8.42 — 2026-12-11
- Self-test round 2 fixes: atomic send-slot claim so the
  first-response ack can never land after the substantive answer
  (handler waits briefly for an in-flight ack; order is always
  ack -> answer); language-matched first-response ack (English
  customers get an English ack); keyword-overlap gate (generic
  bigrams excluded) so an off-topic draft falls back to the
  neutral ack. Regression tests: tests/test_first_response_claim.py (3).

## 1.8.41 — 2026-12-11
- Self-test fixes (bridge self-test, 12 scenarios): (1) deployment
  daemon used _REPLIED_GUARD/_SENDING without defining them —
  every text reply raised NameError after writing the replied
  marker and before sending, silently losing the reply; both are
  now defined at module level. (2) recent_texts()/latest_ctx()
  crashed on a missing inbox directory, killing text handlers on
  fresh installs; both now return empty context. (3) Image
  download-failure branch asked the customer to resend and
  disclosed the failure, violating the customer rules; it now
  opens a background-retry case and sends the processing script.
  Regression tests: tests/test_missing_inbox.py (4).

## 1.8.40 — 2026-12-11
- Watchdog round306 fixes: the round-interval ALERT now compares
  against the last COMPLETED round line (the worker's first-read
  line for the current round masked a real 1084s gap); accounting
  reads/writes honor WMB_BRIDGE_HOME / WMB_HEALTH_FIVE hooks so
  injection tests no longer pollute production health-five.log
  (8 test rows at 07:02 UTC); grep -c counters no longer emit a
  double-zero arithmetic error on missing logs. Regression test:
  test_first_read_line_does_not_mask_gap.

## 1.8.39 — 2026-12-11
- Silent-death visibility (LOP-113): daemon and reply guard write
  one exit-reason line on every in-process exit path (signal /
  systemexit / unhandled / unknown) via wechat_muse_bridge.exitlog;
  poll-error streaks are marked at 5/20/60. The watchdog writes an
  ALERT round-interval line when the previous round is >900s old,
  and an ALERT died-without-exit-line inference when it restarts a
  daemon whose log has no exit line after its last start (external
  kill). Injection tests: tests/test_exitlog.py,
  tests/test_watchdog_interval.py.
- Fast first-response send: send_text(fast=True) makes one attempt
  under a 1.2s hard cap instead of the 30s retry budget (seq63
  first response was 23.0s). Failure still queues pending text.
  Injection tests: tests/test_fast_send.py.

## 1.8.38 — 2026-12-11
- Reply-guard coverage ALERTs are rate-limited to one line per key
  per 600s (alert_once). The 10s scan loop previously re-alerted
  the same stale pending item every cycle — reply-guard.log grew
  to 332KB of identical stale lines, burying real signals.
  Guard shipped in tools/wmb_reply_guard.py with injection tests
  (tests/test_reply_guard_alerts.py). 716 tests.

## 1.8.22 — 2026-12-10
- L035 hard deadlines everywhere: every external call now sits behind a
  wall-clock deadline (thread-join hard_call), not just a per-read idle
  timeout. A slow-drip response resets idle timeouts forever — that is
  how vision hung >5min on a real customer video (seq53).
- Model chain: one absolute deadline shared by all layers and the
  regeneration; a layer never starts when the remaining budget is
  spent. Cross-check judge gets its own capped budget.
- Downloads: per-chunk hard cap from the route deadline; a hard
  timeout breaks the route instead of sleep-retrying past the wall.
- Retries share one budget (call_with_retry budget_seconds); provider
  chat/transcription calls hard-capped. Injection tests
  (tests/test_deadlines.py) simulate slow-drip responses and assert
  cutoff within budget x1.1. 656 tests.


## 1.8.21 — 2026-12-10

- 看门狗重启制动计数改以 daemon.log 的「daemon started」行为准（外部受控重启自动计入，不再低估），跨日日期自最新行向后回推，窗口双端 (now-3600, now]；daemon.log 缺失时回退 watchdog.log。新增注入回归 test_g_external_restarts_counted_from_daemon_log。
- 客户回复三查口径落地系统提示（先接情绪与确认意思、等待给时限、短句对短句），README 测试数同步。
- 测试 648 → 649。


## 1.1.0 — 2026-12-10

- 回复策略（先回复，然后模糊理解需求）：每条消息 1 秒内先发带需求理解的即时回应，随后给实质结果；模糊说法按最可能意图直接行动（如「图上的字去掉」→去水印），意图不明给 2-3 个猜测选项一句话可选；敷衍「收到」列为缺陷并有测试断言拦截。
- 分层回复：普通用户默认实质回复（免费层：聊天、翻译、文案情话基础版、记账提醒等），Pro 触发给升级卡片；陌生人首条欢迎语加能力简介；按人限流加超限提示；敏感请求（主人隐私、骚扰代发、冒充）礼貌拒绝；主人可屏蔽/静音；严格模式（默认关）恢复待批-only。异常路径兜底回复全覆盖，禁止无声丢弃。
- 绑定问候：扫码绑定成功后先发问候（绑定成功加身份介绍），再发功能清单（能力加引导试用），然后进入正常问答；顺序固定、持久化标记只发一次，会话恢复时首条消息补发。
- 通话分析：实时通话陪跑（企业版）——本地采集状态机、同意门控（未确认零采集、停止后零采集，测试断言）、流式转写接口（OpenAI 兼容 provider 可插拔、本地 mock 转写器）、增量分析（关键词/金额/日期/承诺抽取、行动项草稿、情绪走向）、通话纪要（结论/行动项/关键数字/情绪走向）；录音分析（个人 Pro 起）支持长录音分段；纪要加密存储（PBKDF2+AES）可删可导出。边界写明：iLink 拿不到微信通话音频，不监听、不拦截第三方通话，使用须遵守当地录音法规。
- 转发参谋（个人 Pro 起）：转发文本/截图（OCR 可插拔）分析语气情绪意图，三档回复（温柔体贴/幽默调侃/土味情话）附理由；多轮上下文与偏好记忆（加密存、可删）；生日/纪念日/情绪低落/约定信号提醒；助手身份标识代发（绝不冒充本人）；群聊接话建议（只在被 @ 时）；情话陪聊人设（首条明示 AI 身份）。边界写明：机器人看不到用户与他人的私聊。
- 意图理解引擎 intent.py：精确触发（最长前缀）+ 模糊同义词 + 选项机制，本地实测 0.020 ms/msg；通话流式分析实测 0.04 ms/块（mock ASR），1 小时录音分析 8 ms，参谋分析加三档回复 0.03 ms。
- 测试 413 → 526（新增通话分析 35、回复策略 44、转发参谋 32、严格模式等 4），含随机对照与零采集/删除/代发标识断言。

## 1.0.0 — 2026-12-10

首个公开版本。

- iLink 客户端核心：二维码登录状态机、长轮询游标推进与退避重连、文本收发、媒体上传全链路（AES-128-ECB）、context_token 主动推送、健康检查（退出码 0/1/2）。
- 可靠性：落盘消息队列（至少一次、崩溃恢复、去重）、连发合并、发送回显核对、告警节流。
- 安全：白名单默认拒绝与 Owner 绑定窗口、待批名单、令牌文件 0600、审计日志。
- 五大功能类：社交管理、办公自动化、创作生成、日常助手、收费分层，全部插件化。
- 企业版：私密防护、加密数据保险箱、账户余额看板、赚钱情报、建站推广工单。
- 收费：核心 MIT 免费；Pro 60 天试用；个人 ¥10/月或 ¥99 买断、商家 ¥299、企业 $999；离线 RSA 许可证。
- 月付全周期：到期前 3 天/1 天续费提醒、7 天宽限每日提醒、宽限后 Pro 自动锁定、续费激活即恢复、升级提示卡片 24 小时去重。
- 媒体修复（Pro）：照片去水印（区域修复/半透明减弱/四角检测）、视频去水印（帧序列与 GIF 本地管线、MP4 可选 ffmpeg、闪烁检测）；仅限自有或已获授权媒体。
- 二维码接口按官方端点实测修正为 GET（get_bot_qrcode/get_qrcode_status，字段 qrcode/qrcode_img_content/ilink_bot_id）；qrcode 命令输出 PNG；入站媒体解析与下载打通。
- 413 个测试全过（含随机对照），本地 mock 基准随仓库发布。
