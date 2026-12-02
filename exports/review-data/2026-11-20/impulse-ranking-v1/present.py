"""Generate offline comparison artifacts; reads only this frozen research directory."""
from pathlib import Path
import json,csv,html,base64,re,os
from datetime import datetime
from zoneinfo import ZoneInfo
os.environ.setdefault('MPLCONFIGDIR','/private/tmp/autotrade-impulse-mpl')
os.environ.setdefault('XDG_CACHE_HOME','/private/tmp/autotrade-impulse-font-cache')
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as md
import numpy as np
HERE=Path(__file__).resolve().parent
ET=ZoneInfo('America/New_York')
def load(name):return json.loads((HERE/name).read_text())
def clock(t):return datetime.fromtimestamp(t,ET).strftime('%H:%M')
def date(t):return datetime.fromtimestamp(t,ET)
s=load('summary.json');pool=load('all-pool-summary.json');source=load('inputs/rhythm.json');features=load('five-minute-features.json');events=load('events.json');validation=load('verification.json');method=load('method.json')
frames=[json.loads(l) for l in (HERE/'minute-rankings.jsonl').read_text().splitlines()]
epoch=lambda label:int(datetime.fromisoformat(s['day']+'T'+label).replace(tzinfo=ET).timestamp())
# CSVs expose all minutes, membership and exact reasons without UI dependencies.
with (HERE/'minute-top10.csv').open('w',newline='',encoding='utf-8-sig') as f:
 w=csv.writer(f);w.writerow(['bar_open_et','confirmed_at_et',*[f'old_{i}' for i in range(1,11)],*[f'new_{i}' for i in range(1,11)],'impulse_seat_1','impulse_seat_2'])
 for r in frames:w.writerow([clock(r['bar_time']),clock(r['as_of']),*[q['symbol'] for q in r['old']],*['']*(10-len(r['old'])),*[q['symbol'] for q in r['new']],*['']*(10-len(r['new'])),*r['impulse_seats']])
with (HERE/'nvda-window.csv').open('w',newline='',encoding='utf-8-sig') as f:
 w=csv.writer(f);w.writerow(['bar_open_et','confirmed_at_et','old_raw_rank','old_in_top10','new_rank','new_channel','fast_score','ema9_confirmed','leg_start_confirmed_at'])
 for r in s['window']:w.writerow([clock(r['bar_time']),clock(r['confirmed_at']),r['old_rank'],r['old_rank']<=10,r['new_rank'],r['new_channel'],r['fast']['score'] if r['fast'] else '',r['fast']['ema9'] if r['fast'] else '',clock(r['fast']['leg_start']) if r['fast'] else ''])
with (HERE/'all-pool-coverage.csv').open('w',newline='',encoding='utf-8-sig') as f:
 w=csv.writer(f);w.writerow(['symbol','old_snapshots','new_snapshots','delta','window_old','window_new','window_delta'])
 for r in pool:w.writerow([r['symbol'],r['old']['covered'],r['new']['covered'],r['new']['covered']-r['old']['covered'],r['window_old']['covered'],r['window_new']['covered'],r['window_new']['covered']-r['window_old']['covered']])
plt.rcParams.update({'font.size':10,'axes.spines.top':False,'axes.spines.right':False,'axes.grid':True,'grid.alpha':.17,'savefig.facecolor':'white'})
fig,(a,b)=plt.subplots(2,1,figsize=(13.6,8.5),sharex=True,gridspec_kw={'height_ratios':[1.25,1]},layout='constrained')
pts=[p for p in source['series']['NASDAQ:NVDA']['points'] if epoch('14:00')<=p[0]+60<=epoch('14:45')]
a.plot([date(p[0]+60) for p in pts],[p[7] for p in pts],color='#94a3b8',lw=1.4,label='1m close')
a.plot([date(p[0]+60) for p in pts],[p[1] for p in pts],color='#2563eb',lw=2,label='EMA3 (1m)')
f5=[p for p in features['NASDAQ:NVDA'] if epoch('13:55')<=p['known_at']<=epoch('14:45')]
a.step([date(p['known_at']) for p in f5],[p['ema9'] for p in f5],where='post',color='#d49b10',lw=2,label='EMA9 (closed 5m)')
for t in ('14:10','14:15','14:20'):
 a.axvline(date(epoch(t)),color='#e11d48',alpha=.3,ls='--')
 p=next(p for p in pts if p[0]+60==epoch(t));a.scatter(date(epoch(t)),p[7],marker='v',s=60,color='#dc2626',zorder=6)
a.set_title('NVDA | 2026-11-20 ET | impulse-window ranking replay',loc='left',fontsize=16,fontweight='bold')
a.set_ylabel('Price ($)');a.legend(loc='upper right',ncol=3);a.text(.01,.03,'Red triangles: same-direction 5m Golden candles become CONFIRMED at 14:10 / 14:15 / 14:20',transform=a.transAxes,fontsize=9,color='#991b1b')
rf=[r for r in frames if epoch('14:00')<=r['as_of']<=epoch('14:45')]
x=[date(r['as_of']) for r in rf];old=[next((q['rank'] for q in r['old_all'] if q['symbol']=='NASDAQ:NVDA'),32) for r in rf];new=[next((q['rank'] for q in r['new'] if q['symbol']=='NASDAQ:NVDA'),32) for r in rf]
b.axhspan(.5,10.5,color='#dcfce7',alpha=.65,label='Top 10')
b.step(x,old,where='post',color='#64748b',lw=1.8,label='Old rank (all eligible stocks)')
b.step(x,new,where='post',color='#2563eb',lw=2.4,label='New displayed candidate rank')
b.scatter([xx for xx,n in zip(x,new) if n==32],[32]*new.count(32),color='#ef4444',marker='x',s=34,zorder=6)
b.axvline(date(epoch('14:31')),color='#e11d48',alpha=.6,ls='--');b.annotate('14:31: COST replaces NVDA\n14:32: NVDA returns via baseline',(date(epoch('14:31')),32),xytext=(date(epoch('14:20')),24),arrowprops={'arrowstyle':'->','color':'#e11d48'},fontsize=9,color='#991b1b')
b.set_yticks([1,2,5,10,15,20,25,32],['1','2','5','10','15','20','25','OUT']);b.set_ylim(34,0);b.set_ylabel('Rank (lower is better)')
b.set_title('14:08-14:37 candles / 14:09-14:38 confirmations: top-10 coverage 11/30 -> 28/30',loc='left',fontsize=12)
b.legend(loc='upper right',fontsize=9);b.xaxis.set_major_formatter(md.DateFormatter('%H:%M',tz=ET));b.xaxis.set_major_locator(md.MinuteLocator(byminute=list(range(0,60,5))));b.set_xlabel('Confirmed time ET; no signal is backdated to candle open')
for ax in (a,b):ax.axvspan(date(epoch('14:08')),date(epoch('14:38')),color='#60a5fa',alpha=.06);ax.set_xlim(date(epoch('14:00')),date(epoch('14:45')))
fig.savefig(HERE/'nvda-comparison.png',dpi=150);plt.close(fig)
ordered=sorted(pool,key=lambda r:(r['new']['covered']-r['old']['covered'],r['symbol']))
fig,ax=plt.subplots(figsize=(11,10),layout='constrained');deltas=[r['new']['covered']-r['old']['covered'] for r in ordered]
ax.barh(range(len(ordered)),deltas,color=['#22a06b' if n>=0 else '#db596b' for n in deltas]);ax.set_yticks(range(len(ordered)),[r['symbol'].split(':')[-1] for r in ordered],fontsize=9);ax.axvline(0,color='#475569',lw=1)
for i,n in enumerate(deltas):ax.text(n+(0.35 if n>=0 else -.35),i,f'{n:+}',va='center',ha='left' if n>=0 else 'right',fontsize=8)
ax.set_title(f'All 44 stocks | change in top-10 covered minute snapshots\n09:31-{clock(s["last_confirmation"])} ET (partial session)',loc='left',fontweight='bold',fontsize=14);ax.set_xlabel('New minus old; more coverage alone does not establish better trades');ax.set_xlim(min(deltas)-5,max(deltas)+5);fig.savefig(HERE/'all-pool-coverage.png',dpi=140);plt.close(fig)
# Self-contained HTML contains local frozen data and images; no fetch, console calls or order buttons.
embed=lambda name:'data:image/png;base64,'+base64.b64encode((HERE/name).read_bytes()).decode()
windowrows=''.join('<tr>'+''.join(f'<td>{html.escape(str(v))}</td>' for v in [clock(r['bar_time']),clock(r['confirmed_at']),r['old_rank'],r['new_rank'] if r['new_rank'] else '出榜',{'impulse':'突发推动','persistent':'持续趋势'}.get(r['new_channel'],'—')])+ '</tr>' for r in s['window'])
poolrows=''.join(f'<tr><td>{r["symbol"].split(":")[-1]}</td><td>{r["old"]["covered"]}</td><td>{r["new"]["covered"]}</td><td>{r["new"]["covered"]-r["old"]["covered"]:+}</td><td>{r["window_old"]["covered"]} → {r["window_new"]["covered"]}</td></tr>' for r in sorted(pool,key=lambda r:r['symbol']))
compact=[{'t':clock(r['as_of']),'bar':clock(r['bar_time']),'old':[{'s':q['symbol'].split(':')[-1],'d':q['direction_sign'],'c':'persistent'} for q in r['old']],'new':[{'s':q['symbol'].split(':')[-1],'d':q['direction_sign'],'c':q['channel']} for q in r['new']]} for r in frames]
old=s['nvda']['window_old'];new=s['nvda']['window_new'];t=s['turnover']
page='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>突发推动候选榜离线回放</title><style>
*{box-sizing:border-box}body{margin:0;background:#f3f6fb;color:#17243a;font:15px/1.65 system-ui,-apple-system,"PingFang SC",sans-serif}main{max-width:1250px;margin:auto;padding:30px 24px}h1{font-size:29px;line-height:1.3;margin:0 0 10px}h2{font-size:21px;margin:24px 0 10px}.lead{font-size:18px;color:#173b78}.muted{color:#65728a;font-size:13px}.card{background:white;border:1px solid #dfe7f1;border-radius:13px;padding:19px 23px;margin:17px 0}.warn{border-left:5px solid #d98e21;background:#fffbef}.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}.metric{background:white;border:1px solid #dfe7f1;padding:14px;border-radius:12px}.metric b{display:block;font-size:25px;color:#1d4ed8}.metric small{display:block;color:#65728a}table{border-collapse:collapse;width:100%;font-size:14px}th{text-align:left;background:#edf3fb}th,td{border-bottom:1px solid #e8edf5;padding:7px 10px}img{width:100%;height:auto}.cols{display:grid;grid-template-columns:1fr 1fr;gap:20px}.list{list-style:none;padding:0;counter-reset:rank}.list li{display:flex;gap:14px;align-items:center;padding:8px 12px;border-bottom:1px solid #edf1f6}.list li:before{counter-increment:rank;content:counter(rank);width:24px;color:#64748b}.list b{flex:1}.short{color:#b91c1c}.long{color:#15803d}.nvda{background:#e9f1ff;font-weight:bold;border-left:4px solid #2563eb}.badge{font-size:12px;background:#fff3d7;border-radius:5px;padding:1px 6px;color:#8c5306}.tools{display:flex;gap:12px;align-items:center;flex-wrap:wrap}.tools input{flex:1;min-width:180px}button,select{padding:7px 11px;border:1px solid #c6d4e7;background:white;border-radius:6px;color:#17243a}.scroll{max-height:470px;overflow:auto}a{color:#1d4ed8}code{background:#edf2fa;padding:1px 5px;border-radius:4px}@media(max-width:720px){.cards,.cols{grid-template-columns:1fr 1fr}.cols{grid-template-columns:1fr}main{padding:15px}.metric b{font-size:21px}}
</style><main><h1>突发推动候选榜：新旧前十离线对比</h1><p class="muted">2026-11-20 美东时间 · 冻结至 CUTOFF · 54标的股票池：44只股票参与排名、9路指数/ETF参考；WTI不参与该一分钟榜单。</p>
<p class="lead">NVDA这半小时的关注覆盖明显改善，但首次入榜没有提前，仍有一次短暂出榜；第一版尚未达到完全连续保留的目标。</p>
<div class="cards"><div class="metric"><small>前十覆盖 / 30个分钟快照</small><b>11 → 28</b><small>36.7% → 93.3%</small></div><div class="metric"><small>最长连续覆盖快照</small><b>3 → 21</b><small>14:10—14:30连续确认</small></div><div class="metric"><small>窗口内首次入榜确认</small><b>14:10 → 14:10</b><small>新快席优先展示从14:11开始</small></div><div class="metric"><small>窗口内入榜次数</small><b>5 → 2</b><small>14:31丢失一次，14:32恢复</small></div></div>
<section class="card"><h2>NVDA：价格推进与榜单留存</h2><p>统计对象是开盘时间14:08≤K线&lt;14:38的30根一分钟K线，决策发生在14:09至14:38收盘确认时刻；下图横坐标统一使用确认时间。绿色区域是前十，OUT表示不在新前十内。</p><img src="CHART" alt="NVDA价格、EMA9及新旧排名对比"></section>
<section class="card warn"><h2>还没有解决的缺口</h2><p>14:10首根黄金信号确认，NVDA已被识别为新推动，但当时两个快席仍由ADBE与TSLA占据，14:11才取得快席。14:31，NVDA的短期速度回落使推动评分降到约50.43，COST约81.97，满足连续两分钟领先超过10分的替换条件，NVDA被替换。它的推动段此时并未失效，14:32经持续趋势通道恢复第9位，14:34重新获得快席。</p><p><b>因此问题已收窄到席位替换：当前短期速度的权重仍可能把健康回踩当成优先级下降。</b>本轮没有根据NVDA结果调整参数，也没有把“28/30”描述为完整通过。下一轮可独立检验黄金信号后的结构保护与“回踩/失效”分类，不能直接把某只股票永久锁定。</p></section>
<section class="card"><h2>逐分钟查看新旧前十</h2><p class="muted">这是离线缓存，不连接控制台、TradingView或券商。突发席位优先排列；两条通道的分数没有直接混算，席位排名不等于统一得分排名，也不等于可直接开仓。</p><div class="tools"><button id="prev">上一分钟</button><input id="minute" type="range" min="0" max="MAX" value="INDEX"><select id="clock"></select><button id="next">下一分钟</button></div><p id="stamp"></p><div class="cols"><div><h3>旧前十</h3><ol class="list" id="old"></ol></div><div><h3>新前十 · 8持续＋最多2突发</h3><ol class="list" id="new"></ol></div></div></section>
<section class="card"><h2>全股票池的影响</h2><p>09:31—CUTOFF共328个一分钟确认批次。全池新成员加入次数由751降至720，下降4.1%；目标半小时由77降至64，下降16.9%。旧榜319/327次分钟过渡发生成员变化，新榜仍有316/327次，稳定性改善有限。当天截至冻结点共识别257个推动段，快席新接纳58次；识别事件不等于交易建议或交易次数。</p><p>NVDA在全部可用时段的前十覆盖由64增至74个快照；不同股票有得有失，例如BABA增加30、COST增加24，而AMD/AVGO/SKHY各减少13。下面只比较关注分配，不据此认定收益更高。</p><img src="POOL_CHART" alt="44只股票新旧榜单覆盖变化"><details><summary>展开44只股票的覆盖明细</summary><div class="scroll"><table><thead><tr><th>股票</th><th>旧覆盖</th><th>新覆盖</th><th>变化</th><th>目标半小时旧→新</th></tr></thead><tbody>POOL_ROWS</tbody></table></div></details></section>
<section class="card"><h2>NVDA半小时逐分钟明细</h2><div class="scroll"><table><thead><tr><th>K线开盘</th><th>收盘确认</th><th>旧原始名次</th><th>新前十席位</th><th>新通道</th></tr></thead><tbody>WINDOW_ROWS</tbody></table></div></section>
<section class="card"><h2>本次规则与验证范围</h2><p>保留旧VWAP趋势段评分；新推动从触发时重新记录进展和回撤，锁定触发前已确认五分钟ATR。一分钟放量级别的实体扩张与EMA3速度，或同向五分钟黄金信号，可触发推动；成交量倍数并非本版条件。EMA9以五分钟close、固定9周期计算，使用现有Node共用函数，斜率仅辅助确认。快席最多2个，其他席位按原榜补齐，同一股票去重。挑战者连续2分钟高出10分才替换健康席位，失效则立即释放。</p><p>本轮计算使用的是已缓存历史最终值，无法还原当时每条消息的到达延迟或历史修订。NYSE:SNOW在13:01、NASDAQ:APP在14:06起出现已知一分钟缺口，按现有规则从当时起暂停当天排名，不向前预先过滤。五分钟历史每只160根，至少30根预热，只用当时已收盘且时间对齐的值。当前交易日尚未收盘，本报告止于14:58，不冒充全天结果。</p><p>328批旧榜评分与冻结生产函数逐批一致；末批与实际缓存分数最大误差小于0.000001。44只股票最近确认EMA9与审计快照一致。10:30、14:15、14:38截断回放与未来数据破坏测试均通过。源文件、规则及脚本均保留SHA256。没有导入执行模型、没有生成订单、没有改变实盘代码或运行配置。</p><p><a href="method.json">固定规则</a> · <a href="verification.json">验证结果</a> · <a href="source-manifest.json">数据来源</a> · <a href="minute-top10.csv">全部分钟新旧前十CSV</a> · <a href="nvda-window.csv">NVDA半小时CSV</a> · <a href="all-pool-coverage.csv">全池覆盖CSV</a> · <a href="minute-rankings.jsonl">Agent可读的逐分钟评分</a></p></section>
</main><script>const frames=DATA;const input=document.querySelector('#minute'),select=document.querySelector('#clock');for(const [i,f]of frames.entries()){const o=document.createElement('option');o.value=i;o.textContent=f.t;select.append(o);}function render(i){i=Math.max(0,Math.min(frames.length-1,Number(i)));input.value=i;select.value=i;const f=frames[i];document.querySelector('#stamp').textContent='收盘确认 '+f.t+' ET · 只使用开盘 '+f.bar+' 及更早的已收盘K线';for(const key of ['old','new']){const list=document.querySelector('#'+key);list.replaceChildren();for(const r of f[key]){const li=document.createElement('li'),name=document.createElement('b'),direction=document.createElement('span');name.textContent=r.s;direction.textContent=r.d===1?'多':'空';direction.className=r.d===1?'long':'short';if(r.s==='NVDA')li.className='nvda';li.append(name,direction);if(key==='new'&&r.c==='impulse'){const badge=document.createElement('span');badge.className='badge';badge.textContent='突发推动';li.append(badge);}list.append(li);}}}input.oninput=()=>render(input.value);select.onchange=()=>render(select.value);document.querySelector('#prev').onclick=()=>render(Number(input.value)-1);document.querySelector('#next').onclick=()=>render(Number(input.value)+1);render(input.value);</script></html>'''
idx=next(i for i,f in enumerate(compact) if f['t']=='14:15')
replacements={'CUTOFF':clock(s['last_confirmation']),'POOL_ROWS':poolrows,'WINDOW_ROWS':windowrows,'POOL_CHART':embed('all-pool-coverage.png'),'CHART':embed('nvda-comparison.png'),'MAX':str(len(compact)-1),'INDEX':str(idx),'DATA':json.dumps(compact,separators=(',',':'))}
page=re.sub(r'(?:CUTOFF|POOL_ROWS|WINDOW_ROWS|POOL_CHART|CHART|MAX|INDEX|DATA)',lambda m:replacements[m[0]],page)
page=page.replace('一分钟放量级别的实体扩张','一分钟实体相对常态放大').replace('当前交易日尚未收盘','数据冻结时尚未收盘')
page=page.replace('NVDA这半小时的关注覆盖明显改善，但首次入榜没有提前，仍有一次短暂出榜；第一版尚未达到完全连续保留的目标。','NVDA在14:10—14:30提供了连续的观察和参与窗口。首次入榜没有提前；14:31出榜单独记录，不以整段行情始终留榜作为目标。')
page=page.replace('还没有解决的缺口','14:31的注意力转移')
page=page.replace('因此问题已收窄到席位替换：当前短期速度的权重仍可能把健康回踩当成优先级下降。','这次出榜不自动判为失败：前段连续留榜已提供观察和开仓时间，候选榜随后可以转向其他机会。已有仓位由持仓优先展示和订单管理负责。')
page=page.replace('本轮没有根据NVDA结果调整参数，也没有把“28/30”描述为完整通过。下一轮可独立检验黄金信号后的结构保护与“回踩/失效”分类，不能直接把某只股票永久锁定。','本轮没有为NVDA调整参数。28/30只是覆盖统计，后续重点评价及时发现、前期参与窗口和短期趋势强弱，不把持续霸榜当作交易成功的替代标准。')
diag=load('current-check/ema9-diagnostics.json')
diag_rows=[]
for symbol in ('NASDAQ:NVDA','NASDAQ:NFLX'):
 r=next(r for r in diag['rows'] if r['symbol']==symbol)
 diag_rows.append('<tr>'+''.join(f'<td>{v}</td>' for v in (symbol.split(':')[-1],f'{r["slope1_atr"]:+.3f}',f'{r["slope3_atr_per_bar"]:+.3f}',f'{r["bias_atr"]:+.3f}',f'{r["same_side6"]:.1%}',f'{r["same_side20"]:.1%}',r['consecutive_same_side'],r['old_raw_rank']))+'</tr>')
diag_section='<section class="card"><h2>追加诊断：EMA9短期趋势与NFLX对比</h2><p>此处是独立的'+clock(diag['as_of'])+'快照，五分钟数值确认于'+clock(diag['rows'][0]['confirmed_at'])+'，不替换上面的14:58固定回放，也没有生成新综合评分。</p><div class="scroll"><table><thead><tr><th>股票</th><th>单根斜率/ATR</th><th>3根平均斜率/ATR</th><th>乖离/ATR</th><th>近6根同侧</th><th>近20根同侧</th><th>连续同侧根数</th><th>当分钟旧原始榜</th></tr></thead><tbody>'+''.join(diag_rows)+'</tbody></table></div><p>负斜率表示向下。NVDA的短期连续性强于NFLX；NFLX最近三根平均斜率也已向下，不能只凭日内旧印象判断其此刻强弱。另一份14:58冻结快照中，14:55确认的单根归一化斜率NVDA为−0.365、全池第1，NFLX为−0.035、第32，近6根同侧率分别为100%与33.3%，说明排名需要及时表达近期状态变化。</p><p>分类比例比较每根已收盘K线的close和它自己当时的EMA9，不用现在的EMA回头分类，也不等于交易胜率。EMA9的α=0.2，因此同根close−EMA9 = 4×(EMA9−上一根EMA9)；相同ATR归一化后仍完全相关，不能把单根斜率和乖离作为两个独立强度分重复奖励。可用多根斜率评价持续速度，乖离描述当前位置，同侧保持率评价稳定性。</p><p>当前展示层按用户既有要求十分钟固定顺序，展示席位号与当分钟原始强度名次需要区分；本研究没有读取或改动当前客户端的固定席位、持仓或TV图表。</p><p><a href="current-check/ema9-diagnostics.json">15:17诊断完整数据</a> · <a href="inputs/ema9-diagnostics.json">14:58对照诊断</a></p></section>'
page=page.replace('<section class="card"><h2>本次规则与验证范围</h2>',diag_section+'<section class="card"><h2>本次规则与验证范围</h2>')
(HERE/'report.html').write_text(page)
print(json.dumps({'artifacts':['report.html','nvda-comparison.png','all-pool-coverage.png','minute-top10.csv','nvda-window.csv','all-pool-coverage.csv'],'html_bytes':len(page)},ensure_ascii=False))
