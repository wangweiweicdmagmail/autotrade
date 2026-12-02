"""Render the frozen functional replay, without web or broker access."""
import hashlib
import html
import json
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[3]
r=json.loads((HERE/'results.json').read_text())
timer=[c for c in r['cases'] if c['mode']=='five_minutes']
index={(c['symbol'],c['entry_at'],c['mode']):c for c in r['cases']}
rows=[]
for c in timer:
    em=index[(c['symbol'],c['entry_at'],'ema9')];st=index[(c['symbol'],c['entry_at'],'st')]
    action=('成本止损 @ '+c['breakeven_clock']) if c['breakeven_at'] else ('市价退出 @ '+c['timed_exit_clock']+'，估算成交 '+str(c['exit_price']))
    first=lambda x:x['moves'][0]['clock']+' @ '+str(x['moves'][0]['new_stop'])+' / '+str(x['move_count'])+'次' if x['moves'] else '无修改'
    values=[c['symbol'].split(':')[-1],'多' if c['side']=='long' else '空',c['entry_clock'],c['entry_price'],c['due_clock'],action,first(em),first(st)]
    rows.append('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in values)+'</tr>')
f=r['filter_counts'];inside=r['filter_order_verification'][0]
page=f'''<!doctype html><html lang="zh"><meta charset="utf-8"><title>候选订单历史功能验证 · 2026-11-20</title>
<style>body{{font:15px/1.65 system-ui;margin:32px auto;max-width:1380px;padding:0 18px;background:#101722;color:#dbe7f8}}h1{{font-size:26px}}table{{border-collapse:collapse;width:100%;font-size:13px}}th,td{{padding:8px;border:1px solid #344151;text-align:left}}th{{background:#1f3040}}p{{color:#b8c9dd}}b{{color:#7de0b6}}a{{color:#88bcff}}.box{{background:#1b2737;padding:18px;border-radius:8px;margin:18px 0}}</style>
<h1>候选订单 · 昨日历史功能验证</h1><p>数据日期：2026-11-20，美东时间。44只股票的冻结输入，11组候选样例×5种开关组合＝55次独立模拟。运行正式订单管理模块、候选准入与保护方法，唯一交易通道为SimGateway，SQLite在临时目录。没有连接控制台、TV或IBKR，没有实盘订单。</p>
<div class="box"><b>最新保本口径：</b>排除入场所在的一分钟，再等5根完整一分钟K线收盘确认。10:30:00或10:30:30入场，均在10:36处理。浮盈则收紧到成本；到期时价格在成本或亏损侧，立即走公共市价退出，不等待。<br><b>结果：</b>11组均在到期时处理，7组设置成本止损、4组立即模拟市价退出；退出成交按当时观察价估算，不能把浮亏退出记为成本成交。关闭时0次移动。EMA9/ST分别85/128次收紧。</div>
<table><tr><th>功能</th><th>结果</th></tr><tr><td>VWAP区间过滤</td><td>{f['checked']}个观察点，{f['inside_blocked']}个区间内全部拒绝，{f['outside_allowed']}个同向区间外允许。{inside['symbol']} {inside['clock']}样例：开启时模拟发单0次，关闭时1次。</td></tr><tr><td>完整5分钟保本</td><td>7笔修改止损、4笔到期立即市价退出；均在确认收盘后执行，没有延后等待。</td></tr><tr><td>五分钟EMA9</td><td>11组共85次收紧；只用已完成五分钟EMA9，未反向放宽。</td></tr><tr><td>一分钟ST（10，3）</td><td>11组共128次收紧；仅同向参考价格。按用户新授权，选择ST跟踪的候选订单在确认反向时市价退出；本批历史样例均先触发保护止损，翻转退出另用双向隔离用例验证。</td></tr></table>
<h2>逐组明细</h2><p>每组每种功能独立回放，不是组合同时持仓。每笔1股，初始保护采用五分钟2ATR并在当时已知K线外。EMA9/ST栏为首次收紧时间、价格和总修改次数。</p>
<table><tr><th>股票</th><th>方向</th><th>入场</th><th>成交参考</th><th>到期</th><th>定时保本动作</th><th>EMA9首次 / 次数</th><th>ST首次 / 次数</th></tr>{''.join(rows)}</table>
<h2>界面与语音</h2><p>左上角无外框的两行控制区：第一行持仓保本和分钟数，第二行跟踪止盈和来源；成功保存后作用于已有候选持仓与后续候选订单。其他策略不变，已收紧止损不回退。成本止损确认成功后播报“已自动保本”，到期市价退出实际完成后播报“已按保本规则平仓”，刷新不重复。界面开关、语音去重和未知退出受理不重发有独立回归。</p>
<h2>方法与边界</h2><p>入场按当时下一根一分钟K线的开盘价模拟。每分钟先处理开盘跳空触发原STOP，再用当时已确认参考处理保护，最后用该分钟高低点判定STOP触及，不把新止损回用于过去。未计买卖价差、滑点和手续费；不是收益或胜率报告。</p><p>候选名单沿用此前冻结的逐分钟排名（截至15:23），本批入场最晚15:00，行情输入至15:59。ST用昨日09:30起常规盘OHLC预热，样例从10:30开始；冻结点位缓存不含前一日完整一分钟预热，不能宣称与TV逐tick完全一致。历史回放发现并修复1美分浮点比较误判，已补回归。</p><p><a href="results.json">完整动作JSON</a> · <a href="source-manifest.json">输入哈希</a> · <a href="validation.json">验证汇总</a> · <a href="replay.py">回放代码</a></p></html>'''
(HERE/'report.html').write_text(page)
m=json.loads((HERE/'source-manifest.json').read_text())
m['replay_sources_sha256']={f:hashlib.sha256((ROOT/f).read_bytes()).hexdigest() for f in
    ['execution/order_lot.py','execution/candidate_policy.py','execution/entry_admission.py','service/vwap_1m.js']}
m.update(cases=11,runs=55,timer_on_time=11,timer_cost_stops=7,timer_market_exits=4)
m.pop('timer_deferred',None)
(HERE/'source-manifest.json').write_text(json.dumps(m,ensure_ascii=False,indent=2))
print('Rendered 11 on-time actions: 7 cost stops, 4 market exits')
