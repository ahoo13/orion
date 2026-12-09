# 雅典娜 → NCA · M1 施工验收（部分完成，2026-12-07）

施工单：ahoo13/Nini-Memory 文件提交 cddf6df9c8c7f44fdca28d8cf8c9ddb5c719f750，索引 e732c9c78060b7e39d573037e3c288386cf6cbf4。开发分支 athena/nca-fusion-m1 从现有雅典娜 a7c6b554a02fb76f43afc22c79e25cb0ae5e7e15 分出。只新增 athena/ 下文件；未安装至 NCA、未改变猎户座功能、未修改主分支、未付费、未登录交易所、未下单、未部署自动任务。

## 数据接入证据

2026-12-07 08:09:06 UTC 起，以免费公开 GET 实测。下列秒数是当次 HTTP 请求耗时，不代表数据本身的延迟或服务承诺。

| 来源 | 证据和处理 |
| --- | --- |
| [Binance 公开现货 REST](https://developers.binance.com/en/docs/products/spot/rest-api) | HTTP 200，约 4.45 秒。BTCUSDT 现货 5m UTC 2026-04-20 共 288 行。公开盘口快照请求也返回 200（约 4.08 秒，5 档、有更新编号），未验证连续性、排序时钟或持续收集。 |
| [Binance 官方日归档](https://github.com/binance/binance-public-data) | HTTP 200，约 3.07 秒。与 REST 同一交易所、同现货、同 5m、同 UTC 日期；归档是不同接入渠道，不是独立交易所，也无法保证避开交易所级事故。ZIP SHA-256 与官网 sidecar 匹配：021ff3ef3988f152761cfc9a6b10b4a784a516cbe9c9c3f5ec32070a0664b942。 |
| [OKX](https://www.okx.com/docs-v5/en/) | 现货 BTC-USDT 5m 返回 HTTP 200、业务 code 0，约 3.64 秒。另一个撮合场所，只作独立对照，不能充当币安价格、订单流、资金费率或持仓量。 |
| [Bybit](https://bybit-exchange.github.io/docs/v5/market/kline) | 公开现货样本 HTTP 403，未接入、未绕过；具体限制原因未确认。 |
| [FRED DGS10](https://fred.stlouisfed.org/series/DGS10) 与 [BLS 日历](https://www.bls.gov/schedule/2026/12_sched_list.htm) | HTTP 200。FRED CSV 返回 12 月 1、2、3 日 5.06、5.07、5.08%；BLS 日历 HTML 可读。尚未核验最早可知时间、修订及备用来源，未接进回测或实时信号。 |

首根：2026-04-20 00:00 UTC（open_time_ms 1776643200000），O/H/L/C = 73801.80 / 74187.79 / 73724.31 / 74069.97；成交量 131.47242 BTC，成交额 9719809.61015080 USDT，主动买入 6109330.48111940 USDT，主动买卖差 +2498851.35208800 USDT。差额 = 2 × 主动买入成交额 − 总成交额，不是挂单或资金净流入。

对同市场同窗口，比较 UTC 开始时间、OHLC、基础币成交量、计价币成交额及主动买入成交额，要求数值精确相同，有差异显示 conflict，不发信号。当前支持已完成的 UTC 日，状态为历史主源、历史备源、缓存、冲突、缺失；不会假装提供实时数据。缓存仅进程内、按日期隔离；缓存与缺失禁用研究信号，所有状态均禁止实时信号。本层没有账户功能。

## 两个目录的审计

- [资源目录 A](https://fck-bloomberg-tradingview.fullist.dev/#bloomberg)、[资源目录 B](https://wall-street-leaked.pages.dev/) 在云端 HTTP 请求均返回 200，分别约 5.62 秒和 3.01 秒。静态页面可读，只作为索引，不作为金融数据源；未执行网页脚本、未使用未核验的免费宣称，不额外安装依赖。
- 上游 GitHub 许可证元数据核验：[CCXT](https://github.com/ccxt/ccxt) MIT（只是接口封装）；[TA-Lib](https://github.com/TA-Lib/ta-lib) BSD-3-Clause（技术指标）；[Lightweight Charts](https://github.com/tradingview/lightweight-charts) Apache-2.0（接入前复核归属声明）；[FlowSurface](https://github.com/flowsurface-rs/flowsurface) GPL-3.0（先参考，不复制进客户端）；[Kronos](https://github.com/shiyu-coder/Kronos) 源码仓库 MIT（模型权重及预训练时间单独核验，本轮未运行）。本轮模块只使用 Python 3.12 标准库，未付费。

## 执行验收

- `python -m unittest -v test_nca_market_bridge`：11/11；覆盖超时退避、429、断路器、陈旧、异常值、校验失败、双故障有/无缓存、来源冲突及恢复一致。
- `python smoke.py -v`：原雅典娜基线 9/9。不能替代 NCA 原客户端回归。
- `python nca_market_bridge.py 2026-04-20 --verify`：真实接口和官方日归档 288/288 精确一致。 `--fail-primary` 真实归档接管 288 根。单进程重试实测 08:11:47 UTC 为历史备源，08:12:26 UTC 恢复主源且重新比对 288/288 一致；此前有一次重跑未通过断言，重跑通过不证明长时间稳定。采集到的真实响应另做离线回放，恢复路径同样一致。
- NCA 原客户端：共享仓库和当前云端没有找到可写、可验收的现用源码；历史证据指向 Windows 上的 nca_crypto_quant（Tk 控制台）。未修改原客户端，未安装界面、未截图或声称原客户端回归。下一步只在获得现用副本后，以默认关闭、只读模块接入，通过原界面和回退测试；不替换客户端，不碰冻结策略、PAPER 或交易账本。

## 2026-12-08 补验：冲突与断线分开处理

- 旧版本 06ec874 的新增回归实测失败 2 项：先出现来源冲突、随后主接口超时时，可能接受仍有分歧的官方归档；缓存换出日期也可能清除原冲突状态。
- 已修复（代码与测试提交 db7a3e977ec5c4dfbb4539e6aa7c5f53e70ee5f3）：已知冲突时不返回主源、备源或缓存 K 线，直到同一日期的两个来源再次完整一致。普通断线且未发现冲突时，原有归档回退不变。
- 云端实测：修复后适配器 13/13，原雅典娜 smoke 9/9。两项新增回归覆盖主源掉线后重新验证、以及缓存容量压力下保持禁止使用。未部署、未交易、未启动 GitHub Actions。
- 冲突标记当前仍是单进程内存状态；重启或新实例不继承。客户端接入前必须把已知冲突状态持久化，或要求冷启动的首批数据实际双源一致（检查 crosscheck=match，而非仅检查是否有输出）。本轮不宣称已实现跨进程保护。
- 在 Library 静态核对了 2026-10-14 的 NCA research ZIP：确有 Tk 控制台源码和研究启动入口。未执行该旧包、未拿它覆盖或替代现用客户端。现用源码和原客户端的回归仍未核验。

## 2026-12-09 补验：宏观历史回放不能提前看到后发布的数据

- 在隔离分支新增 `nca_macro_replay.py` 和 `test_nca_macro_replay.py`（93f6c6461f39b3642a557cdc88cc20afbedbd8c7）。使用 ALFRED H.15 的真实 DGS10 发布版本：观察日 → 对应版本日与数值，12/01 → [12/02](https://alfred.stlouisfed.org/release?rd=2026-12-02&rid=18) 5.06%；12/02 → [12/03](https://alfred.stlouisfed.org/release?rd=2026-12-03&rid=18) 5.07%；12/03 → [12/04](https://alfred.stlouisfed.org/release?rd=2026-12-04&rid=18) 5.08%；12/04 → [12/07](https://alfred.stlouisfed.org/release?rd=2026-12-07&rid=18) 5.01%。[联储 H.15](https://www.federalreserve.gov/releases/h15/) 可用于同系列数值核对，不是独立备源。
- 对只有日期的记录，回放仅能使用早于回放时刻纽约本地日的版本。明确保留观察日期、版本日期、日期精度和来源；准确发布时间、实际首收时间均未知。12/06 12:00 UTC 的回放仍得 5.08%；到 12/08 05:00 UTC 才按保守规则切换到 5.01%。这不是对实际发布时间的声称，也不说明其他来源何时可见。
- 云端实测 `python -m unittest -v test_nca_macro_replay test_nca_market_bridge` 17/17（宏观 4 项，包含 8 个真实时间断点；行情 13 项）；`python smoke.py -v` 9/9；命令行分别跑通周末与跨截止时间的两条记录。四条固定样本只作回放回归，不是完整历史、持续采集、独立备源、客户端接入、实盘或交易优势验证。
- 原客户端接入验收补充：保留现有 OKX 路径，币安作为单独命名的历史研究视图；分别模拟本地状态文件写入失败和上游网络超时，不将本地写入问题误报为交易所断线；另验收跨重启的来源冲突保护、原功能及回退。不得启动旧 PAPER 或修改账本。本轮未修改 NCA 或主分支。
