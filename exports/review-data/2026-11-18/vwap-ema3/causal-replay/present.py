"""Render already-computed causal replay outputs; does not influence any ranking."""
import html
import json
import os
from pathlib import Path

os.environ.setdefault('MPLCONFIGDIR','/private/tmp/autotrade-ema3-replay-matplotlib')
os.environ.setdefault('XDG_CACHE_HOME','/private/tmp/autotrade-ema3-replay-cache')
import matplotlib
matplotlib.use('Agg')
from matplotlib import pyplot as plt,dates as mdates,font_manager

HERE=Path(__file__).resolve().parent
SUMMARY=json.loads((HERE/'summary.json').read_text())
SNAPSHOTS=[json.loads(line) for line in (HERE/'minute-rankings.jsonl').read_text().splitlines()]
TARGETS=SUMMARY['method']['observers']
COLORS={'NYSE:UNH':'#cf4c61','NASDAQ:AMZN':'#178f6a','NASDAQ:NVDA':'#4375b8'}


def format_duration(minutes):return f'{minutes}分钟'


def extra_summary():
    changes=[]
    previous=set()
    for s in SNAPSHOTS:
        gaps={symbol for symbol,why in s['excluded'].items() if why['reason']=='known_prefix_gap'}
        new=gaps-previous
        if new:
            changes.append({'known_at':s['known_at_et'],'eligible_count':s['eligible_count'],
                            'newly_excluded':[{'symbol':symbol,**s['excluded'][symbol]} for symbol in sorted(new)]})
        previous=gaps
    spans=[]
    active=None
    for s in SNAPSHOTS:
        inside={r['symbol'] for r in s['ranks'][:3]}==set(TARGETS)
        if inside and active is None:
            active={'entered_at':s['known_at_et'],'timestamp':s['as_of']}
        elif not inside and active is not None:
            active.update({'exited_at':s['known_at_et'],'duration_minutes':(s['as_of']-active.pop('timestamp'))//60,'right_censored':False})
            spans.append(active)
            active=None
    if active:
        active.update({'exited_at':None,'observed_until':SNAPSHOTS[-1]['known_at_et'],
                       'duration_minutes':(SNAPSHOTS[-1]['as_of']-active.pop('timestamp'))//60,'right_censored':True})
        spans.append(active)
    (HERE/'data-events-and-joint-spans.json').write_text(json.dumps({'new_data_gaps':changes,'joint_top_three':spans},ensure_ascii=False,indent=2)+'\n')
    return changes,spans


def images():
    import datetime
    from zoneinfo import ZoneInfo
    et=ZoneInfo('America/New_York')
    dt=lambda t:datetime.datetime.fromtimestamp(t,et)
    at=lambda hm:datetime.datetime.fromisoformat('2026-11-18T'+hm).replace(tzinfo=et)
    font='/System/Library/Fonts/Supplemental/Arial Unicode.ttf'
    font_manager.fontManager.addfont(font)
    plt.rcParams.update({'font.family':font_manager.FontProperties(fname=font).get_name(),'axes.unicode_minus':False,'font.size':11,'axes.spines.top':False,'axes.spines.right':False})
    first=next(s for s in SNAPSHOTS if s['ranks'])
    left,right=at(first['known_at_et']),at('16:00')
    fig,ax=plt.subplots(figsize=(14,5.8))
    for index,symbol in enumerate(TARGETS):
        row=SUMMARY['targets'][symbol]
        y=2-index
        ax.broken_barh([(mdates.date2num(left),mdates.date2num(right)-mdates.date2num(left))],(y-.18,.36),facecolors='#edf0f5')
        for span in row['episodes']:
            start=mdates.date2num(at(span['entered_at']))
            stop=mdates.date2num(at(span['observed_until']))
            ax.broken_barh([(start,stop-start)],(y-.18,.36),facecolors=COLORS[symbol],alpha=.9)
            ax.text((start+stop)/2,y,str(span['duration_minutes'])+'分',ha='center',va='center',color='white',fontsize=10,fontweight='bold')
            if span['right_censored']:
                ax.scatter([stop],[y],s=42,marker='>',color=COLORS[symbol],clip_on=False,zorder=4)
        ax.text(mdates.date2num(left),y+.31,
                f"首次 {row['first_top_three']['entered_at']}   ·   最长连续 {row['longest_episode']['duration_minutes']} 分钟   ·   累计 {row['total_minutes']} 分钟",
                ha='left',va='center',fontsize=11,color='#3f5067')
    ax.axvline(at('10:00'),color='#a6adb9',lw=1,ls='--')
    ax.text(at('10:00'),-.53,'10:00：已有15个评分点',ha='left',fontsize=9,color='#6c7482')
    ax.set_yticks([2,1,0],['UNH','AMZN','NVDA'],fontsize=14,fontweight='bold')
    ax.set_ylim(-.65,2.65)
    ax.set_xlim(left,right)
    ax.xaxis.set_major_locator(mdates.MinuteLocator(byminute=[0,30],tz=et))
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M',tz=et))
    ax.grid(axis='x',alpha=.16)
    ax.set_xlabel('美东时间 · 排名可知时刻（10:00 只使用截至09:59开盘的已收盘K线）',labelpad=12)
    ax.set_title('2026-11-18｜严格逐分钟回放：何时进入前三、保持多久',loc='left',fontsize=17,fontweight='bold',pad=32)
    fig.text(.5,.025,'彩色区间=当时处于前三；灰色=未在前三。区间右端为首次离榜时刻；16:00箭头表示收盘仍在榜，持续时间只统计到收盘。',ha='center',fontsize=10,color='#5e6d7d')
    fig.tight_layout(rect=(0,.07,1,1))
    fig.savefig(HERE/'top-three-membership.png',dpi=160,facecolor='white')
    plt.close(fig)
    fig,axes=plt.subplots(4,1,figsize=(15,12),sharex=True,gridspec_kw={'height_ratios':[1,1,1,.55]})
    times=[dt(s['as_of']) for s in SNAPSHOTS if s['ranks']]
    ranked=[s for s in SNAPSHOTS if s['ranks']]
    for symbol,ax in zip(TARGETS,axes[:3]):
        ranks=[]
        for s in ranked:
            row=next((r for r in s['ranks'] if r['symbol']==symbol),None)
            ranks.append(min(12,row['rank']) if row else float('nan'))
        ax.axhspan(.5,3.5,color='#dcf0e4',alpha=.8)
        ax.axhline(3.5,color='#69a784',ls='--',lw=.9)
        ax.step(times,ranks,where='post',color=COLORS[symbol],lw=1.8)
        ax.set_ylim(12.6,.5)
        ax.set_yticks([1,2,3,5,8,12],['1','2','3','5','8','≥12'])
        ax.set_ylabel(symbol.split(':')[-1]+' 排名')
        ax.axvspan(left,at('10:00'),color='#aab5c3',alpha=.1)
        ax.axvline(at('10:00'),color='#a6adb9',lw=.8,ls='--')
        ax.grid(alpha=.15)
        ax.tick_params(axis='x',labelbottom=True)
    axes[-1].step(times,[s['eligible_count'] for s in ranked],where='post',color='#586e85',lw=1.6)
    axes[-1].set_ylim(31.5,45)
    axes[-1].set_yticks([33,35,40,44])
    axes[-1].set_ylabel('当时可排名\n股票数')
    axes[-1].grid(alpha=.15)
    axes[-1].axvline(at('14:07'),color='#dc984b',lw=.8,ls='--')
    axes[-1].text(at('14:07'),43,'ADBE数据缺口\n退出候选池',ha='left',va='top',fontsize=9,color='#b27126')
    for ax in axes:
        ax.xaxis.set_major_locator(mdates.MinuteLocator(byminute=[0,30],tz=et))
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M',tz=et))
        ax.set_xlim(left,right)
    axes[-1].set_xlabel('美东时间 · 收盘数据可知时刻')
    fig.suptitle('一分钟 EMA3 × VWAP：只用当时已收盘数据重排整个个股池',fontsize=18,fontweight='bold',y=.99)
    fig.text(.5,.951,'绿色区域为前三；细线逐分钟阶梯变化。早期灰色背景表示评分样本不足15点。排名≥12仅在图中合并，原始记录保留真实名次。',ha='center',fontsize=11,color='#4f6177')
    fig.text(.5,.018,'候选池从44只逐步降至33只，只在已知分钟缺口出现后暂停该标的；没有依据全天完整性预先剔除。未模拟交易，未改动实盘。',ha='center',fontsize=10,color='#5e6d7d')
    fig.tight_layout(rect=(0,.04,1,.935),h_pad=1.5)
    fig.savefig(HERE/'minute-rank-paths.png',dpi=150,facecolor='white')
    fig.savefig(HERE/'minute-rank-paths.svg',facecolor='white')
    plt.close(fig)


def report(gap_changes,joint):
    summary_rows=''
    span_rows=''
    mature_rows=''
    for symbol in TARGETS:
        d=SUMMARY['targets'][symbol]
        f,l=d['first_top_three'],d['longest_episode']
        summary_rows+=f"<tr><td>{symbol}</td><td>{f['entered_at']}</td><td>{'空' if f['entry_direction']=='short' else '多'}</td><td>{f['duration_minutes']}分</td><td>{l['entered_at']}–{l['observed_until']}</td><td>{l['duration_minutes']}分</td><td>{d['total_minutes']}分</td><td>{d['episode_count']}</td></tr>"
        for s in d['episodes']:
            span_rows+=f"<tr><td>{symbol}</td><td>{s['entered_at']}</td><td>{s['observed_until']}</td><td>{s['duration_minutes']}分</td><td>{s['entry_rank']}</td><td>{s['entry_score']:.2f}</td><td>{'收盘仍在榜，仅统计到收盘' if s['right_censored'] else '右端时刻首次离开前三'}</td></tr>"
        s=d['first_after_fifteen_evaluation_points']
        mature_rows+=f"<tr><td>{symbol}</td><td>{s['entered_at']}</td><td>{s['duration_minutes']}分</td><td>{s['observed_until']}</td></tr>"
    minute_rows=''
    for s in SNAPSHOTS:
        if not s['ranks']:continue
        cells=''.join(f"<td>{html.escape(r['symbol'])} {'多' if r['metrics']['direction']=='long' else '空'} · {r['score']:.2f}</td>" for r in s['ranks'][:3])
        minute_rows+=f"<tr><td>{s['known_at_et']}</td><td>{s['last_closed_bar_open_et']}</td>{cells}<td>{s['eligible_count']}</td></tr>"
    gaps=''.join(f"<tr><td>{e['known_at']}</td><td>{', '.join(x['symbol']+'（缺'+x['first_missing_bar']+'）' for x in e['newly_excluded'])}</td><td>{e['eligible_count']}</td></tr>" for e in gap_changes)
    joints='；'.join(s['entered_at']+'–'+(s.get('exited_at') or s['observed_until'])+'（'+str(s['duration_minutes'])+'分钟）' for s in joint)
    doc=f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>逐分钟因果回放 · EMA3 × VWAP</title><style>body{{max-width:1450px;padding:0 25px;margin:32px auto;background:#f3f6fb;color:#24354d;font:16px/1.75 system-ui}}section{{background:white;padding:24px;margin:20px 0;border-radius:14px}}h1,h2{{color:#173653}}img{{width:100%}}table{{border-collapse:collapse;width:100%;font-size:14px}}th,td{{padding:8px;border-bottom:1px solid #e0e7f0;text-align:left;white-space:nowrap}}thead{{background:#edf2f8}}.scroll{{overflow:auto}}code{{background:#edf2f8;padding:2px 5px}}summary{{cursor:pointer;font-weight:600}}</style>
    <h1>2026年11月18日：一分钟EMA3 × VWAP逐分钟回放</h1><p>只用当时已收盘K线，对全部个股重新计算方向与排名。UNH、AMZN、NVDA只作为观察对象，不参与候选池或参数筛选。没有读取上一版全天排名作为计算输入，没有交易模拟或实盘改动。</p>
    <section><h2>首次进入前三与保持时间</h2><div class="scroll"><table><thead><tr><th>股票</th><th>首次上榜</th><th>当时方向</th><th>首次连续保持</th><th>最长区间</th><th>最长保持</th><th>累计保持</th><th>上榜段数</th></tr></thead><tbody>{summary_rows}</tbody></table></div><p>以下时间均为美东“排名可知时刻”，例如10:00排名只用截至09:59开盘、10:00收盘的分钟线。退出时间为首次不在前三的时刻，区间采用左闭右开。16:00收盘仍上榜的区间只统计到收盘，不推测次日。累计时间按时钟区间长度统计，不将最后16:00的一次观察额外计成一分钟。</p><img src="top-three-membership.png" alt="上榜区间时间轴"><p>三只同时占据前三的区间：{joints}。初始09:47的前三实际是SNOW、PLTR、NBIS，并没有预先固定为最终三只。</p></section>
    <section><h2>每分钟真实排名变化</h2><img src="minute-rank-paths.png" alt="逐分钟排名与候选池变化"><p><a href="minute-rank-paths.svg">放大矢量图</a></p></section>
    <section><h2>严格因果计算口径</h2><p>沿用上一版指标：常规盘一分钟EMA3(close)，历史常规盘预热；VWAP使用HLC3按成交量加权，09:30重置，σ为相同权重的总体标准差。09:45开始累积评分统计，每分钟将终点推进到当前最新已收盘K线，采用扩展窗口，不是另做滚动窗口策略。</p><p>每分钟方向=sign(当前VWAP−09:45首个评分点VWAP)，不使用当日最终方向。归一化10分钟速度=(当前VWAP−10分钟前VWAP)/当前σ。外轨保持率、同侧保持率、缓冲跨零次数和完整轨道穿越均只统计当前已知前缀。速度百分位只在同一时刻有效候选间重算；不使用全天标准差、全天排序、全天完整性或预选的最终赢家。</p><p>质量分=25×[当时速度百分位×当时轨道同向率 + 当时外轨保持率 + 当时同侧保持率 + 1/(1+当时±0.1σ缓冲跨中线次数+2×当时整轨穿越次数)]。按得分降序，完全同分依次按当时速度中位数、股票代码排序。没有额外加入盈亏筛选、事后最佳区间或信号参数优化。</p><p>评分点至少2个才有净方向，因此首次可能排名为09:47，当时仅有09:45与09:46两个评分点。开盘起所有已收盘分钟一直参与VWAP，不是只计算这两个点。以下补充观察限制到至少15个评分点，从10:00开始，主结果中的更早上榜没有被隐藏或改写。</p><table><thead><tr><th>股票</th><th>≥15评分点后首次在前三</th><th>从该时刻继续保持</th><th>首次离榜</th></tr></thead><tbody>{mature_rows}</tbody></table></section>
    <section><h2>全部上榜区间</h2><div class="scroll"><table><thead><tr><th>股票</th><th>开始</th><th>退出/截至</th><th>持续</th><th>进入排名</th><th>进入得分</th><th>说明</th></tr></thead><tbody>{span_rows}</tbody></table></div></section>
    <section><h2>数据缺口与排名解释</h2><p>候选池最初44只个股/存托凭证，ETF/指数等作为固定类型排除；不能因下午有缺口而在早上剔除。直到某分钟应当收盘却无数据时，才暂停对应股票。因为VWAP累计成交量已不完整，这个扩展窗口回放不再自行恢复它；不填数据、不拿上一分钟冒充。最后剩33只。假设历史收盘柱在收盘时即可获得，没有模拟真实行情推送延迟。</p><p><b>NVDA在14:07重返前三时，原第3名ADBE刚因14:06分钟数据缺失被暂停。</b>不能把这次重入全部解释成NVDA趋势改善。14:33又伴随QCOM因缺少14:32数据退出，速度百分位参考池从35降至34，也可能影响相对名次。排名是相对比较，出入榜可能来自自身变化、竞争者变化或数据可用性变化。</p><table><thead><tr><th>缺口首次已知时刻</th><th>暂停标的及缺失分钟</th><th>当时可排名数量</th></tr></thead><tbody>{gaps}</tbody></table></section>
    <section><h2>逐分钟前三完整记录</h2><details><summary>展开按时间顺序排列的全部记录</summary><div class="scroll"><table><thead><tr><th>可知时刻</th><th>最新已收盘K线开盘</th><th>第1名</th><th>第2名</th><th>第3名</th><th>有效候选数</th></tr></thead><tbody>{minute_rows}</tbody></table></div></details></section>
    <section><h2>未来数据隔离验证与文件</h2><p>在10:30和12:00分别将输入文件截断到当时，再从头重放；另将此后的价格和成交量大幅篡改后重放。两类检查在截止时刻及之前的全部快照完全一致。流式EMA3、VWAP、σ和Z与独立批量计算逐根比较最大误差为0。验证确认早盘没有按未来缺口剔除股票，排名没有使用未收盘柱。</p><p>累计产出390个分钟快照，首次有效排名09:47。单次计算约{SUMMARY['replay_calculation_seconds']:.2f}秒，隔离核对另计。完整文件：<a href="summary.json">summary.json</a>（区间汇总）、<a href="minute-rankings.jsonl">minute-rankings.jsonl</a>（每分钟完整排名、指标与排除原因）、<a href="rankings.sqlite3">rankings.sqlite3</a>（可按股票/时间查询）、<a href="verification.json">verification.json</a>（因果核对）、<a href="method.json">method.json</a>（固定方法）。</p><p>离线复现：先运行同目录replay.py，再运行present.py；均无网络、无券商/实盘运行时依赖。本次只解释这一日的排名过程，尚未检验跨日泛化，也没有入场/退出盈亏结果。</p></section></html>'''
    (HERE/'report.html').write_text(doc)


if __name__=='__main__':
    events,joint=extra_summary()
    images()
    report(events,joint)
    print(json.dumps({'joint_top_three':joint,'known_gap_events':len(events)},ensure_ascii=False))
