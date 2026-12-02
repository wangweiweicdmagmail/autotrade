"""Static plots/report for the fixed event replay; no ranking parameter changes."""
import html
import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

os.environ.setdefault('MPLCONFIGDIR','/private/tmp/autotrade-event-matplotlib')
os.environ.setdefault('XDG_CACHE_HOME','/private/tmp/autotrade-event-cache')
import matplotlib
matplotlib.use('Agg')
from matplotlib import pyplot as plt,dates as mdates,font_manager

HERE=Path(__file__).resolve().parent
S=json.loads((HERE/'summary.json').read_text())
E=json.loads((HERE/'all-pool-evaluation.json').read_text())
NEW=[json.loads(l) for l in (HERE/'minute-rankings.jsonl').read_text().splitlines()]
OLD=[json.loads(l) for l in (HERE.parent/'causal-replay/minute-rankings.jsonl').read_text().splitlines()]
ET=ZoneInfo('America/New_York')
SYMBOLS=list(S['comparison'])
COLORS=['#168b6d','#8f65ad','#c84e61','#3d73b2']


def at(hm):return datetime.fromisoformat('2026-11-18T'+hm).replace(tzinfo=ET)
def dt(t):return datetime.fromtimestamp(t,ET)
def first(c):return c['first']['entered_at'] if c['first'] else '—'
def longest(c):return c['longest']['duration_minutes'] if c['longest'] else 0


def setup():
    f='/System/Library/Fonts/Supplemental/Arial Unicode.ttf'
    font_manager.fontManager.addfont(f)
    plt.rcParams.update({'font.family':font_manager.FontProperties(fname=f).get_name(),'font.size':10,'axes.unicode_minus':False,'axes.spines.top':False,'axes.spines.right':False})


def membership_plot():
    fig,axes=plt.subplots(4,1,figsize=(16,11),sharex=True)
    left,right=at('09:30'),at('16:00')
    for symbol,color,ax in zip(SYMBOLS,COLORS,axes):
        c=S['comparison'][symbol]
        series=[('旧前6',c['old_common'],'#a4adb9'),('新前6',c['new_full_day'],color),('新前10',c['top10']['new_full_day'],color)]
        for y,(label,data,shade) in zip([2,1,0],series):
            ax.broken_barh([(mdates.date2num(left),mdates.date2num(right)-mdates.date2num(left))],(y-.25,.5),facecolors='#f0f2f6')
            for run in data['spans']:
                start,stop=mdates.date2num(at(run['entered_at'])),mdates.date2num(at(run['observed_until']))
                if stop>start:ax.broken_barh([(start,stop-start)],(y-.25,.5),facecolors=shade,alpha=.8 if y else .5)
        ax.set_yticks([2,1,0],['旧前6','新前6','新前10'])
        ax.set_ylim(-.6,2.6)
        ax.axvline(at('09:47'),ls='--',color='#a8adb5',lw=.8)
        ax.grid(axis='x',alpha=.13)
        ax.set_title(f"{symbol.split(':')[-1]} {'多头' if c['reference_direction']=='long' else '空头'}  |  共同时间窗在榜：旧前6 {c['old_common']['total_minutes']}分 → 新前6 {c['new_common']['total_minutes']}分 / 新前10 {c['top10']['new_common']['total_minutes']}分",loc='left',fontweight='bold',fontsize=12,pad=8)
        ax.tick_params(axis='x',labelbottom=True)
        ax.xaxis.set_major_locator(mdates.MinuteLocator(byminute=[0,30],tz=ET))
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M',tz=ET))
        ax.set_xlim(left,right)
    fig.suptitle('2026-11-18｜从突破开始评分：四只观察股的新旧留榜对照',fontsize=18,fontweight='bold',y=.99)
    fig.text(.5,.952,'彩色=对应方向处于候选榜；空白不等于趋势失效，也可能只是被其他候选挤出。虚线为旧算法首次排名09:47。',ha='center',fontsize=11,color='#51647b')
    axes[-1].set_xlabel('美东时间 · 排名可知时刻（10:00仅用已收盘到09:59开盘的分钟线）')
    fig.text(.5,.015,'四只仅作观察，不是指定赢家。评分未按它们调参；16:00只统计到收盘。新旧覆盖分钟数均取09:47–16:00。',ha='center',fontsize=10,color='#5e6c7b')
    fig.tight_layout(rect=(0,.04,1,.94),h_pad=1.5)
    fig.savefig(HERE/'membership-comparison.png',dpi=150,facecolor='white')
    plt.close(fig)


def rank_plot():
    fig,axes=plt.subplots(4,1,figsize=(16,12),sharex=True)
    for symbol,color,ax in zip(SYMBOLS,COLORS,axes):
        direction=S['comparison'][symbol]['reference_direction']
        for snapshots,shade,label,style in [(OLD,'#929daa','旧算法','--'),(NEW,color,'事件分段算法','-')]:
            vals=[]
            for s in snapshots:
                r=next((r for r in s['ranks'] if r['symbol']==symbol and r['metrics']['direction']==direction),None)
                vals.append(min(20,r['rank']) if r else float('nan'))
            ax.step([dt(s['as_of']) for s in snapshots],vals,where='post',color=shade,ls=style,lw=1.5,label=label)
        ax.axhspan(.5,6.5,color='#daf0e3',alpha=.7)
        ax.axhspan(6.5,10.5,color='#f7edcf',alpha=.6)
        ax.axhline(6.5,color='#6daa84',ls=':',lw=.8)
        ax.axhline(10.5,color='#c9ac5d',ls=':',lw=.8)
        ax.set_ylim(20.5,.5)
        ax.set_yticks([1,3,6,10,15,20],['1','3','6','10','15','≥20'])
        ax.set_ylabel(symbol.split(':')[-1]+' 排名')
        ax.grid(alpha=.12)
        ax.legend(loc='lower right',fontsize=9)
        ax.tick_params(axis='x',labelbottom=True)
        ax.xaxis.set_major_locator(mdates.MinuteLocator(byminute=[0,30],tz=ET))
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M',tz=ET))
        ax.set_xlim(at('09:30'),at('16:00'))
    fig.suptitle('逐分钟排名对照｜同一股票池、同一已收盘数据',fontsize=18,fontweight='bold',y=.99)
    fig.text(.5,.953,'绿色区域=前6；浅黄色=第7–10。新算法曲线断开表示该方向没有有效趋势段/数据不可用；≥20只在图中合并。',ha='center',fontsize=11,color='#51647b')
    axes[-1].set_xlabel('美东时间 · 排名可知时刻')
    fig.tight_layout(rect=(0,.035,1,.935),h_pad=1.4)
    fig.savefig(HERE/'rank-comparison.png',dpi=150,facecolor='white')
    fig.savefig(HERE/'rank-comparison.svg',facecolor='white')
    plt.close(fig)


def all_pool_plot():
    fig,(ax,bx)=plt.subplots(1,2,figsize=(15,5.8),gridspec_kw={'width_ratios':[1.25,1]})
    count=E['positive_event_count']
    methods=[('old','6','旧前6','#a7b0bc'),('new','6','新前6','#2f87ba'),('old','10','旧前10','#c3c9d0'),('new','10','新前10','#16936f')]
    for j,(algo,k,label,color) in enumerate(methods):
        r=E['recall'][algo][k]
        x=[i+(j-1.5)*.19 for i in range(3)]
        values=[r[f'captured_by_{m}m'] for m in [3,5,10]]
        ax.bar(x,[100*v/count for v in values],width=.18,color=color,label=label)
        for xx,v in zip(x,values):ax.text(xx,100*v/count+1.5,str(v)+'/'+str(count),ha='center',fontsize=9)
    ax.set_xticks([0,1,2],['突破后3分钟内','5分钟内','10分钟内'])
    ax.set_ylim(0,115)
    ax.set_ylabel('符合后续延续标准的新突破段捕获率 (%)')
    ax.set_title('新发生突破段的发现速度',loc='left',fontweight='bold')
    ax.legend(ncol=2,fontsize=9,loc='upper left')
    ax.grid(axis='y',alpha=.15)
    obs=E['opportunity_recall']
    labels=[];vals=[];colors=[]
    for algo,k,label,color in methods:
        labels.append(label);vals.append(obs['hits'][algo][k]/obs['qualified_stock_time_observations']*100);colors.append(color)
    bx.bar(labels,vals,color=colors,width=.6)
    for i,v in enumerate(vals):bx.text(i,v+1.2,f'{v:.1f}%',ha='center')
    bx.set_ylim(0,110)
    bx.set_ylabel('后续继续推进的股票×时刻覆盖率 (%)')
    bx.set_title(f"包含成熟趋势的截面覆盖（{obs['qualified_stock_time_observations']}个观察）",loc='left',fontweight='bold')
    bx.grid(axis='y',alpha=.15)
    fig.suptitle('2026-11-18｜全股票池：突破发现与持续推进覆盖',fontsize=17,fontweight='bold',y=.995)
    fig.text(.5,.04,'后续标准：10分钟不越VWAP、至少80%收盘点在外轨、EMA3同向推进≥0.5个起始σ。未来只用于验收，不参与排名。',ha='center',fontsize=10,color='#536176')
    fig.text(.5,.01,'左：27段新突破/23只股票，不含开盘初始化；右：每5分钟检查全体有效趋势段，观察有重叠，均不代表交易胜率。',ha='center',fontsize=10,color='#536176')
    fig.tight_layout(rect=(0,.09,1,.94))
    fig.savefig(HERE/'all-pool-comparison.png',dpi=160,facecolor='white')
    plt.close(fig)


def report():
    rows='';spans=''
    for symbol,c in S['comparison'].items():
        t=c['top10']
        rows+=f"<tr><td>{symbol} {'多' if c['reference_direction']=='long' else '空'}</td><td>{first(c['old_common'])}</td><td>{first(c['new_full_day'])}</td><td>{first(t['new_full_day'])}</td><td>{c['old_common']['total_minutes']}</td><td>{c['new_common']['total_minutes']}</td><td>{t['new_common']['total_minutes']}</td><td>{longest(t['new_full_day'])}</td></tr>"
        for limit,data in [(6,c['new_full_day']),(10,t['new_full_day'])]:
            for r in data['spans']:
                spans+=f"<tr><td>{symbol}</td><td>{limit}</td><td>{r['entered_at']}</td><td>{r['observed_until']}</td><td>{r['duration_minutes']}</td><td>{r['episode_id']}</td><td>{'收盘仍在榜' if r['right_censored'] else '首次离榜时刻为右端'}</td></tr>"
    recalls=''
    follows=''
    for algo,name in [('old','旧'),('new','新')]:
        for k in ['6','10']:
            r=E['recall'][algo][k]
            recalls+=f"<tr><td>{name}前{k}</td><td>{r['captured_by_3m']}/{r['positive_events']}</td><td>{r['captured_by_5m']}/{r['positive_events']}</td><td>{r['captured_by_10m']}/{r['positive_events']}</td><td>{r['median_captured_delay_minutes'] if r['median_captured_delay_minutes'] is not None else '—'}</td></tr>"
            f=E['candidate_followthrough'][algo][k]
            follows+=f"<tr><td>{name}前{k}</td><td>{f['known_outcomes']}</td><td>{f['unknown_due_to_data']}</td><td>{f['no_vwap_cross_fraction']:.1%}</td><td>{f['advance_ge_half_sigma_fraction']:.1%}</td><td>{f['both_fraction']:.1%}</td></tr>"
    minute_rows=''
    for s in NEW:
        cells=[]
        for r in s['ranks'][:10]:
            m=r['metrics']
            cells.append(f"{r['rank']}. {html.escape(r['symbol'].split(':')[-1])}{'多' if m['direction']=='long' else '空'} {r['score']:.1f}")
        minute_rows+=f"<tr><td>{s['known_at_et']}</td><td>{s['last_closed_bar_open_et']}</td><td>{'； '.join(cells)}</td><td>{s['eligible_count']}</td></tr>"
    p=S['panw_0952_episode']
    pen=''.join(f"<tr><td>{r['at']}</td><td>{r['rank']}</td><td>{r['score']:.1f}</td><td>{r['age_points']}</td><td>{r['outside']:.1%}</td></tr>" for r in p['snapshots'])
    stability=''
    for algo,name in [('old','旧'),('new','新')]:
        for k in ['6','10']:
            b=E['board_stability'][algo][k]
            stability+=f"<tr><td>{name}前{k}</td><td>{b['new_candidate_entries_after_initial_board']}</td><td>{b['entries_per_hour']:.1f}</td><td>{b['median_continuous_membership_minutes_including_close_censoring']}</td></tr>"
    latest=''
    for r in NEW[-1]['ranks'][:10]:
        m=r['metrics']
        latest+=f"<tr><td>{r['rank']}</td><td>{r['symbol']}</td><td>{'多' if m['direction']=='long' else '空'}</td><td>{r['score']:.1f}</td><td>{m['breakout_known_at_et']}</td><td>{m['age_points']}</td><td>{m['outer_fraction']:.1%}</td><td>{m['z']:+.2f}</td><td>{m['phase']}</td></tr>"
    doc=f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>突破事件回放：前六/前十候选</title><style>body{{max-width:1550px;padding:0 25px;margin:32px auto;background:#f3f6fb;color:#23354b;font:16px/1.75 system-ui}}section{{background:white;padding:24px;margin:20px 0;border-radius:14px}}h1,h2{{color:#173653}}img{{width:100%}}table{{border-collapse:collapse;width:100%;font-size:14px}}th,td{{padding:8px;border-bottom:1px solid #e0e7f0;text-align:left}}thead{{background:#edf2f8}}.scroll{{overflow:auto}}summary{{cursor:pointer;font-weight:bold}}code{{background:#edf2f8;padding:2px 5px}}.note{{border-left:4px solid #d7a83e;padding-left:15px}}</style>
    <h1>2026年11月18日：从突破开始评分，越过VWAP结束本段</h1><p>每分钟只使用已收盘K线。输出前六、前十两种观察榜，人工决定交易对象。本次只新增独立研究文件，没有网络、券商或实盘状态操作。</p>
    <section><h2>本轮结果如何理解</h2><p><b>在本日样本上，新发生突破段的发现明显更及时；固定评分的持续留榜能力仍不足。</b>四只观察股不是指定赢家，不以它们必须长驻作为唯一验收。全池另用后续走势检验发现能力，所有未来标签只用于回放结束后的评价。</p><p class="note">事件分段规则与评分函数是两件事。本次分段严格按用户确认的规则执行；评分权重是预先固定的一种研究实现，并不是这些规则唯一允许的评分。没有为了四只股票的结果反复调权重。此前已用同一天提出思路，因此这些结果属于开发样本验证，不能当作样本外证明或交易胜率。</p></section>
    <section><h2>全股票池的发现能力</h2><p>共同窗口09:47–15:50内，共{E['observed_breakout_events_evaluated']}次可观察的外轨突破接受后续10分钟检验，其中{E['unknown_event_outcomes']}次因缺数据无法判定；{E['positive_event_count']}段、涉及{E['unique_positive_stocks']}只股票，满足：不越过VWAP、至少80%的11个收盘点在同向外轨、EMA3同向净推进至少0.5个突破时σ。首次轨道就绪时已在外轨的初始化段不纳入“新发生突破”表；因此它不能替代对开盘已形成趋势的评价。</p><table><thead><tr><th>榜单</th><th>3分钟内捕获</th><th>5分钟内捕获</th><th>10分钟内捕获</th><th>捕获段的延迟中位数</th></tr></thead><tbody>{recalls}</tbody></table><img src="all-pool-comparison.png" alt="全池捕获与机会截面覆盖"><p>右图另外覆盖正在延续的成熟趋势：每5分钟，对所有当时有效趋势段按同一后续标准标记机会快照，再看新旧榜单覆盖多少。这些股票×时刻样本存在重复与时间重叠，不是独立交易。所有新段及命中记录见all-pool-evaluation.json。</p><p>为检验是否只是事后选择好事件，下表还直接跟踪每5分钟快照中实际候选的后续10分钟，不先筛正样本：</p><table><thead><tr><th>榜单</th><th>可核对观察数</th><th>缺数据无法判断</th><th>后续不越VWAP</th><th>同向推进≥0.5σ</th><th>两项同时成立</th></tr></thead><tbody>{follows}</tbody></table><p>这是EMA3价格点的后续变化，不是成交价格、盈亏或胜率；没有模拟入场、止损顺序、滑点或成本。</p></section>
    <section><h2>发现更早的代价：榜单换动明显增多</h2><p>以下统计整个共同窗口的全部候选，不只看四只观察股。候选身份按股票+方向计；“进入”包括同一股票反复离榜后再回来，不是不同股票总数。不计09:47初始榜单；持续时间中位数包含收盘截尾。</p><table><thead><tr><th>榜单</th><th>新增入榜次数</th><th>平均每小时进入次数</th><th>连续留榜时长中位数(分)</th></tr></thead><tbody>{stability}</tbody></table><p><b>这版固定评分适合灵敏发现新突破，尚不满足稳定观察榜的完整目标。</b>即使允许前十，频繁换榜的问题仍在。下一步若继续研究，应保留事件分段规则，单独验证候选留存和替换机制，而不是给某几只股票加分或为了长驻而忽略越过VWAP。</p></section>
    <section><h2>四只观察股：首次入榜和留榜时间</h2><p>为便于检查具体走势，PANW、CRWD统计多头，UNH、NVDA统计空头；标签只用于事后汇总，不影响44只个股的实时竞争或方向识别。旧算法09:47才开始排名，新算法轨道有效即识别，首次可排名为{S['first_new_ranking_at']}。更早出现有一部分来自取消统一09:45起评限制，不能全部归功于评分改善。</p><div class="scroll"><table><thead><tr><th>股票/观察方向</th><th>旧前6首次</th><th>新前6首次</th><th>新前10首次</th><th>旧前6分钟</th><th>新前6分钟</th><th>新前10分钟</th><th>新前10最长连续分钟</th></tr></thead><tbody>{rows}</tbody></table></div><p>分钟总数统一取09:47–16:00共373分钟；首次出现和最长连续取完整新回放。完整上榜区间在下方。留榜减少不自动等于思路错误，需要结合实际被选中的其他标的是否继续推进来判断；但若目标还包含稳定观察，当前评分仍需改进。</p><img src="membership-comparison.png" alt="四股新旧留榜时间轴"><img src="rank-comparison.png" alt="四股逐分钟排名对照"><p><a href="rank-comparison.svg">放大逐分钟排名矢量图</a></p></section>
    <section><h2>PANW的09:52实例</h2><p>按EMA3口径，这一段首次突破K线开盘为{p['start_bar']}，收盘可知时刻{p['breakout_known_at']}，并不是事后把起点挑到09:52加速那一根。新算法在{p['first_top6_known_at']}首次进入前6；同一段前6共{p['top6_minutes']}分钟。正常回到外轨以内没有重置计时，之后真正跨过VWAP才结束段。</p><table><thead><tr><th>排名可知时刻</th><th>新名次</th><th>分数</th><th>本段已收盘点数</th><th>外轨保持率</th></tr></thead><tbody>{pen}</tbody></table></section>
    <section><h2>固定规则与评分</h2><p>指标沿用RTH一分钟EMA3(close)，历史常规盘预热；VWAP与成交量加权总体标准差从09:30累计。只有评分在突破时重新开始，VWAP/EMA不重置。长段由EMA3越过上轨开始，短段由越过下轨开始。首次轨道就绪已在外轨，单独标记first_valid_outside，不能声称看见了此前的穿越。</p><p>方向由突破侧决定。活动多头段Z≥0有效，空头段Z≤0有效；任何已收盘点越到VWAP另一侧立即结束，不再使用±0.1σ容忍。返回轨道内但未越VWAP保持原段，重新出外轨只更新再推进标记。结束后必须有新的外轨突破，不能仅回到原侧就恢复旧段。</p><p><b>分数=100×[40%×本段外轨保持率 + 20%×min(已收盘点数/10,1) + 20%×轨道项 + 20%×回撤质量]。</b>轨道项=75%×当前活动候选间的正向轨道速度百分位 +25%×正向加速度百分位。速度取本段内最近最多3分钟VWAP位移/实际分钟/当前σ；加速度比较本段内相邻两个完整3分钟窗口，未就绪或非正向不加分。回撤质量=1/(1+本段EMA3最大逆向回撤价格/当前σ)。所有统计窗口都不得到突破前取样，旧段穿越记录不带入新段。</p><p>本次没有额外强制保留席位或给观察股加分；正常回踩仍有候选资格，但可被其他活动段挤出前6/前10。缺口只在当时已知后暂停，结束原因单独记为data_unavailable，不伪装成趋势失效。股票池54份缓存中，沿用此前44个股/存托凭证竞争；7只ETF与3个非股票参照不进入个股排名。</p><p>数值边界：至少2个正成交量样本才认为轨道宽度可用，第一样本方差强制为数学上的0，避免浮点残差造成开盘伪突破。此保护只写在独立研究脚本中，没有改动现有实盘模块。</p></section>
    <section><h2>昨日16:00前十榜示例</h2><p>这是历史回放最后一个快照，不是当前行情。所有候选均有当时有效的趋势段，前六为此表前六行。</p><div class="scroll"><table><thead><tr><th>名次</th><th>股票</th><th>方向</th><th>分数</th><th>突破可知时刻</th><th>本段收盘点数</th><th>外轨保持</th><th>当前Z</th><th>阶段</th></tr></thead><tbody>{latest}</tbody></table></div></section>
    <section><h2>逐分钟前十榜</h2><details><summary>展开390个分钟快照；前6即每行前六个候选</summary><div class="scroll"><table><thead><tr><th>可知时刻</th><th>最后已收盘K线开盘</th><th>候选：名次/股票/方向/分数</th><th>活动段数</th></tr></thead><tbody>{minute_rows}</tbody></table></div></details></section>
    <section><h2>全部上榜区间</h2><details><summary>展开四只观察股的每段在榜时间</summary><div class="scroll"><table><thead><tr><th>股票</th><th>榜单</th><th>入榜</th><th>退出/截至</th><th>分钟</th><th>趋势段ID</th><th>说明</th></tr></thead><tbody>{spans}</tbody></table></div></details></section>
    <section><h2>因果性、数据与复现</h2><p>10:30和12:00分别截断输入从头重放，并分别破坏此后的价格/成交量，之前所有排名快照完全一致。状态测试覆盖：触及中线仍有效、任意越中线结束、同向回踩不重置、反向突破可新建段、旧段历史不进入新段评分、缺数与趋势失败分开。全程没有读取全天排名来指导新排名。</p><p>文件：<a href="top-six-candidates.jsonl">每分钟前六</a>、<a href="top-ten-candidates.jsonl">每分钟前十</a>、<a href="episodes.json">全部168个趋势段</a>、<a href="summary.json">比较汇总</a>、<a href="all-pool-evaluation.json">全池后续评价</a>、<a href="research.sqlite3">研究SQLite</a>、<a href="verification.json">隔离验证</a>、<a href="method.json">排名方法</a>、<a href="evaluation-method.json">事后评价方法</a>。</p><p>项目根目录离线依次执行同目录replay.py、evaluate.py、present.py。单次完整回放约{S['calculation_seconds']:.2f}秒（绘图与验证另计）。时间标签为可知时刻，默认历史柱在收盘时即可获得，没有模拟真实推送延迟。排名不是订单，趋势段结束不会平仓。</p></section></html>'''
    (HERE/'report.html').write_text(doc)


if __name__=='__main__':
    setup()
    membership_plot()
    rank_plot()
    all_pool_plot()
    report()
    print('rendered comparison plots and report')
