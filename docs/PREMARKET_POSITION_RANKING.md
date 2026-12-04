> 2026-12-03最新：[盘前与开盘区间自动切换、五分钟榜单](SESSION_RANGE_5M_RANKING.md)。生产使用v8，09:45前盘前区间代替、09:45整批切入开盘小区间；所有排序五分钟收盘更新，原一分钟底稿及独立确认保持。下文一分钟发布和小区间首批09:45等待为历史口径。

# 盘前高低点排序

2026-12-03：候选与订单页面暂时隐藏“一分钟ST同向”按钮，新增“盘前高低点”。其后另增[小区间边界](OPENING_BOUNDARY_RANKING.md)，当前四个入口为**小区间位置、盘前高低点、DC持续突破、小区间边界**。ST计算、历史和兼容读取保留，方便恢复。

## 坐标与排序

参考股票当天美东时间04:00（含）至09:30（不含）的真实一分钟K线：最高H、最低L，中点M=(H+L)/2，半宽W=(H−L)/2。09:30锁定参考区间，盘中不再扩大；新交易日重建。使用America/New_York时区，不硬编码UTC开盘时刻。

`X = (已确认一分钟close − M) / W`

中点0、上沿+1、下沿−1。例：H=110、L=90，close为100、110、90、120、80时，X为0、+1、−1、+2、−2。这与开盘15分钟小区间的坐标相同，仅替换参考区间。

- 混合：abs(X)降序前十。
- 多头：X>0，X降序前十。
- 空头：X<0，abs(X)降序前十。
- 同值按完整股票代码排序；X=0不进入方向候选。保存全池真实名次供持仓查看。

多空仅为选股分类。普通手动卡片仍允许用户选择方向，不新增榜单成员、TD、ST、EMA或区间方向的开仓门槛。自动／信号继续原准入、策略止损和混合小区间榜。

## 数据与缺数

只使用现有extended一分钟K线，未增加TV订阅或云端指标注册，不消费Quote。参考区间和位置由本地PineTS观察指标计算，Python校验原始输出和快照证据。

稀疏盘前使用实际K线，不补虚假分钟。输入保留04:00之前一个真实K线作为覆盖锚点，或从04:00及之前开始；若历史从04:00之后才开始且无前置锚点，不宣称取得完整参考。

| Pine状态 | 原因码 | 界面说明 |
|---|---|---|
| −1 | `premarket_no_bars` | 无盘前成交K线 |
| −2 | `premarket_zero_width` | 盘前区间无宽度 |
| −3 | `premarket_history_truncated` | 盘前历史不完整 |

上述情况明确标记，**仅从盘前榜排除**，不影响原三个算法的有效股票池。常规盘历史缺口仍遵守[缺数排除契约](RANKING_DATA_GAPS.md)。当前分钟未到达、Pine未计算完成属于等待，不能伪装成已确认缺数。

## 发布、接口和兼容

四套后台算法各含三个方向视图，使用同一份服务端接纳快照。未齐时继续保留上一整批；排除清单和原始证据一起校验、归档。UI隐藏ST入口不删除ST输出。

**本次沿用当前整批发布时机，不提前开盘小区间榜09:45首批边界。**04:00–09:30是参考数据窗口，不代表本次新增盘前交易。交易时段、风控和保护规则保持独立。

TV沿用持仓优先、分钟局部替换、十分钟整体重排，以及QQQ／指数固定席位。普通手动请求中的`candidate_sort=premarket_position`只追溯选股来源。

- 算法键：`sortings.premarket_position`；模型`premarket_midpoint_position_1m_v1`、版本1、来源`pinets:premarket_position`。
- 结果含`scoring`、`ranks`、`rankings.mixed/long/short`、`rank_positions`。
- `scoring.excluded`是本榜参考不可用清单；`eligible`扣除该清单，`ready/pending`区分计算完成和等待。
- 行字段为`premarket_position/high/low/midpoint/width/bars/start/end`，以及`bar_time/confirmed_at/source`。
- `series[symbol].premarket_position`保存同根Pine输出，Python验证时间、坐标、方向与排除证据。
- 历史回放通过`service/replay_ranking.js`只用目标时刻已收盘输入，新增盘前排序和`premarket_indicator_source_sha256`；原数据和算法不删除、不重标。

主要实现：`indicators/premarket-range-position.pine`、`service/premarket_position.js`、`service/ranking_observer.js`、`service/market_rhythm.js`、`console/services/premarket_ranking.py`及`console/static/market-rhythm.js`。

该Pine仅作观察，标准执行信号和执行方向始终为0，不登记为可发单的策略模型。已验证本地PineTS运行，不声称通过TradingView编辑器编译。

## 隔离验证

新增测试覆盖坐标对称性、09:30锁定、稀疏／截断／无盘前／零宽度历史、跨日和夏令时、未来数据隔离、真实Pine到Python接纳、缓存恢复、同分钟升级、待齐整批保留、UI隐藏ST及三视图／TV席位选择。测试不连接TV或TWS，不读取生产账本。
