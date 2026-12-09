# wechat-muse-bridge

Connect your Muse personal assistant to WeChat via Tencent's official
ClawBot / iLink bot protocol: scan a QR code, then command your assistant
from WeChat — messaging, proactive push, office automation, creative
generation, and daily assistance in one zero-dependency Python tool.

The core bridge is MIT-licensed and free forever; Pro features come with a
60-day free trial. 526 tests pass (including randomized reference tests),
all against a local mock server; real-gateway integration points are
listed at the end.

## Quickstart (3 steps)

1. Scan to log in: `wechat-muse-bridge login`
2. Bind the owner: `wechat-muse-bridge bind`, then send the bot its first WeChat message
3. Start the daemon: `wechat-muse-bridge poll` (full command routing by default; `--echo` demo, `--llm` for OpenAI-compatible APIs)

Local mock demo (output verbatim from a real run):

```bash
PYTHONPATH=src python3 -m wechat_muse_bridge.cli --data-dir /tmp/wmb-demo demo
```

```
[demo] qrcode_id: qr-mock-1
[demo] 登录成功 account_id=mock-bot-1
[demo] 机器人回复 -> owner-wx: 绑定成功！你好，我是你的 Muse 助理，已经接入微信了。以后直接在这里发消息，就能指挥我干活。
[demo] 机器人回复 -> owner-wx: 我能帮你做的事：查天气、翻译、记账、设提醒、算汇率、写文案和情话、处理表格文件、去水印、做动图，还能分析通话录音、帮你想怎么回复别人。先试一句吧，比如「天气 杭州」或「那个图上的字去掉」。
[demo] 机器人回复 -> owner-wx: 你说的是「你好
帮我记一下
明天下午三点开会」。这是演示模式，我先陪你聊聊；正式模式下我能直接帮你查天气、翻译、记账、提醒、写文案，发「天气 杭州」就能试。
[demo] 机器人回复 -> owner-wx: 收到，你应该是想去水印，我先按这个来处理。
[demo] 机器人回复 -> owner-wx: 你说的是「那个图上的字去掉」。这是演示模式，我先陪你聊聊；正式模式下我能直接帮你查天气、翻译、记账、提醒、写文案，发「天气 杭州」就能试。
[demo] 机器人回复 -> stranger-wx: 你好，我是 Muse 助理的微信机器人，很高兴认识你。我能直接帮你：聊天问答、翻译、记账、提醒、查天气、算汇率、写文案、说情话。直接发消息就行，比如「天气 杭州」或「翻译 hello」。
收到，我在呢，陪你聊。
[demo] 机器人回复 -> stranger-wx: 你说的是「在吗」。这是演示模式，我先陪你聊聊；正式模式下我能直接帮你查天气、翻译、记账、提醒、写文案，发「天气 杭州」就能试。
[demo] owner=owner-wx pending=['stranger-wx']
[demo] stats={'received': 5, 'replied': 7, 'denied': 0, 'errors': 0, 'acked': 0, 'fallbacks': 0, 'rate_limited': 0, 'instant': 2}
State: trial
Tier: personal
Scenario: personal
Pro enabled: True
trial: 59 days left
个人版: CNY 10/月 或 CNY 99 买断
商家版: CNY 299 买断（商用授权+客服模板）
企业版: USD 999 买断（多实例+部署支持）
Personal monthly: https://dishaodev.gumroad.com/l/wechat-muse-bridge-pro-personal-monthly
Personal lifetime: https://dishaodev.gumroad.com/l/wechat-muse-bridge-pro-personal-lifetime
Business: https://dishaodev.gumroad.com/l/wechat-muse-bridge-business-lifetime
Enterprise: https://dishaodev.gumroad.com/l/wechat-muse-bridge-enterprise-lifetime
Activate: wechat-muse-bridge license activate <key>
```

## Features

| Category | Features | Tier |
|---|---|---|
| Core bridge | QR login, long-poll receive, text send, media upload (AES-128-ECB), proactive push, durable queue, burst merging, health checks | Free |
| Social | Friend-request auto-accept + welcome, bot QR card, pending list, per-sender block/mute, keyword filters, quiet hours | Free basics / Pro |
| Reply policy | Reply first, then understand: instant reply within 1s carrying a preliminary understanding, fuzzy phrasing acted on by most-likely intent, 2-3 guessed options when unsure, tiered replies for the public, per-sender rate limits, optional strict mode | Free |
| Call analysis | Live call co-pilot (local capture, streaming transcription, keyword + money/date/commitment alerts, action drafts), recording analysis, call notes (conclusions/actions/key numbers/emotion trend), encrypted storage with delete/export | Co-pilot: Enterprise; recordings: Personal Pro+ |
| Forward advisor | Forwarded text/screenshot (OCR) tone-emotion-intent analysis, 3 styled replies (gentle/humorous/cheesy) with rationales, multi-turn context + preference memory, signal alerts (birthday/anniversary/low mood/agreements), identity-marked relay, group-chat suggestions, sweet-talk persona | Personal Pro+ |
| Office | CSV/XLSX cleaning, invoice reconciliation, meeting actions, payroll estimate, data tidying, PDF text summary | Pro |
| Creative | Image generation/editing routes, pure-Python GIF making, copywriting, love-talk modes, multi-turn chat memory | Pro |
| Media repair | Photo watermark removal (region inpaint, translucent weakening, corner auto-detect), video watermark removal (frame/GIF pipeline, optional ffmpeg for MP4), flicker check | Pro |
| Daily | Ledger, memos & reminders, translation, calculator, rates, weather, birthdays, daily briefing, phone cards, voice interfaces | Free basics / Pro |
| Privacy | Auto-masking (amounts, IDs, phones, cards), anti-peek briefings, recall alerts | Pro (Personal+) |
| Enterprise | Encrypted data vault, account balance board, money-intelligence briefings, opportunity subscriptions, website/promotion work orders | Enterprise |

Generation features run through pluggable providers (Muse hook — see
examples/muse-hook/ — or OpenAI-compatible APIs). Without a provider the
tool says so explicitly; it never fakes generation.

## Benchmarks (local mock measurements)

Measured on this machine against the bundled mock iLink server; they do
not describe real WeChat gateway latency. Re-run:
`PYTHONPATH=src python3 benchmarks/bench.py`

```
wechat-muse-bridge benchmarks (local mock measurements / 本地 mock 实测)
- mock long-poll throughput: 145,947 msg/s
- burst merge 1000 msgs: 2.1 ms
- queue crash recovery (5000 msgs): 29.9 ms
- AES-128-ECB encrypt throughput: 136 KiB/s
- text GIF encode: 12.4 ms (2669 bytes)
- CSV clean throughput: 367,736 rows/s (dupes removed: 5000)
- router dispatch latency: 0.06 ms/msg
- watermark inpaint 320x240 (70x32 region): 84.7 ms
- call co-pilot streaming (mock ASR): 0.04 ms/chunk (23,267 chunks/s)
- 1h recording analysis: 8 ms (121 key numbers extracted)
- intent understanding latency: 0.020 ms/msg
- advisor analysis + 3 suggestions: 0.03 ms
```

## Comparison

Feature-presence check against public READMEs (2026-12-10): GitHub
topic:wechat-bot (413 repos), topic:ilink (121), muse+wechat search (73).
Presence only, no quality claims.

| Feature | Typical iLink bridges | wechat-muse-bridge |
|---|---|---|
| QR login, text messaging | Yes | Yes |
| Media send/receive | Some | Yes (full AES-128-ECB chain) |
| Proactive push | Some | Yes (context-token cache) |
| Whitelist / pending list | Some | Yes (default-deny) |
| Durable queue + crash recovery | Rare | Yes (at-least-once + dedupe) |
| Burst merging | Rare | Yes |
| Office automation | No | Yes |
| Local GIF making | No | Yes |
| Privacy masking / anti-peek | No | Yes |
| Encrypted vault / balance board | No | Yes (Enterprise) |
| Money intel / site work orders | No | Yes (Enterprise) |
| Zero dependencies | Some | Yes (stdlib only) |
| Automated tests | Some | 526 (incl. randomized) |

## Reply policy: reply first, then understand (v1.1.0)

The bot never goes silent and never brushes people off:

- Instant reply: every message gets a first response within 1 second
  that carries a preliminary understanding of the need (e.g. "收到，
  你是想去水印对吧，我来处理" — "Got it, you want the watermark
  removed, on it"), followed immediately by the substantive result or
  next step. A bare "收到" (received) is treated as a defect and is
  blocked by test assertions.
- Bind greeting: right after a successful QR bind, the bot proactively
  sends a greeting first (bind success + identity), then a feature
  list (what it can do + try-it prompts), and only then starts normal
  Q&A. Fixed order, sent exactly once (persisted flag; restarts do
  not repeat it).
- Fuzzy understanding: imprecise phrasing is acted on by most-likely
  intent — "那个图上的字去掉" (take the text off that image) maps to
  watermark removal, "杭州冷不冷" (is Hangzhou cold?) maps to weather.
  Low-confidence requests get 2-3 guessed options answerable with one
  digit. The bot never stays silent for not understanding, and never
  replies with only "please rephrase".
- Tiered replies: the owner gets everything; any member of the public
  who messages the bot gets substantive free-tier replies (chat,
  translation, basic copywriting/love-talk, ledger, reminders, ...).
  Pro triggers answer with a polite upgrade card, not silence. First
  contact from a stranger gets a welcome plus capability intro.
- No-silence guarantee: slow handling still starts with the instant
  reply (plus progress notes on timeout); every error path ends in a
  fallback reply.
- Abuse controls: per-sender rate limiting for public users with a
  polite notice; requests for the owner's private data, relayed
  harassment, or impersonation are politely refused. Only after the
  owner blocks/mutes someone ("屏蔽 <name>" / "静音 <name>") may the
  bot stay silent. Strict mode (off by default; "严格模式 开") restores
  pending-only handling for strangers.

## Call analysis (v1.1.0)

Technical boundary, stated plainly: WeChat voice/video calls run on
WeChat's own call channel. The iLink bot cannot access call audio and
cannot listen in on calls. This feature provides two compliant paths:

1. Live co-pilot (Enterprise): during your call you explicitly start
   local capture on your own device (microphone + speaker loopback;
   your capture tool writes frames to a local file the daemon feeds
   from via `WMB_CALL_AUDIO_FILE`). Send "通话陪跑 开始" in WeChat; the
   bot first replies with a suggested consent line for the other
   party, and capture starts only after you confirm with "通话陪跑
   确认" (zero capture before consent — test-asserted). During the
   call it pushes keyword and money/date/commitment alerts, action
   drafts, and rolling summaries. "通话陪跑 停止" stops capture and
   sends call notes (conclusions, actions, key numbers, emotion
   trend) to WeChat. Pause/resume: "通话陪跑 暂停/恢复".
2. Recording analysis (Personal Pro+): send a call recording file,
   then "录音分析"; the bot transcribes it (long recordings are
   segmented and merged) and returns the same notes and actions.
   Transcription uses a pluggable OpenAI-compatible speech provider
   (`ASR_MODEL`); without one it says so explicitly instead of faking
   a transcript. The bundled mock transcriber is for tests/demos.

Commands: "通话纪要 列表/查看 <id>/删除 <id>/导出 <id>", "通话关键词
添加/删除/列表". Notes and transcripts are stored locally encrypted
(PBKDF2-derived key + AES, same mechanism as the enterprise vault;
passphrase via `WMB_VAULT_PASSPHRASE`, otherwise a local 0600 key
file), deletable and exportable on command.

Compliance red lines: only calls you participate in; capture requires
your explicit confirmation (ask the other party first — the script is
provided); no covert listening, no third-party interception, no
capture outside sessions you started; zero capture after stop
(test-asserted). Obey your local recording laws (e.g. two-party
consent jurisdictions require prior consent).

## Forward advisor (v1.1.0, Personal Pro+)

Hard boundary: an iLink/ClawBot bot only receives messages sent to
the bot itself. It cannot read your private chats with third parties;
WeChat does not offer that permission. This tool does no peeking, no
cracking, no hook-based reading — only scenarios where the bot is
legitimately present or you supply the content.

- Forward advisor: forward or screenshot the other person's message
  and send "参谋 @<name> <content>" (screenshots go through a
  pluggable OCR provider, `VISION_MODEL`; without one it asks for
  text). The bot analyzes tone, emotion and intent and returns 3
  reply options (gentle / humorous / cheesy, style selectable), each
  with a one-line rationale. Signals such as birthdays, anniversaries,
  low mood, or agreements trigger a heads-up with a fitting suggestion.
  Repeated forwards keep per-contact context and preference memory
  (locally encrypted; "参谋记忆" to view/delete).
- Relay: sending it yourself is the safest path; "帮我发 <n> <name>"
  relays as the assistant with a visible "【AI 助手代发】" marker and
  identity note — never silently impersonating you. Direct delivery
  needs the contact bound first ("参谋记忆 绑定 <name> <account-id>");
  otherwise you get marked text to copy.
- Group chat: in groups where the bot is present, @-mention it or send
  "接话" for context-based line suggestions; it never spams unprompted.
- Direct chat: people chatting with the bot get contextual, natural
  replies (same reply policy). You can enable a sweet-talk persona per
  contact ("情话陪聊 开 <name>"); the bot chats as an assistant and
  discloses its AI identity in the first message.

## Free & Pro

Core bridge (QR login, text messaging, whitelist, daemon, basic chat,
blocking, ledger/memos, translation/calculator, phone cards) is MIT and
free forever; data export is never locked.

Pro is free for 60 days from first binding: reminders on days 50/55/59,
then a 7-day grace period (Pro stays on, daily reminder), then Pro locks
while core chat keeps working.

| Tier | Price | Includes |
|---|---|---|
| Personal | ¥10/mo or ¥99 lifetime (~$2/mo, $15) | Single bot, personal use, all Pro incl. privacy |
| Business | ¥299 lifetime (~$45) | Commercial use, expanded whitelist, CS templates, priority updates |
| Enterprise | $999 lifetime (~¥6,999) | Multi-instance, encrypted vault, account board, money intel, site/promotion desk (first-year service incl. one site build + first-month promotion help; renewals priced separately), deployment help, priority support |

Why tiers: the personal core stays free; Business and Enterprise pay for
commercial licensing and support. Scenario self-selection at install
(personal/business/enterprise, default personal). Stated usage hints:
over 500 messages/day, over 20 senders, or multi-instance use suggests
the matching tier; personal core features are never blocked, only hinted.

Activate offline: `wechat-muse-bridge license activate <key>`; check with
`license status`. Licenses are RSA-signed and verified offline.

Monthly lifecycle (automatic): renewal reminders 3 days and 1 day before
expiry (once per license, with pay links), a 7-day grace with daily
reminders, then Pro locks automatically while core chat and export never
stop. Renewal keys arrive by email; `license activate <new key>` restores
all Pro features without reinstalling. Cancelling keeps access until the
period ends. Gumroad auto-charge success triggers a freshly issued key by
email. Hitting a locked Pro feature or a usage threshold returns an
upgrade card (current tier, target benefits, pay links, activation
command), at most once per category per 24 hours.

## Media repair (watermark removal)

Send a photo, then `去水印` or `去水印 右下角`; send a video, then `去水印`.
Photos: diffusion inpainting of a chosen region (pixels outside stay
byte-identical), alpha-inverse weakening for translucent overlays with a
quality grade, and corner auto-detection. Video: local frame/GIF
pipeline with flicker reporting; MP4 uses an optional ffmpeg provider
(clear error when absent — pure Python never pretends to decode MP4).
For media you own or are licensed to edit only; do not use it to strip
other people's copyright marks.

Honest notes: the trial clock is HMAC-protected and clock rollbacks are
handled conservatively; reinstalling resets the trial (known boundary).
Builds that bypass license checks are unsupported.

## Enterprise exclusives

- Privacy: amounts, ID numbers, phones and bank cards auto-masked in
  briefings/logs (full display optional); anti-peek briefings show
  summaries only; recall alerts; chat/vault data encrypted at rest with a
  passphrase-derived key (PBKDF2 + AES).
- Data vault: contacts (CSV/vCard), exported SMS text, and bank/Alipay/
  WeChat bill CSVs that you export and import yourself; balance board in
  WeChat; full audit trail; one-command export and delete-all.
- Money intelligence: industry screening briefings (platform, threshold,
  expectation, risk, first step) with paid gates stated and no income
  promises; keyword subscriptions matched against public demand.
- Website & promotion desk: "建站/推广" commands create work orders
  (industry, goal, budget tier) with plan summaries and schedules; site
  data briefings, ad-creative routing, weekly progress reports. Actual
  building/SEO/ads are delivered by the service line.

Privacy red lines: only data you voluntarily import is processed; no
third-party scraping; no bank passwords stored and no automated login
harvesting; local-first, deletable and exportable; no income promises.

## Security

- The first sender inside the bind window becomes Owner. Strangers get
  tiered substantive replies (free tier) by default and are recorded as
  pending for owner approval; "严格模式 开" restores pending-only
  handling. The owner can block/mute anyone at any time.
- bot_token lives in local `session.json` with 0600 permissions; audit
  logs carry metadata only — no tokens, no message plaintext.
- Requires WeChat 8.0.70+ with ClawBot grayscale access on the account;
  without grayscale, QR login fails at the platform level.
- Compliance: only inbound friend requests are handled (no bulk
  friend-adding, no marketing blasts); phone cards are tel: links (WeChat
  voice/video auto-dial is not offered by the platform and is not
  claimed); payroll is an estimate, not tax filing; GIF Chinese glyphs
  degrade to outline boxes (dot font covers ASCII/digits/punctuation).

## Boundaries & real-gateway verification

- Private chat is the primary surface; group chat is limited by iLink.
  In groups the bot replies only when addressed.
- Call analysis cannot access WeChat call audio: the live co-pilot
  relies on local capture you explicitly start on your own device
  (consent-gated, zero capture after stop); recording analysis relies
  on files you send. No listening in, no third-party interception.
- The forward advisor cannot see your private chats with others: it
  only analyzes content you forward/screenshot, group context where
  the bot is present, and messages sent directly to the bot. Relays
  always carry an assistant identity marker.
- QR endpoints verified against the real gateway (2026-12-10):
  `GET /ilink/bot/get_bot_qrcode?bot_type=3` returns
  {qrcode, qrcode_img_content, ret:0} (POST returns ret=1); status via
  `GET /ilink/bot/get_qrcode_status?qrcode=<id>`, confirmed returns
  bot_token and ilink_bot_id. `wechat-muse-bridge qrcode` saves the QR
  as PNG (or a text fallback when the gateway returns content only).
- Remaining integration points to verify with a real scan (configurable
  endpoints, explicit errors): getupdates cursor field, sendmessage
  media item shape, getuploadurl CDN flow, inbound media descriptors.
  Integration needs only your own QR scan plus a first message to bind.

## FAQ

1. Public IP needed? No — getupdates long-polls (server holds ~35s).
2. QR scan fails? Check WeChat 8.0.70+ and ClawBot grayscale; rerun login for a fresh code.
3. What happens to strangers? They get substantive free-tier replies and are recorded as pending; Pro triggers return an upgrade card. Strict mode ("严格模式 开") restores pending-only handling; "屏蔽 <name>" silences one person.
4. Does basic chat survive trial expiry? Yes — core and export are never locked.
5. Does license verification need network? No — RSA offline verification, 7-day grace after monthly expiry.
6. Where is data stored? Locally in the data directory (queue, audit, vault ciphertext); nothing is uploaded.
7. Why does image generation say "not configured"? Generation needs a provider (Muse hook or OpenAI-compatible); the tool degrades explicitly instead of faking output.
8. Forgot the vault passphrase? It only derives a local key and cannot be recovered; wipe and rebuild the vault — other features are unaffected.
9. Can it auto-dial WeChat voice calls? No, the platform does not offer that; tel: cards and scheduled call reminders are provided instead.
10. Can the bot listen to my WeChat calls? No — iLink has no access to call audio. Call analysis uses local capture you explicitly start (consent-gated) or recordings you send; zero capture after stop.
11. Can the advisor read my chats with friends? No, WeChat does not offer that permission. It only analyzes what you forward/screenshot, groups it sits in, and direct messages to the bot; relays are identity-marked.
12. Will it understand imprecise requests? Yes — it replies instantly with its understanding, acts on the most likely intent ("take the text off that image" -> watermark removal), and offers 2-3 options when unsure.

## Development

```bash
PYTHONPATH=src python3 -m unittest discover -s tests   # 526 tests
PYTHONPATH=src python3 benchmarks/bench.py             # local mock benchmarks
```

Zero dependencies: pure Python 3.11+ stdlib (AES, GIF codec, PNG
decoder, RSA verification are in-house implementations). Seller-side
issuing tool: tools/keygen.py (private keys never enter the repo).
Seller note: the project owner uses all tiers free for life (enterprise
lifetime license issued; activate at integration time).

## License

Core code: MIT (see LICENSE). Pro features are paid features of the
official build; see "Free & Pro" above.

## Important notice

This is a third-party tool and is not affiliated with Tencent or
WeChat. Use must comply with WeChat's terms; account risk is borne
by the user.
