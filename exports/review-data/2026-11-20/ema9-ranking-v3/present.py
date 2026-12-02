from pathlib import Path
import os,json,csv,base64
from datetime import datetime
from zoneinfo import ZoneInfo
os.environ.setdefault('MPLCONFIGDIR','/private/tmp/autotrade-ema9-v3-mpl')
os.environ.setdefault('XDG_CACHE_HOME','/private/tmp/autotrade-ema9-v3-fonts')
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as md
P=Path(__file__).resolve().parent;ET=ZoneInfo('America/New_York');s=json.loads((P/'summary.json').read_text());pool=json.loads((P/'all-pool-summary.json').read_text())
clock=lambda t:datetime.fromtimestamp(t,ET).strftime('%H:%M') if t else '—';dt=lambda t:datetime.fromtimestamp(t,ET)
frames=[json.loads(x) for x in (P/'minute-rankings.jsonl').read_text().splitlines()]
epoch=lambda x:int(datetime.fromisoformat(s['day']+'T'+x).replace(tzinfo=ET).timestamp())
view=[r for r in frames if epoch('14:05')<=r['as_of']<=epoch('14:40')]
plt.rcParams.update({'font.size':10,'axes.grid':True,'grid.alpha':.16,'axes.spines.top':False,'axes.spines.right':False})
fig,(a,b)=plt.subplots(2,1,figsize=(12.8,7.5),sharex=True,layout='constrained');x=[dt(r['as_of']) for r in view]
for key,color,label in [('old_all','#94a3b8','Original VWAP score'),('v2_all','#d97706','v2: six 5m closes'),('v3_all','#2563eb','v3: fifteen 1m closes')]:
 a.step(x,[next((p['rank'] for p in r[key] if p['symbol']=='NASDAQ:NVDA'),45) for r in view],where='post',color=color,lw=2,label=label)
a.axhspan(.5,10.5,color='#dcfce7',alpha=.6);a.set_ylim(26,0);a.set_yticks([1,3,5,10,15,20,25]);a.set_ylabel('NVDA score rank');a.legend(loc='lower left');a.set_title('NVDA | top-3 coverage: 4/30 -> 12/30 | first #1: 14:32 -> 14:20 ET',loc='left',fontweight='bold')
for symbol,color in [('NASDAQ:NVDA','#2563eb'),('NASDAQ:NFLX','#9333ea')]:
 for key,field,style in [('v2_all','classification6','--'),('v3_all','classification15m','-')]:
  vals=[next((p[field]*100 for p in r[key] if p['symbol']==symbol),float('nan')) for r in view]
  b.step(x,vals,where='post',color=color,ls=style,lw=1.8,label=symbol.split(':')[-1]+' '+('six5m' if key=='v2_all' else '15min1m'))
b.set_ylim(-3,104);b.set_ylabel('Same-side classification (%)');b.legend(loc='lower right',ncol=2,fontsize=9);b.set_xlabel('Confirmed time ET | each 1m close uses its then-confirmed 5m EMA9')
b.xaxis.set_major_formatter(md.DateFormatter('%H:%M',tz=ET));b.xaxis.set_major_locator(md.MinuteLocator(byminute=range(0,60,5)));b.set_xlim(dt(epoch('14:05')),dt(epoch('14:40')))
for ax in (a,b):ax.axvspan(dt(epoch('14:08')),dt(epoch('14:38')),color='#60a5fa',alpha=.06)
fig.suptitle('Only classification window changed | weights unchanged 40 / 40 / 20',fontsize=14,fontweight='bold');fig.savefig(P/'classification-window-comparison.png',dpi=150);plt.close(fig)
with (P/'window-comparison.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.writer(f);w.writerow(['bar_open_et','confirmed_et','symbol','old_rank','v2_rank','v3_rank','six5m_rate','fifteen1m_rate','n','v2_score','v3_score'])
 for r in s['window']:
  for sym,v in r['stocks'].items():w.writerow([clock(r['bar_time']),clock(r['confirmed_at']),sym,*[v[k] for k in ['old_rank','v2_rank','v3_rank','classification6','classification15m','n','v2_score','v3_score']]])
rows=''
for r in s['window']:
 n=r['stocks']['NASDAQ:NVDA'];f=r['stocks']['NASDAQ:NFLX'];rows+='<tr>'+''.join(f'<td>{v}</td>' for v in [clock(r['bar_time']),clock(r['confirmed_at']),n['v2_rank'],n['v3_rank'],f['v2_rank'],f['v3_rank'],f'{n["classification15m"]:.0%}',f'{f["classification15m"]:.0%}'])+'</tr>'
page='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>15分钟一分钟分类 · v3回放与正式代码核对</title><style>body{margin:0;background:#f3f6fc;color:#17263c;font:15px/1.7 system-ui,-apple-system,"PingFang SC",sans-serif}main{max-width:1160px;margin:auto;padding:28px}section{background:white;border:1px solid #dce5f2;border-radius:12px;padding:20px 24px;margin:18px 0}h1{font-size:28px;line-height:1.3}h2{font-size:20px}table{border-collapse:collapse;width:100%;font-size:14px}th,td{padding:7px 10px;border-bottom:1px solid #e7edf6;text-align:left}th{background:#eef3fb}.scroll{max-height:480px;overflow:auto}img{width:100%;height:auto}a{color:#1d4ed8}.note{color:#65748a}code{background:#edf3fc;padding:1px 5px}</style><main><h1>分类窗口改为最近15分钟的一分钟K线</h1><p class="note">2026-11-20美东 · 同一冻结股票池44只股票、353个确认批次，截至15:23。v2为最近6根五分钟分类，v3为最近15分钟一分钟分类。</p><section><h2>规则与时间对齐</h2><p>权重保持VWAP结构40%、五分钟EMA9最近3根归一化平均斜率40%、同侧分类20%。乖离仅作位置参考，不计分、不打破并列。</p><p>在每次一分钟收盘时，回看最近15个时钟分钟的已收盘一分钟K线。每根close只与该分钟收盘当时已经确认的五分钟EMA9比较：多头在其上方、空头在其下方计同侧，相等不计。不能用现在的EMA9回头分类，也没有改算一分钟EMA9。</p><p>开盘不足15分钟时，按当日已有n根统计并明确记录n/15；不从昨日或夜间补分钟。正常满窗必须连续15根，缺一分钟或对应EMA9则等待数据，不插值。</p></section><section><h2>目标半小时结果</h2><table><tr><th>NVDA指标</th><th>v2 六根五分钟</th><th>v3 十五根一分钟</th></tr><tr><td>前十覆盖</td><td>27/30</td><td>26/30</td></tr><tr><td>前三覆盖</td><td>4/30</td><td>12/30</td></tr><tr><td>第一覆盖</td><td>2/30</td><td>3/30</td></tr><tr><td>首次第一（确认时刻）</td><td>14:32</td><td>14:20</td></tr><tr><td>最长连续前十快照</td><td>15</td><td>21</td></tr></table><p>NVDA三种评分首次入榜仍为14:10。本轮未提前首次发现，但更早推到前排。NFLX前十覆盖维持1/30；NVDA在29/30个快照领先NFLX。</p><p>前十覆盖少1个快照，不能描述为全面改善。14:15 NVDA得分从73.90升到75.23，名次却由9降至13，因为其他候选也获得了更高的新分类分；横截面排名必须相对整个股票池比较。14:20 NVDA分类达到15/15，排名由6升至1。</p><img src="CHART" alt="15分钟分类窗口对比图"></section><section><h2>逐分钟名次与分类比例</h2><p>统计K线开盘14:08—14:37，确认时刻14:09—14:38；表中的名次是全池评分名次，超过10表示未入前十。</p><div class="scroll"><table><tr><th>K线开盘</th><th>确认</th><th>NVDA旧窗口</th><th>NVDA新窗口</th><th>NFLX旧窗口</th><th>NFLX新窗口</th><th>NVDA分类</th><th>NFLX分类</th></tr>ROWS</table></div></section><section><h2>正式代码验证</h2><p>正式计算模块已实现相同公式：<code>service/rhythm_score.js</code>；复用现有数据订阅和PineTS确认ATR。正式结果与独立研究版在353个批次、3520条前十记录中排名相同，斜率误差为0，分数最大浮点误差约1.42×10⁻¹⁴。</p><p>五分钟指标迟到时先等待评分批次；旧仓管理继续独立运行。新增强度名次显示与分数拆解，固定图表席位仍按原规则排列。该截图和回放使用历史缓存，不代表已经重启或在实盘提交订单。</p><p>截断与未来数据破坏检查、每分钟历史EMA对齐、五分钟边界、相等、多空镜像、缺分钟、启动部分样本、乖离零计分等检查通过。缓存来自历史最终值，不还原当时消息延迟。</p><p><a href="method.json">固定规则</a> · <a href="verification.json">研究验证</a> · <a href="production-parity.json">正式代码逐分钟核对</a> · <a href="classification-evidence.json">每分钟分类依据</a> · <a href="window-comparison.csv">NVDA/NFLX逐分钟CSV</a> · <a href="all-pool-summary.json">全池覆盖</a> · <a href="minute-rankings.jsonl">完整回放数据</a></p></section></main></html>'''
chart='data:image/png;base64,'+base64.b64encode((P/'classification-window-comparison.png').read_bytes()).decode();page=page.replace('ROWS',rows).replace('CHART',chart);(P/'report.html').write_text(page);print('v3 artifacts saved')
