> 2026-12-01更新：普通实盘切换为一分钟确认K线、本地五分钟与日参考聚合、按需Quote执行。指标不消费Quote；原始审计保留。当前边界见[一分钟基础行情与报价](MINUTE_SOURCE_AND_QUOTES.md)，下文冲突描述作为历史。

# 指标计算统一为本地 PineTS（2026-11-22）

2026-11-28更新：股票两个周期恢复extended盘前盘后指标预热，当前以[盘前预热最新口径](PREMARKET_WARMUP_2026-11-28.md)为准；下文regular默认或旧评分版本为历史记录。

2026-11-25：EMA9回踩使用`pine_price_events.js`逐个TV价格更新排队，复用同一本地Pine源码和PineTS worker，直接通知执行模型；只解除该模型新入场对显示节流与一秒轮询的依赖，不新增TV指标订阅或交易所逐笔行情。触线原始证据进入既有审计，详见[事件边界与验证](EMA9_PULLBACK_2ATR.md)。

2026-11-24输入更新：[常规时段与VWAP归一化排序](REGULAR_VWAP_Z_RANKING.md)。股票一分钟和五分钟默认regular；指数default。本地PineTS与TV仅订阅K线的架构不变，旧extended数据保留。

股票一分钟与五分钟统一使用extended真实盘前盘后预热，具体会话、VWAP累计和交易时间边界见[统一预热说明](EXTENDED_INDICATOR_WARMUP.md)。

当前唯一指标计算链路为：**TradingView K线 → 本地 PineTS → 实时／收盘确认快照 → 现有执行模型**。项目不再向 TV 注册指标，不再下载私有指标元数据／加密正文，也不提供云指标失败后的自动回退。

## 各入口现状

| 入口 | 当前行为 |
|---|---|
| 正式控制台 | `tv_cloud_daemon.js` 只订阅五分钟、一分钟和日线；PineTS worker 计算指标，TV指标订阅数固定为0 |
| 历史回测 | 原 K线／本地计算缓存继续使用，不删除已有研究数据；人工启动时间只影响执行回放 |
| 历史导出／`cache_day.py` | `dump_trend_state.js` 改为拉K线和日线，再调用共享 PineTS 计算模块，保留逐根导出字段 |
| 夜盘模拟 | 独立一标的K线会话与独立本地worker，只计算所选五分钟模型；仍使用SimBroker，不接实盘订单管理 |
| 收益对比 | QQQ日线只经K线请求获取，不再创建空指标配置文件或调用云指标加载器 |
| 一次性CLI／`npm --prefix service run collect` | `tv_cloud.js` 仅导出K线，旧`--indicators`参数明确拒绝 |
| 本地诊断 | `python3 service/tv_diag.py` 检查凭据文件、PineTS依赖及本地源码可加载性，不请求TV指标接口 |

正式五分钟worker目前计算原有七个基础指标、黄金信号及[EMA9回踩 · 2ATR](EMA9_PULLBACK_2ATR.md)；一分钟VWAP回踩与只观察的opening_position在同一个一分钟worker池计算，后者供[小区间排名](OPENING_POSITION_RANKING.md)，不改变VWAP原输出。启动进度统计本地实际模型数，不再等待云端脚本正文。

## 已移除的旧实现

- 主采集器中的TV Study创建、元数据下载、独立注册重试、250毫秒Study轮询，以及七合一／EMA7云端对照分支。
- 旧`pine_text.js`、`refresh_pine_texts.py`、云指标注册表`indicators.json`、v4备用采集器、旧云端探测及抓帧脚本。
- 旧EMA7云端影子对照模块与只验证旧正文协议的测试。交易研究中的“影子交易”功能保留，它是执行模拟，与云指标订阅不同。
- 加载页的云正文版本不匹配、修复正文缓存按钮、相关后台方法与接口；旧修复URL返回404，不再执行脚本。
- `config.py`中的旧私有WS端点、游客令牌和`PINE_INDICATORS`云指标注册配置。

`--benchmark-study`、`--ema7-shadow-*`旧启动参数在读取凭据或连接网络前即拒绝。遗留影子对照环境变量不再启用任何订阅。

旧`CloudDataCollector`和`TradingViewDataCollector`名称只保留立即报错的兼容壳，没有网络或注册代码。历史`main.py`默认在连接券商前拒绝运行并指向`run_console.sh`；仅显式选择mock时可作旧流程演示，不把生产数据故障静默降级为模拟行情。`auto_runner.py`沿用当前本地采集器。

## 保留的契约与数据

- `service/pine_strategies.json`仍是本地模型声明，`indicator_id`、`local_only`及`e9/e9_c`等既有字段保留兼容；这些字段不再决定任何TV注册行为。
- 原始Pine源码、参数、plot映射、策略信号和执行配置保留；没有在Python复制指标判断或改变订单入场、保护和退出规则。
- 原有K线、指标结果、审计与回测缓存保留。被移除的是云端加密正文缓存流程，不是本地回测缓存。
- TV账户仍用于访问K线及其行情权限；[首次登录引导](TRADINGVIEW_LOGIN.md)保留。用户自己在TV图表中显示的指标不由本次清理删除。
- `study_health`及其部分返回字段仅作为现有调用方的兼容名称，监测对象已明确为本地计算错误与确认快照完整性，不再监测云Study协议。

## 共享计算与隔离

`local_snapshot.js`统一将本地PineTS结果转换为原快照字段；`local_history.js`复用`pinets_runtime.js`做逐根批量计算。夜盘复用`createLocalIndicators`的相同时间对齐和陈旧保护，独立选择模型及历史输出长度，不复制策略公式。

夜盘先预载足够K线（请求601根，至少401根预热），页面仍只展示最近200根。只有所选模型的实时值与当前K线、确认值与前根K线匹配时才发布对应值；计算落后时不拿旧指标配新价格。`24h`依旧必须由服务端明确确认，未确认不能启动模拟交易。报告明确记录`source=pinets`、本地版本与输入来源。

服务端模块修改需要重启控制台及其行情子进程加载；仅刷新页面不能替换旧Node进程。调整指标时更新本地源码并验证，TV图表保存新版不会通过旧注册链路自动替换本地代码。

## 验证范围

隔离验证覆盖：主采集器在禁止Study／指标元数据API的桩中启动；旧参数拒绝；K线完整性、时段校验与会话清理；夜盘仅计算所选模型，实时／确认值与直接PineTS逐根一致；历史导出时间与模型字段一致；已退役Python入口不能连接网络或静默使用mock。

源码检查同时确认第一方运行代码不再调用`new chart.Study`、`getIndicator`或私有`create_study`。TradingView第三方客户端仍用于K线协议，未修改或复制其依赖源码。验证不连接真实TV／TWS，不下单；历史OHLC仍不能还原逐tick路径。

早期云端对照过程和旧协议修复记录保留在Git历史与标明“历史”的文档中，不能作为当前运行指南。

2026-11-22验收：完整Python隔离回归952项通过、13项条件跳过、4项live排除；Node／前端202项通过。已更新并检查SVG／PNG架构图、本地文档链接与空白检查。只读进程检查未发现正在运行的正式控制台、旧采集器或夜盘进程；未为了验证启动交易服务或连接券商。

历史缓存与研究入口显式传递默认交易时段标的名单：NAS100、SPX500、WTI等按既有配置请求default，股票继续沿原时段；标的类型一并传入PineTS，长历史按实际K线日期跨度补齐日线输入。
