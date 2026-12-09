# wechat-muse-bridge

Connect your Muse personal assistant to WeChat via Tencent's official
ClawBot / iLink bot protocol: scan a QR code, then command your assistant
from WeChat — messaging, proactive push, office automation, creative
generation, and daily assistance in one zero-dependency Python tool.

The core bridge is MIT-licensed and free forever; Pro features come with a
60-day free trial. 413 tests pass (including randomized reference tests),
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
[demo] 机器人回复 -> owner-wx: 绑定成功！我是你的 Muse 助理，在微信里直接发消息就能指挥我干活。
[demo] 机器人回复 -> owner-wx: 收到：你好
帮我记一下
明天下午三点开会
[demo] owner=owner-wx pending=['stranger-wx']
[demo] stats={'received': 4, 'replied': 2, 'denied': 1, 'errors': 0}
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
- mock long-poll throughput: 169,543 msg/s
- burst merge 1000 msgs: 1.5 ms
- queue crash recovery (5000 msgs): 40.0 ms
- AES-128-ECB encrypt throughput: 162 KiB/s
- text GIF encode: 12.4 ms (2669 bytes)
- CSV clean throughput: 507,440 rows/s (dupes removed: 5000)
- router dispatch latency: 0.02 ms/msg
- watermark inpaint 320x240 (70x32 region): 83.7 ms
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
| Automated tests | Some | 413 (incl. randomized) |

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

- Default-deny whitelist: with an empty allow_from, only the first sender
  inside the bind window becomes Owner; strangers are recorded as pending
  and never answered until approved from the main chat side.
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
3. What happens to strangers? Recorded as pending, never answered until you approve.
4. Does basic chat survive trial expiry? Yes — core and export are never locked.
5. Does license verification need network? No — RSA offline verification, 7-day grace after monthly expiry.
6. Where is data stored? Locally in the data directory (queue, audit, vault ciphertext); nothing is uploaded.
7. Why does image generation say "not configured"? Generation needs a provider (Muse hook or OpenAI-compatible); the tool degrades explicitly instead of faking output.
8. Forgot the vault passphrase? It only derives a local key and cannot be recovered; wipe and rebuild the vault — other features are unaffected.
9. Can it auto-dial WeChat voice calls? No, the platform does not offer that; tel: cards and scheduled call reminders are provided instead.

## Development

```bash
PYTHONPATH=src python3 -m unittest discover -s tests   # 413 tests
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
