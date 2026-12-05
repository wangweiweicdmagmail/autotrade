"""One cached AVGO session; offline research only. Never imports an execution gateway."""
import os
os.environ.setdefault('MPLCONFIGDIR', '/private/tmp/autotrade-avgo-mpl')
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import matplotlib
matplotlib.use('Agg')
from matplotlib import pyplot as plt, dates as mdates, font_manager
from matplotlib.patches import Rectangle

ROOT = Path(__file__).resolve().parent
ET = ZoneInfo('America/New_York')
data = json.loads((ROOT / 'computed.json').read_text())
inputs = json.loads((ROOT / 'inputs.json').read_text())
session = data['sessions']['extended']
points = {p[0]: p for p in session['points']}
emas = {p['time']: p for p in session['ema']}
stamp = lambda clock: int(datetime.fromisoformat('2026-11-20T'+clock).replace(tzinfo=ET).timestamp())
clock = lambda t: datetime.fromtimestamp(t, ET).strftime('%H:%M')
five = [b for b in session['five'] if stamp('09:30') <= b['time'] < stamp('16:00')]
minute = [b for b in inputs['datasets']['extended']['bars'] if stamp('09:30') <= b['time'] < stamp('16:00')]

rows = []
for b in five:
    p = points[b['time']+240]
    e = emas[b['time']]
    rows.append({**b, 'time_et': clock(b['time']), 'known_at_et': clock(b['time']+300),
        'vwap': p[2], 'sigma': p[3], 'close_z': (b['close']-p[2])/p[3],
        'low_z_at_close': (b['low']-p[2])/p[3],
        'ema9_at_close': e['ema_9'], 'predicted_ema9_fixed': e['quote_touch_price'],
        'ema9_z': (e['ema_9']-p[2])/p[3],
        'touch_final_ema9': b['low'] <= e['ema_9'] <= b['high'],
        'touch_predicted_ema9': b['low'] <= e['quote_touch_price'] <= b['high'],
        'body_pct': abs(b['close']-b['open'])/b['open']*100,
        'body_fraction': abs(b['close']-b['open'])/(b['high']-b['low'])})
signal = next(r for r in rows if r['time_et'] == '09:55')
first = next(b for b in minute if b['time'] == stamp('09:55'))
prior_sigma = points[stamp('09:54')][3]
prior_band = points[stamp('09:54')][2] - 2*prior_sigma
prior_atr = emas[stamp('09:50')]['atr']
after = [b for b in minute if stamp('10:00') <= b['time'] < stamp('10:25')]
later = next(r for r in rows if r['time_et'] >= '10:00' and r['touch_predicted_ema9'])
selected = [r for r in rows if '09:55' <= r['time_et'] <= '10:20']
facts = {'symbol': data['symbol'], 'day': data['day'], 'timezone': 'America/New_York',
    'source_database': inputs['source_database'], 'source': session['source'],
    'coverage': {k: v['coverage'] for k, v in data['sessions'].items()},
    'calculation': 'Shared production confirmed 1m VWAP/sigma; five-minute OHLC aggregated from 1m; local PineTS e9pb EMA9',
    'price_source_note': 'Archive resolved to BATS:AVGO, not a consolidated executable Quote or an order fill.',
    'five_minute_time_note': 'All K-line times are OPEN times. Five-minute confirmation is five minutes later.',
    'signal': signal, 'first_minute': {**first, 'close_z': (first['close']-points[first['time']][2])/points[first['time']][3],
        'body_pct': (first['open']-first['close'])/first['open']*100,
        'body_sigma_using_prior': (first['open']-first['close'])/prior_sigma},
    'prior_lower_2sigma': prior_band, 'prior_atr14_5m': prior_atr,
    'one_atr_short_stop_from_first_minute_close': first['close']+prior_atr,
    'rebound_max_0956_0958': max(b['high'] for b in minute if stamp('09:56')<=b['time']<=stamp('09:58')),
    'consecutive_six_low_beyond_contemporaneous_lower_2sigma': all(r['low_z_at_close'] < -2 for r in selected),
    'six_close_beyond_lower_2sigma_count': sum(r['close_z'] < -2 for r in selected),
    'first_later_predicted_touch_bar': later['time_et'],
    'first_confirmed_5m_ema_below_lower_1sigma': next({'bar_time_et':r['time_et'],
        'confirmed_at_et':r['known_at_et'],'ema9_z':r['ema9_z'],'close':r['close']}
        for r in rows if r['time_et']>='09:55' and r['ema9_z'] < -1),
    'post_5m_confirmation_reference': {'reference_close': signal['close'], 'max_high_until_1025': max(b['high'] for b in after),
        'min_low_until_1025': min(b['low'] for b in after),
        'favorable_pct': (signal['close']-min(b['low'] for b in after))/signal['close']*100,
        'adverse_pct': (max(b['high'] for b in after)-signal['close'])/signal['close']*100},
    'six_bars': selected, 'all_regular_five_minute_bars': rows,
    'limits': ['Latest cached historical revisions, not a reconstruction of archived realtime Quotes.',
        'A final intrabar EMA plotted against a historical candle cannot identify an exact live touch time.',
        'No orders, broker calls, optimized parameter search, slippage or profit backtest.']}
(ROOT/'review.json').write_text(json.dumps(facts, ensure_ascii=False, indent=2))

font_manager.fontManager.addfont('/System/Library/Fonts/Supplemental/Arial Unicode.ttf')
plt.rcParams.update({'font.family': 'Arial Unicode MS', 'font.size': 11, 'axes.unicode_minus': False,
    'axes.spines.top': False, 'axes.spines.right': False, 'axes.edgecolor': '#a0aab6',
    'text.color': '#253449', 'axes.labelcolor': '#253449', 'xtick.color':'#536174', 'ytick.color':'#536174'})
fig, axs = plt.subplots(2, 1, figsize=(14, 9.8), gridspec_kw={'height_ratios':[1.5,1]}, layout='constrained')
fig.suptitle('AVGO · 2026-11-20｜急跌后的延续，与第一分钟的反弹风险', fontsize=19, weight='bold')
def x(t): return mdates.date2num(datetime.fromtimestamp(t, ET))
def candles(ax, bars, seconds):
    width = seconds/86400*.65
    for b in bars:
        mid = x(b['time']+seconds/2)
        color = '#d44d55' if b['close']<b['open'] else '#209f7a'
        ax.vlines(mid, b['low'], b['high'], color=color, linewidth=1.2)
        ax.add_patch(Rectangle((mid-width/2,min(b['open'],b['close'])),width,
            max(abs(b['close']-b['open']),.03),facecolor=color,edgecolor=color,linewidth=.7))
def rails(ax, start, end):
    ps = [p for p in session['points'] if start<=p[0]+60<=end]
    ts = [x(p[0]+60) for p in ps]
    ax.plot(ts,[p[2] for p in ps],color='#ba8c19',linewidth=1.7,label='VWAP（确认1分钟）')
    ax.plot(ts,[p[2]-p[3] for p in ps],color='#a6adb7',linewidth=1.0,label='−1σ')
    ax.plot(ts,[p[2]-2*p[3] for p in ps],color='#b52d50',linewidth=1.7,label='−2σ')
    ax.fill_between(ts,[p[2]-p[3] for p in ps],[p[2]-2*p[3] for p in ps],color='#f4dce4',alpha=.5)
for ax in axs:
    ax.grid(axis='both',color='#e8ecf1',linewidth=.65)
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M',tz=ET))
    ax.set_ylabel('价格（美元）')
start,end = stamp('09:30'),stamp('11:20')
candles(axs[0],[b for b in five if start<=b['time']<end],300)
rails(axs[0],start,end)
es = [e for e in session['ema'] if start<=e['time']+300<=end]
axs[0].step([x(e['time']+300) for e in es],[e['ema_9'] for e in es],where='post',
    color='#1685a9',linewidth=2,label='EMA9（收盘后才可用）')
targets=[e for e in session['ema'] if start<=e['time']<=end]
axs[0].step([x(e['time']) for e in targets],[e['quote_touch_price'] for e in targets],where='post',
    color='#e49a42',linestyle='--',linewidth=1.3,label='固定预测EMA9（系数1）')
axs[0].axvspan(x(stamp('09:55')),x(stamp('10:25')),color='#eab0bb',alpha=.16)
axs[0].annotate('09:55五分钟大阴线\n实体2.00% · 10:00确认',xy=(x(stamp('09:57:30')),333),
    xytext=(x(stamp('10:12')),343),arrowprops={'arrowstyle':'->','color':'#6b7380'},fontsize=11)
axs[0].annotate('11:10这根才再次覆盖预测线\n精确触及时刻无法由OHLC确定',
    xy=(x(stamp('11:12:30')),317.35),xytext=(x(stamp('10:35')),312),
    arrowprops={'arrowstyle':'->','color':'#6b7380'},fontsize=10)
axs[0].annotate('11:05确认：EMA9才到−1.04σ\n此前价格已完成主要一段下跌',
    xy=(x(stamp('11:05')),318.77),xytext=(x(stamp('10:28')),337.5),
    arrowprops={'arrowstyle':'->','color':'#1685a9'},fontsize=10,color='#1685a9')
axs[0].set_title('五分钟视图：后续反弹持续碰不到均线，预测也无法解决没有回踩的问题',loc='left',pad=12,fontsize=13)
axs[0].legend(loc='lower left',ncol=3,frameon=False,fontsize=9)
axs[0].set_xlim(x(start)-.001,x(end)+.001)
axs[0].xaxis.set_major_locator(mdates.MinuteLocator(byminute=range(0,60,10)))
start,end = stamp('09:53'),stamp('10:05')
candles(axs[1],[b for b in minute if start<=b['time']<end],60)
rails(axs[1],start,end)
axs[1].hlines(prior_band,x(stamp('09:55')),x(end),color='#54858a',linestyle=':',linewidth=1.5,
    label='冲击前已知的−2σ（冻结参照）')
axs[1].annotate('09:55分钟：339.80→331.92\n−2.32%，09:56确认',xy=(x(stamp('09:55:30')),331.92),
    xytext=(x(stamp('09:53:15')),329.6),arrowprops={'arrowstyle':'->','color':'#6b7380'},fontsize=10)
axs[1].annotate('随后反弹到338.01\n第一下追空存在被止损风险',xy=(x(stamp('09:58:30')),338.01),
    xytext=(x(stamp('10:00')),341.1),arrowprops={'arrowstyle':'->','color':'#6b7380'},fontsize=10)
axs[1].set_title('一分钟放大：先冲击、再反弹失败、随后继续下跌；不是单向直线',loc='left',pad=12,fontsize=13)
axs[1].set_ylim(328.5,343.2);axs[1].set_xlim(x(start)-.0002,x(end)+.0002)
axs[1].xaxis.set_major_locator(mdates.MinuteLocator(interval=1));axs[1].legend(loc='lower right',frameon=False,fontsize=9)
fig.supxlabel('美东时间｜K线按开盘时刻标注；VWAP/σ使用当前项目的extended一分钟确认口径\n来源：本地研究库，TV解析为BATS:AVGO；历史OHLC研究，不代表真实订单成交',fontsize=10)
fig.savefig(ROOT/'avgo_impulse.png',dpi=130,facecolor='white')
plt.close(fig)
body=''.join('<tr>'+''.join(f'<td>{v}</td>' for v in [r['time_et'],f"{r['open']:.2f}",f"{r['high']:.2f}",f"{r['low']:.2f}",f"{r['close']:.2f}",f"{r['close_z']:.2f}σ",f"{r['ema9_at_close']:.2f}",f"{r['predicted_ema9_fixed']:.2f}"] )+'</tr>' for r in selected)
(ROOT/'review.html').write_text('''<!doctype html><meta charset="utf-8"><title>AVGO急跌行情研究</title><style>body{font:16px system-ui;max-width:1180px;margin:32px auto;color:#253449;padding:0 20px}img{width:100%}table{border-collapse:collapse;width:100%}td,th{padding:10px;border-bottom:1px solid #ddd;text-align:right}p{line-height:1.75}</style><h1>AVGO 2026-11-20：冲击与延续</h1><p>复用本地完整缓存，常规盘390根一分钟无缺口；extended当日900根。所有K线时间均为美东开盘时间。计算采用项目当前确认一分钟VWAP/σ与PineTS五分钟EMA9，不声称等于另一周期或另一时段设置的TV轨道。</p><img src="avgo_impulse.png"><table><tr><th>时间</th><th>开</th><th>高</th><th>低</th><th>收</th><th>收盘位置</th><th>收盘EMA9</th><th>固定预测目标</th></tr>'''+body+'''</table><p>09:55–10:20六根最低价均低于各根收盘时的−2σ；其中五根收盘在−2σ外。09:55五分钟首根收在−1.88σ；该根第一分钟却收在−2.81σ，此后轨道随波动扩张。10:00之后直到11:10这根才再次覆盖固定预测EMA9。</p><p>研究方向：已有回踩入口保留，另研究冲击启动／反弹失败后的延续入口。先提醒、由人确认；用已知数据定义触发，不能等六根走完再证明第一根可交易。09:55一分钟大跌后反弹至338.01，说明首次2σ外收盘本身不足以证明立即追空的收益。</p><p>未修改实盘代码、未连接券商、未下单。详细数值及限制见同目录review.json。</p>''')
print(json.dumps({k:v for k,v in facts.items() if k not in ('all_regular_five_minute_bars','source','coverage')},ensure_ascii=False,indent=2))
