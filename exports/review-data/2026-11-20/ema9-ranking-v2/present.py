"""Present frozen, offline candidate-score research. No service or broker access."""
from pathlib import Path
import os,json,csv,base64,re,html,ast
from datetime import datetime
from zoneinfo import ZoneInfo
os.environ.setdefault('MPLCONFIGDIR','/private/tmp/autotrade-ema9-v2-mpl')
os.environ.setdefault('XDG_CACHE_HOME','/private/tmp/autotrade-ema9-v2-fonts')
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as md
import numpy as np
HERE=Path(__file__).resolve().parent;ET=ZoneInfo('America/New_York')
load=lambda p:json.loads((HERE/p).read_text())
clock=lambda t:datetime.fromtimestamp(t,ET).strftime('%H:%M') if t else '—'
date=lambda t:datetime.fromtimestamp(t,ET)
s=load('summary.json');pool=load('all-pool-summary.json');method=load('method.json');verification=load('verification.json')
frames=[json.loads(x) for x in (HERE/'minute-rankings.jsonl').read_text().splitlines()]
epoch=lambda label:int(datetime.fromisoformat(s['day']+'T'+label).replace(tzinfo=ET).timestamp())
# Agent-readable flattened full-universe attribution, plus three top-ten membership lists per minute.
with (HERE/'minute-top10.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.writer(f);w.writerow(['bar_open_et','confirmed_at_et',*[f'{k}_{i}' for k in ('old','v1','v2') for i in range(1,11)]])
 for fr in frames:
  row=[clock(fr['bar_time']),clock(fr['as_of'])]
  for k in ('old','v1','v2'):row.extend([r['symbol'] for r in fr[k]]+['']*(10-len(fr[k])))
  w.writerow(row)
with (HERE/'score-attribution.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.writer(f);w.writerow(['confirmed_at_et','symbol','direction','rank','score','old_rank','old_score','vwap_points','ema9_slope_points','classification_points','slope3_ATR_per_bar','classification6','classification20','bias_ATR_unscored','ema9_confirmed_at'])
 for fr in frames:
  for r in fr['v2_all']:w.writerow([clock(fr['as_of']),r['symbol'],r['direction_sign'],r['rank'],r['score'],r['old_rank'],r['old_score'],r['points']['vwap'],r['points']['slope'],r['points']['classification'],r['slope3_atr'],r['classification6'],r['classification20'],r['bias_atr'],clock(r['ema9_known_at'])])
with (HERE/'nvda-nflx-window.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.writer(f);w.writerow(['bar_open_et','confirmed_at_et','symbol','old_rank','v1_priority_seat','v2_score_rank','v2_score','slope3_ATR','classification6','bias_ATR_unscored'])
 for fr in s['window']:
  for symbol,r in fr['stocks'].items():w.writerow([clock(fr['bar_time']),clock(fr['confirmed_at']),symbol,r['old_rank'],r['v1_rank'],r['v2_rank'],r['v2_score'],r['ema9_slope3'],r['classification6'],r['bias_atr']])
plt.rcParams.update({'font.size':10,'axes.spines.top':False,'axes.spines.right':False,'axes.grid':True,'grid.alpha':.15,'savefig.facecolor':'white'})
view=[fr for fr in frames if epoch('14:05')<=fr['as_of']<=epoch('14:40')]
fig,axes=plt.subplots(2,1,figsize=(13.6,8.1),sharex=True,layout='constrained')
for i,(symbol,ax) in enumerate(zip(('NASDAQ:NVDA','NASDAQ:NFLX'),axes)):
 times=[date(fr['as_of']) for fr in view]
 def ranks(key):return[next((r['rank'] for r in fr[key] if r['symbol']==symbol),45) for fr in view]
 ax.axhspan(.5,10.5,color='#dcfce7',alpha=.65,label='Top 10');ax.axvspan(date(epoch('14:08')),date(epoch('14:38')),color='#60a5fa',alpha=.07)
 ax.step(times,ranks('old_all'),where='post',color='#64748b',lw=1.7,label='Old: VWAP score rank')
 if i==0:ax.step(times,ranks('v1'),where='post',color='#d97706',lw=1.6,ls='--',label='v1: 8+2 priority seat (not score rank)')
 ax.step(times,ranks('v2_all'),where='post',color='#2563eb' if i==0 else '#9333ea',lw=2.6,label='v2: EMA9-augmented score rank')
 for t in ('14:10','14:15','14:20'):ax.axvline(date(epoch(t)),color='#94a3b8',alpha=.3,ls=':')
 ax.set_ylim(46,0);ax.set_yticks([1,5,10,20,30,40,45],['1','5','10','20','30','40','OUT']);ax.set_ylabel('Rank / priority seat')
 ob=s['observers'][symbol]['window'];ax.set_title(symbol.split(':')[-1]+' | Top-10 snapshots: old '+str(ob['old']['covered'])+'/30 | v1 '+str(ob['v1']['covered'])+'/30 | v2 '+str(ob['v2']['covered'])+'/30',loc='left',fontweight='bold',fontsize=13)
 ax.legend(loc='lower left',fontsize=9)
axes[0].annotate('14:32 & 14:33: NVDA #1',(date(epoch('14:32')),1),xytext=(date(epoch('14:22')),15),arrowprops={'arrowstyle':'->','color':'#2563eb'},color='#1d4ed8',fontsize=10)

axes[1].xaxis.set_major_locator(md.MinuteLocator(byminute=range(0,60,5)));axes[1].xaxis.set_major_formatter(md.DateFormatter('%H:%M',tz=ET));axes[1].set_xlabel('Confirmed time ET | 1m candles opened 14:08-14:37 are evaluated at 14:09-14:38')
axes[1].set_xlim(date(epoch('14:05')),date(epoch('14:40')))
fig.suptitle('EMA9 scoring replay | 2026-11-20 | 40% VWAP + 40% slope + 20% same-side rate',fontsize=15,fontweight='bold')
fig.savefig(HERE/'nvda-nflx-ranks.png',dpi=150);plt.close(fig)
selected=['14:10','14:15','14:20','14:25','14:30','14:35','14:38']
fig,ax=plt.subplots(figsize=(13.6,5),layout='constrained');colors=['#94a3b8','#3b82f6','#22a06b']
for j,symbol in enumerate(('NASDAQ:NVDA','NASDAQ:NFLX')):
 x=np.arange(len(selected))+(j-.5)*.36;bottom=np.zeros(len(x));rows=[next(fr for fr in s['window'] if clock(fr['confirmed_at'])==t)['stocks'][symbol] for t in selected]
 for key,color,label in zip(('vwap','slope','classification'),colors,('VWAP structure (40)','EMA9 slope (40)','Same-side rate (20)')):
  vals=np.array([r['v2_points'][key] for r in rows]);ax.bar(x,vals,.33,bottom=bottom,color=color,label=label if j==0 else None,alpha=1 if j==0 else .65);bottom+=vals
 for xx,y,r in zip(x,bottom,rows):ax.text(xx,y+1,str(r['v2_rank']),ha='center',fontsize=8)
ax.set_xticks(range(len(selected)),selected);ax.set_ylim(0,104);ax.set_xlabel('Confirmed ET | each pair: NVDA left / NFLX right | number above bar = full-universe rank');ax.set_ylabel('Score points');ax.set_title('Score attribution: bias is shown in the report, contributes zero points',loc='left',fontweight='bold');ax.legend(ncol=3,loc='upper left',fontsize=9)
fig.savefig(HERE/'score-attribution.png',dpi=150);plt.close(fig)
# Tables and standalone interactive report. Embedded data never fetches or connects to live services.
keys=('old','v1','v2');labels=('旧VWAP评分榜','上版8＋2优先席位','本版EMA9评分榜')
metricrows=''
for symbol in ('NASDAQ:NVDA','NASDAQ:NFLX'):
 o=s['observers'][symbol]['window'];metricrows+=f'<tr><th>{symbol.split(":")[-1]}</th>'+''.join(f'<td>{o[k]["covered"]}/30</td>' for k in keys)+'</tr>'
windowrows=''
for fr in s['window']:
 n=fr['stocks']['NASDAQ:NVDA'];f=fr['stocks']['NASDAQ:NFLX'];windowrows+='<tr>'+''.join(f'<td>{html.escape(str(x))}</td>' for x in (clock(fr['bar_time']),clock(fr['confirmed_at']),n['old_rank'],n['v1_rank'] or '出榜',n['v2_rank'],f['old_rank'],f['v2_rank']))+'</tr>'
poolrows=''.join('<tr><th>'+r['symbol'].split(':')[-1]+'</th>'+''.join(f'<td>{r["full"][k]["covered"]}</td>' for k in keys)+f'<td>{r["full"]["v2"]["covered"]-r["full"]["old"]["covered"]:+}</td></tr>' for r in pool)
data=[]
for fr in frames:
 lists={k:[{'s':r['symbol'].split(':')[-1],'d':r['direction_sign'],'score':round(r['score'],2)} for r in fr[k]] for k in keys}
 diagnostic={}
 for symbol in ('NASDAQ:NVDA','NASDAQ:NFLX'):
  r=next((r for r in fr['v2_all'] if r['symbol']==symbol),None)
  diagnostic[symbol.split(':')[-1]]=None if not r else {'rank':r['rank'],'score':round(r['score'],2),'points':{k:round(v,2) for k,v in r['points'].items()},'slope':round(r['slope3_atr'],4),'same':round(r['classification6']*100,1),'bias':round(r['bias_atr'],3),'known':clock(r['ema9_known_at'])}
 data.append({'time':clock(fr['as_of']),'bar':clock(fr['bar_time']),**lists,'diagnostic':diagnostic})
embed=lambda n:'data:image/png;base64,'+base64.b64encode((HERE/n).read_bytes()).decode()
page=r'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>五分钟EMA9评分回放 v2</title><style>*{box-sizing:border-box}body{margin:0;background:#f2f5fb;color:#182940;font:15px/1.65 system-ui,-apple-system,"PingFang SC",sans-serif}main{max-width:1320px;margin:auto;padding:28px 24px}h1{font-size:29px;line-height:1.35;margin-bottom:8px}h2{font-size:21px;margin:5px 0 10px}h3{font-size:16px}.muted{font-size:13px;color:#65758c}.lead{font-size:18px;color:#194da0}.card{background:white;border:1px solid #dbe4f1;border-radius:12px;padding:20px 24px;margin:18px 0}.note{background:#fffaf0;border-left:5px solid #d69b2e}.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}.metric{background:white;border:1px solid #dbe4f1;border-radius:10px;padding:15px}.metric strong{display:block;font-size:25px;color:#1d4ed8}.metric span{font-size:12px;color:#65758c}table{border-collapse:collapse;width:100%;font-size:14px}th,td{padding:7px 10px;border-bottom:1px solid #e5ebf4;text-align:left}thead{background:#edf3fc}.scroll{max-height:480px;overflow:auto}.three{display:grid;grid-template-columns:repeat(3,1fr);gap:16px}.two{display:grid;grid-template-columns:1fr 1fr;gap:16px}.diagnostic{background:#f5f8ff;padding:12px;border-radius:7px;font-size:13px;white-space:pre-line}.list{padding:0;list-style:none;counter-reset:r}.list li{display:flex;align-items:center;gap:10px;border-bottom:1px solid #e9edf5;padding:7px 9px}.list li:before{counter-increment:r;content:counter(r);width:18px;font-size:12px;color:#65758c}.list b{flex:1}.nvda{background:#eaf2ff;border-left:3px solid #2563eb}.nflx{background:#f5eefe;border-left:3px solid #9333ea}.long{color:#15803d}.short{color:#b91c1c}.tools{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.tools input{flex:1;min-width:180px}button,select{padding:6px 10px;border:1px solid #c5d2e4;border-radius:6px;background:white}img{width:100%;height:auto}a{color:#1d4ed8}code{background:#edf2fa;padding:1px 5px;border-radius:3px}@media(max-width:850px){.three{grid-template-columns:1fr}.metrics{grid-template-columns:1fr 1fr}main{padding:15px}.two{grid-template-columns:1fr}}</style><main>
<h1>五分钟EMA9加入候选评分：固定权重回放</h1><p class="muted">2026-11-20 ET · 44只股票，同一份冻结数据，353个收盘批次至15:23；缓存最新15:24有4路尚未齐备，因此统一止于15:23。</p><p class="lead">NVDA与NFLX的短期强弱区分明显改善，但没有获得全段第一；本版覆盖27/30，上版8＋2是28/30。两个方案的贡献需要分别看。</p>
<div class="metrics"><div class="metric"><span>NVDA前十覆盖，旧→本版</span><strong>11/30 → 27/30</strong><span>36.7% → 90.0%</span></div><div class="metric"><span>NVDA本版第一 / 前三</span><strong>2 / 4 个快照</strong><span>第一：14:32、14:33确认</span></div><div class="metric"><span>NVDA领先NFLX</span><strong>29 / 30</strong><span>另一分钟是14:09</span></div><div class="metric"><span>全池新加入榜单次数</span><strong>809 → 408</strong><span>减少49.6%，不代表收益改善</span></div></div>
<section class="card"><h2>本轮固定公式</h2><p><code>总分 = 40%旧VWAP结构分 + 40%EMA9斜率分 + 20%分类分</code></p><p>方向沿用当时有效VWAP趋势段。斜率为<code>(EMA9当前−3根前EMA9)/(3×当前五分钟ATR)</code>；先乘候选方向，逆向斜率计0，同向用<code>100u/(u+0.1)</code>映射到0—100。分类分是最近6根五分钟收盘价位于各自当根EMA9同侧的比例；等于EMA9不算成功。EMA9和分类沿用24小时五分钟数据，不在09:30重置。</p><p>乖离仅展示：<code>(close−EMA9)/ATR</code>与百分比，权重为0，也不参与并列排序。最近20根分类比例和连续同侧根数同样只展示。五分钟数值仅收盘后使用，两次收盘之间保持上一确认值；榜单每一分钟重评。</p><p class="muted">本版是统一强度评分实验，不预留两格突发席位。上版8＋2原样并列作对照；它的第1、2席是展示优先级，不等同于统一评分第一、第二。TV十分钟固定席位与持仓置顶没有放进本次评分比较。</p></section>
<section class="card"><h2>14:08—14:38：排名轨迹</h2><p>统计的是开盘14:08至14:37的30根一分钟K线，决策时刻14:09至14:38。所有图表时间均为收盘确认时刻，未把14:10确认倒写为14:05就知道。</p><img src="RANK_CHART" alt="NVDA与NFLX的新旧排名轨迹"><table><thead><tr><th>前十覆盖快照数</th><th>旧VWAP榜</th><th>上版8＋2</th><th>本版EMA9评分榜</th></tr></thead><tbody>METRIC_ROWS</tbody></table><p>NVDA三种方案首次进入本窗口前十均为14:10。本版连续最长15个快照，14:24—14:38；窗口内14:09、14:16、14:23不在前十。按用户目标，这不是要求30/30永久留榜的考核，主要看是否及时提供参与窗口。</p></section>
<section class="card"><h2>分数拆解：为什么NFLX被降权，NVDA仍未持续第一</h2><img src="SCORE_CHART" alt="NVDA与NFLX分数拆解"><p>14:15时，NVDA斜率项获得29.89/40分，NFLX为0；分类项分别13.33/20与10/20，总分分别73.90和41.61，对应第9和第34。14:20时NFLX的EMA9三根平均斜率仍向上，与其VWAP空头段相反，所以该项继续为0。</p><p>NVDA的最近6根分类在14:20前仍只有4/6，包含突发行情之前的K线；其旧VWAP整段历史扣分也仍占40%。同时斜率映射在很强时趋近满分，压缩了强股票之间的差异。因此它得到明显提升，却没有被人为固定到第一。14:15的第一是ADBE（86.61分），其中分类20/20、VWAP34.78/40、斜率31.83/40。</p></section>
<section class="card"><h2>逐分钟对比三种候选名单</h2><p class="muted">离线页面，无行情订阅、无交易接口。分数名次、上版固定优先席位分别标识。</p><div class="tools"><button id="prev">上一分钟</button><input id="minute" type="range" min="0" max="MAX" value="INDEX"><input id="clock" type="time" min="09:31" max="15:23" step="60" aria-label="收盘确认时间"><button id="next">下一分钟</button></div><p id="stamp"></p><div class="three"><div><h3>旧VWAP评分榜</h3><ol class="list" id="old"></ol></div><div><h3>上版8＋2优先席位</h3><ol class="list" id="v1"></ol></div><div><h3>本版EMA9评分榜</h3><ol class="list" id="v2"></ol></div></div><div class="two"><pre class="diagnostic" id="nvda"></pre><pre class="diagnostic" id="nflx"></pre></div></section>
<section class="card note"><h2>本轮结论与边界</h2><p>加入EMA9斜率与同侧分类能区分正在推动的NVDA和当时来回穿越EMA9的NFLX；相较旧榜，NVDA覆盖从11提高到27，NFLX从8降到1。相较上版8＋2，本版没有更早发现NVDA，覆盖少1个快照，也失去了突发席位带来的优先展示。这是一次固定权重实验，不能直接宣布替代上版。</p><p>14:31本版NVDA第2，上版出榜；后续注意力转移应独立评价，已经参与的仓位不由候选榜退出事件处理。本报告没有模拟订单、止盈或收益，也没有读取持仓。</p><p>后续研究可以检验“推动后分段分类”与保留突发通道的组合，减少启动前历史的稀释。本轮不再调整权重、窗口或阈值来追求NVDA第一；所有公式在看本版结果前已固定。</p></section>
<section class="card"><h2>整个股票池与完整明细</h2><p>353个确认批次中，旧榜新成员加入809次，上版772次，本版408次；候选成员变化批次分别344、340、253（共352次过渡）。目标半小时加入次数分别77、64、46。减少换榜部分来自五分钟确认特征的缓慢更新，不能据此认定筛选质量或盈利更高。</p><p>NVDA全样本前十覆盖：旧74、上版86、本版106；NFLX：旧178、上版189、本版157。NFLX其他时段可以有独立趋势，本版没有一概排除它。</p><details><summary>展开44只股票的全部时段覆盖</summary><div class="scroll"><table><thead><tr><th>股票</th><th>旧榜</th><th>上版8＋2</th><th>本版EMA9</th><th>本版−旧榜</th></tr></thead><tbody>POOL_ROWS</tbody></table></div></details><details><summary>展开目标半小时每分钟名次</summary><div class="scroll"><table><thead><tr><th>K线开盘</th><th>确认</th><th>NVDA旧</th><th>NVDA上版席位</th><th>NVDA本版</th><th>NFLX旧</th><th>NFLX本版</th></tr></thead><tbody>WINDOW_ROWS</tbody></table></div></details></section>
<section class="card"><h2>可复现性与时间语义</h2><p>只读冻结本地一分钟感知缓存及每股160根五分钟OHLC/既有Pine对齐ATR。53路一分钟中9路指数/ETF只作参考，44只股票竞争；WTI不参与该榜单。NYSE:SNOW、NASDAQ:APP的已知分钟缺口沿用现有逐时排除规则，不提前过滤。每根历史close与它当时的EMA9比较，没有用当前EMA回头分类。</p><p>353批旧评分与冻结生产函数逐批一致。10:30、14:08、14:10、14:38的截断回放与未来数据破坏测试通过；同根分类、相等处理、多空镜像、逆向斜率、乖离不计分和不破并列、五分钟确认边界测试通过。源文件、公式与脚本保留SHA256。处理的是最终缓存历史值，不能还原真实消息延迟与历史修订；这是截至15:23的部分交易日，不冒充收盘全日。</p><p><a href="method.json">固定公式</a> · <a href="verification.json">验证结果</a> · <a href="minute-top10.csv">353分钟三榜CSV</a> · <a href="nvda-nflx-window.csv">NVDA/NFLX半小时CSV</a> · <a href="score-attribution.csv">全部逐股分数拆解</a> · <a href="minute-rankings.jsonl">Agent可读回放数据</a> · <a href="source-manifest.json">源数据清单</a></p><p><b>只新增独立研究目录，未修改实盘评分、执行模型、下单过滤或运行配置。</b></p></section></main>
<script>const frames=DATA;const input=document.querySelector('#minute'),select=document.querySelector('#clock');function render(i){i=Math.max(0,Math.min(frames.length-1,Number(i)));input.value=i;const f=frames[i];select.value=f.time;document.querySelector('#stamp').textContent='收盘确认 '+f.time+' ET · 最新一分钟K线开盘 '+f.bar;for(const key of ['old','v1','v2']){const list=document.querySelector('#'+key);list.replaceChildren();for(const r of f[key]){const li=document.createElement('li'),b=document.createElement('b'),d=document.createElement('span'),v=document.createElement('small');b.textContent=r.s;d.textContent=r.d===1?'多':'空';d.className=r.d===1?'long':'short';v.textContent=r.score.toFixed(1);if(r.s==='NVDA')li.className='nvda';if(r.s==='NFLX')li.className='nflx';li.append(b,d,v);list.append(li);}}for(const stock of ['NVDA','NFLX']){const q=f.diagnostic[stock];document.querySelector('#'+stock.toLowerCase()).textContent=q?stock+' · 全池第'+q.rank+' · '+q.score+'分\n结构 '+q.points.vwap+' + EMA9斜率 '+q.points.slope+' + 分类 '+q.points.classification+'\n斜率 '+q.slope+' ATR/根 · 同侧 '+q.same+'%\n乖离 '+q.bias+' ATR（不计分）\nEMA9确认 '+q.known:stock+'：无有效确认趋势数据';}}input.oninput=()=>render(input.value);select.onchange=()=>render(frames.findIndex(f=>f.time===select.value));document.querySelector('#prev').onclick=()=>render(Number(input.value)-1);document.querySelector('#next').onclick=()=>render(Number(input.value)+1);render(input.value);</script></html>'''
replace={'RANK_CHART':embed('nvda-nflx-ranks.png'),'SCORE_CHART':embed('score-attribution.png'),'METRIC_ROWS':metricrows,'POOL_ROWS':poolrows,'WINDOW_ROWS':windowrows,'MAX':str(len(data)-1),'INDEX':str(next(i for i,f in enumerate(data) if f['time']=='14:15')),'DATA':json.dumps(data,separators=(',',':'))}
page=re.sub(r'(?:RANK_CHART|SCORE_CHART|METRIC_ROWS|POOL_ROWS|WINDOW_ROWS|MAX|INDEX|DATA)',lambda m:replace[m[0]],page)
(HERE/'report.html').write_text(page)
print(json.dumps({'report_bytes':len(page),'minute_batches':len(frames),'until':clock(s['until'])},ensure_ascii=False))
