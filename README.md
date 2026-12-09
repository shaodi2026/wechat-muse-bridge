# wechat-muse-bridge

把你的 Muse 个人助理接入微信：走腾讯官方 ClawBot / iLink Bot 协议，扫码授权后在微信里直接指挥助理干活——收发消息、主动推送、办公自动化、创作生成、日常助手，一个零依赖 Python 工具搞定。

核心桥接 MIT 免费永久可用；Pro 功能免费试用 60 天。413 个测试全过（含随机对照测试），全部功能对本地 mock 服务器验证，真实网关联调点在文末标明。

## 3 步快速开始

1. 扫码登录：`wechat-muse-bridge login`（终端显示二维码，用微信扫码确认）
2. 绑定 Owner：`wechat-muse-bridge bind`，然后在微信里给机器人发第一条消息即完成绑定
3. 启动守护：`wechat-muse-bridge poll`（默认启用全部命令路由；`--echo` 为演示模式，`--llm` 走 OpenAI 兼容接口）

先看效果（本地 mock 演示，输出逐字来自真实运行）：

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

## 功能总览（五大类）

| 类别 | 功能 | 档位 |
|---|---|---|
| 核心桥接 | 二维码登录、长轮询收消息、文本收发、媒体上传（AES-128-ECB）、主动推送、落盘队列、连发合并、健康检查 | 免费 |
| 社交管理 | 好友请求自动通过+欢迎语、机器人二维码名片、待批名单、按人屏蔽/静音、关键词过滤、免打扰时段 | 免费（基础屏蔽）/ Pro（多好友管理） |
| 办公自动化 | CSV/Excel 清洗去重、发票对账（中英混排、重复票标记）、会议纪要转行动项、薪资估算、数据整理透视、PDF 文本摘要 | Pro |
| 创作生成 | 画图/修图路由、动图制作（纯 Python GIF 编码、动画文字、倒计时、Ken Burns）、四类文案、三档情话、多轮聊天记忆 | Pro |
| 媒体修复 | 照片去水印（区域修复/半透明减弱/四角自动检测）、视频去水印（帧序列与 GIF 本地管线、MP4 走可选 ffmpeg）、帧间闪烁检测 | Pro |
| 日常助手 | 记账月度汇总、备忘提醒、翻译、计算器、汇率、天气、生日提醒、每日简报、电话拨打卡片、语音接口 | 免费（记账备忘翻译计算电话卡）/ Pro（简报主动推送） |
| 私密防护 | 敏感信息自动脱敏（金额/证件号/手机号/银行卡）、防窥屏简报、消息撤回提醒 | Pro（个人版起） |
| 企业专属 | 加密数据保险箱、账户余额看板、赚钱情报简报、商机订阅提醒、建站/推广工单、站点数据简报、周报 | 企业版 |

生成类功能（画图、修图、AI 摘要、语音）经可插拔 provider 完成：Muse hook 驱动（见 examples/muse-hook/）或 OpenAI 兼容接口；无 provider 时明确提示降级，绝不假装生成。

## 基准（本地 mock 实测）

以下数字在本机对仓库自带 mock iLink 服务器实测，不代表真实微信网关延迟。复跑：`PYTHONPATH=src python3 benchmarks/bench.py`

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

## 与同类工具对照

对照口径：公开仓库功能清单核对（2026-12-10），只写可核实的功能有无，不评价优劣。来源：GitHub topic:wechat-bot（413 个仓库）、topic:ilink（121 个）及 muse+wechat 检索（73 个）的公开 README 功能声明。

| 功能 | 常见 iLink 桥接工具 | wechat-muse-bridge |
|---|---|---|
| 扫码登录、文本收发 | 有 | 有 |
| 媒体收发（图片/文件） | 部分 | 有（AES-128-ECB 全链路） |
| 主动推送 | 部分 | 有（context_token 缓存） |
| 白名单/待批 | 部分 | 有（默认拒绝） |
| 落盘队列与崩溃恢复 | 少见 | 有（至少一次投递+去重） |
| 连发合并 | 少见 | 有 |
| 办公自动化（清洗/对账/纪要） | 无 | 有 |
| 纯本地 GIF 制作 | 无 | 有 |
| 照片/视频去水印（本地修复） | 无 | 有 |
| 私密防护（脱敏/防窥屏） | 无 | 有 |
| 加密数据保险箱/余额看板 | 无 | 有（企业版） |
| 赚钱情报/建站工单 | 无 | 有（企业版） |
| 零依赖 | 部分 | 是（纯标准库） |
| 自动化测试 | 部分 | 413 个（含随机对照） |

## 免费与 Pro

核心桥接（扫码登录、文本收发、白名单、基础守护、基础聊天、屏蔽、记账备忘、翻译计算、电话卡片）MIT 免费永久可用，永不锁定；数据导出永不锁。

Pro 功能自首次绑定起免费试用 60 天：第 50、55、59 天各推送一次提醒，到期后 7 天宽限（Pro 仍可用、每日提醒），宽限后锁定 Pro，核心聊天不受影响。

| 档位 | 价格 | 包含 |
|---|---|---|
| 个人版 | ¥10/月 或 ¥99 买断（约 $2/mo、$15） | 单机器人、个人使用、Pro 全功能（含私密防护） |
| 商家版 | ¥299 买断（约 $45） | 商用授权、多发信人白名单扩容、客服话术模板、优先更新 |
| 企业版 | $999 买断（约 ¥6,999） | 多机器人实例、加密保险箱、账户管家、赚钱情报、建站推广工单（含首年服务权益：一次建站+首月推广协助；次年服务续费另行定价）、部署协助、优先响应 |

为什么分档：个人免费核心不变，商家与企业档为商用授权与支持付费。安装时自选场景（个人/商家/企业，默认个人，不强制）。用量提示阈值（明示）：单日处理消息超 500 条、发信人超 20 个、或启用多机器人时提示升级对应档位；个人档内不拦截基础功能，只提示。

激活：购买后凭许可证密钥离线激活——`wechat-muse-bridge license activate <key>`；`license status` 查看试用剩余与订阅状态。许可证为 RSA 签名离线验签，无需联网。

月付全周期（后台自动执行）：到期前 3 天与 1 天各在微信里推送一次续费提醒（含续费链接与激活说明，每枚许可证各提醒一次）；到期后 7 天宽限（Pro 仍可用、每日提醒一次）；宽限后 Pro 自动锁定，核心桥接、基础聊天与数据导出永不停。续费后新密钥邮件送达，运行 `license activate <新密钥>` 即恢复全部 Pro 功能，无需重装。取消月付后可用到当期结束，再进入宽限与锁定流程。Gumroad 订阅自动扣费成功后，卖家按订单签发新密钥并邮件送达，换新激活即可（旧密钥到期自动失效）。触发被锁定的 Pro 功能或命中用量阈值时，机器人回复升级提示卡片（当前档位、目标档位权益、支付链接、激活命令），同类提示 24 小时内最多一次。

诚实说明：试用时钟带 HMAC 完整性校验，系统时间回退时保守处理并提示；重装会重置试用（已知边界）。绕过校验的版本不在支持范围。

## 媒体修复（去水印）

微信里发图后发「去水印」或「去水印 右下角」，发视频后发「去水印」即可。照片：指定区域（位置词或 x,y,w,h 坐标）用周围像素扩散修复，区域外像素逐字节不变；半透明叠加水印可用「去水印 减弱」做 alpha 反解，并给出效果分级（完全去除/明显减弱/建议裁剪）；不指定区域时自动检测四角并给出建议区域。视频：帧序列与 GIF 本地逐帧修复并回传，附帧间闪烁检测；MP4 走可选 ffmpeg provider（系统装有 ffmpeg 时自动使用，未装会明确提示安装或改发帧序列，不假装纯 Python 能编解码 MP4）。

合规口径：本功能用于处理你自有或已获授权的媒体（去除自有水印、日期戳、恢复素材），请勿用于去除他人版权标识。

## 企业版专属

- 私密防护：金额、证件号、手机号、银行卡在简报与日志中自动脱敏（可开全显）；防窥屏模式简报只显示摘要不显示原文；消息撤回提醒；聊天记录与保险箱数据以用户口令派生密钥（PBKDF2）+ AES 加密落盘。
- 个人数据管家：通讯录（CSV/vCard）、短信导出文本、银行/支付宝/微信账单 CSV 由你本人导出后导入本地保险箱；余额看板汇总收入支出与最新余额，微信内查看；访问全程审计日志，可一键导出与删除全部。
- 赚钱情报：按行业生成渠道筛选简报（平台、门槛、预期、风险、第一步），付费门槛明示、不承诺收益；订阅关键词后匹配公开需求推送商机提醒。
- 建站推广：微信命令「建站/推广」生成服务工单（行业、目标、预算档位），回传方案摘要与排期；站点数据简报（收录/流量/询盘）、广告素材路由、推广周报推送。实际建站、SEO 与广告投放由服务线交付。

隐私红线：只处理你本人自愿导入的数据；不抓取他人数据；不保存任何银行密码、不做自动登录抓取；数据本地优先、可删可导出；赚钱情报不承诺收益。

## 安全

- 白名单默认拒绝：allow_from 为空时，只有绑定窗口内的首个发信人成为 Owner；未知发信人只进待批名单、不回复，批准只能从主聊天侧发起（`approve <user>`）。
- bot_token 存于本地 `session.json`，权限 0600；审计日志记录收发元数据，令牌与消息明文不入日志。
- 前提：微信 8.0.70+ 且账号已获得 ClawBot 灰度开通；未灰度的账号扫码会失败，属平台侧限制。
- 合规边界：只处理对方主动发起的好友添加，不批量主动加好友、不群发营销；电话卡片是 tel: 链接点按拨打，微信语音/视频平台不开放自动拨打，工具不宣称能自动拨打；薪资为估算非报税；GIF 中文以描边方块降级（点阵字体支持 ASCII/数字/标点与爱心）。

## 边界与真实联调点

- 私聊为主，群聊能力受 iLink 平台限制。
- 二维码接口已实测官方端点（2026-12-10）：`GET /ilink/bot/get_bot_qrcode?bot_type=3` 返回 {qrcode, qrcode_img_content, ret:0}（POST 返回 ret=1）；状态轮询 `GET /ilink/bot/get_qrcode_status?qrcode=<id>`，confirmed 时返回 bot_token 与 ilink_bot_id。`wechat-muse-bridge qrcode` 会把二维码保存为 PNG（网关返回图片内容时直接落盘；只返回内容时写入文本文件供任意二维码工具渲染）。
- 其余测试跑本地 mock 服务器。真实扫码联调仍需验证的点（已做成可配置端点与明确报错）：getupdates 游标字段、sendmessage 媒体 item 结构、getuploadurl 返回的 CDN 上传方式、入站媒体描述字段。联调只需你本人扫码并发送第一条消息完成绑定，其余由工具自动完成。

## FAQ

1. 需要公网 IP 吗？不需要。getupdates 是长轮询（服务端 hold 最长约 35 秒），本地运行即可。
2. 扫码失败怎么办？先确认微信版本 8.0.70+ 且账号已灰度开通 ClawBot；二维码过期后重新运行 login 即可。
3. 陌生人给机器人发消息会怎样？只记录进待批名单，不回复；你在主聊天侧 `approve` 后才放行。
4. 试用结束后基础聊天还能用吗？能。核心桥接与数据导出永不锁，只锁 Pro 功能。
5. 许可证需要联网验证吗？不需要，RSA 离线验签；月付到期后有 7 天宽限。
6. 数据存在哪里？全部在本地 data 目录（队列、审计、保险箱密文），不上传第三方。
7. 画图功能为什么提示未配置？生成类功能需要 provider（Muse hook 或 OpenAI 兼容接口），未配置时明确降级提示，不假装生成。
8. 保险箱口令忘了怎么办？口令只用于本地派生密钥，无法找回；保险箱数据可一键删除重建，其余功能不受影响。
9. 能自动打微信语音电话吗？不能，平台不开放；工具提供 tel: 拨打卡片与定时呼叫提醒。
10. 月付到期后会怎样？到期前 3 天与 1 天各提醒一次，到期后 7 天宽限（Pro 可用），宽限后 Pro 自动锁定但核心聊天永不停；续费后用新密钥 `license activate` 即恢复，无需重装。取消订阅可用到当期结束。
11. 去水印能处理什么？PNG 照片、GIF 与帧序列本地修复；MP4 需系统装有 ffmpeg。仅用于自有或已获授权媒体。

## 开发

```bash
PYTHONPATH=src python3 -m unittest discover -s tests   # 413 tests
PYTHONPATH=src python3 benchmarks/bench.py             # 本地 mock 基准
```

零依赖：纯 Python 3.11+ 标准库（AES、GIF 编解码、PNG 解码、RSA 验签均为自研实现）。卖家侧签发工具见 tools/keygen.py（私钥永不进仓库）。卖家说明：项目 Owner 本人自用永久免费全档（已签发企业终身许可证，扫码联调时 activate 即可全功能）。

## License

核心代码 MIT（见 LICENSE）。Pro 功能为官方构建的付费功能，条款见上文「免费与 Pro」。
