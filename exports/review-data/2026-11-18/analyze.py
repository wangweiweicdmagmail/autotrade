"""Descriptive trend research, independent of signals/orders. No profitability backtest."""
import html
import json
import math
import os
import statistics
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

os.environ.setdefault('MPLCONFIGDIR','/private/tmp/autotrade-trend-matplotlib')
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent
ET = ZoneInfo('America/New_York')
DATE = '2026-11-18'


def et(t): return datetime.fromtimestamp(t, ET)


def rth(b):
    t = et(b['time'])
    return t.weekday()<5 and '09:30'<=t.strftime('%H:%M')<'16:00'


def ema7(bars):
    value = None
    out = {}
    for b in bars:
        value = b['close'] if value is None else value + (b['close']-value)/4
        out[b['time']] = value
    return out


def describe(bars, emap):
    e = [emap[b['time']] for b in bars]
    diff = [b-a for a,b in zip(e,e[1:])]
    net = e[-1]-e[0]
    direction = 1 if net>=0 else -1
    path = sum(abs(d) for d in diff)
    efficiency = abs(net)/path if path else 0
    side = sum(direction*(b['close']-v)>=0 for b,v in zip(bars,e))/len(e)
    favorable = [direction*v for v in e]
    peak, adverse = favorable[0], 0
    for v in favorable:
        peak = max(peak,v)
        adverse = max(adverse,peak-v)
    ratio = adverse/abs(net) if net else math.inf
    blocks = [bars[i:i+6] for i in range(0,len(bars),6)]
    consistency = sum(direction*(b[-1]['close']-b[0]['open'])>0 for b in blocks)/len(blocks)
    quality = 25*(efficiency+side+consistency+(1/(1+ratio) if math.isfinite(ratio) else 0))
    closes = [bars[0]['open']]+[b['close'] for b in bars]
    closepath = sum(abs(b-a) for a,b in zip(closes,closes[1:]))
    same = sum(direction*d>0 for d in diff)/len(diff) if diff else 0
    return {'direction':'long' if direction>0 else 'short','quality':quality,
            'return_pct':100*(bars[-1]['close']/bars[0]['open']-1),
            'ema_efficiency':efficiency,'close_side_fraction':side,
            'half_hour_consistency':consistency,'ema_adverse_over_net':ratio if math.isfinite(ratio) else None,
            'ema_same_direction_fraction':same,
            'close_efficiency':abs(closes[-1]-closes[0])/closepath if closepath else 0,
            'ema_net_pct':100*net/e[0], 'ema_max_retrace_pct':100*adverse/e[0]}


def regular_vwap(bars):
    weight = total = 0
    result=[]
    for b in bars:
        weight += b['volume']
        total += (b['high']+b['low']+b['close'])/3*b['volume']
        result.append(total/weight if weight else float('nan'))
    return result


def main():
    started=time.perf_counter()
    audit=json.loads((ROOT/'cache-audit.json').read_text())
    assert not audit['missing'], 'Cannot analyze an incomplete symbol universe'
    rows, data = [], {}
    complete = {(r['symbol'],r['interval']):r['rth_complete'] for r in audit['series']}
    for file in sorted((ROOT/'raw').glob('*_5m.json')):
        source=json.loads(file.read_text())
        symbol=source['symbol']
        bars=[b for b in source['bars'] if et(b['time']).strftime('%Y-%m-%d')==DATE and rth(b)]
        minute=json.loads((ROOT/'raw'/file.name.replace('_5m','_1m')).read_text())['bars']
        minute=[b for b in minute if et(b['time']).strftime('%Y-%m-%d')==DATE and rth(b)]
        emap=ema7(source['bars'])
        metrics=describe(bars,emap)
        row={'symbol':symbol,'type':source['metadata'].get('type'),
             'eligible':source['metadata'].get('type') in ('stock','dr') and complete[(symbol,5)],
             'rth_1m':len(minute),'rth_5m':len(bars),
             'median_1m_dollar_volume':statistics.median(b['close']*b['volume'] for b in minute),
             **metrics}
        best=None
        for i in range(len(bars)-11):
            w=bars[i:i+12]
            m=describe(w,emap)
            # A good short segment must also have nontrivial movement.
            if abs(m['return_pct'])<0.5: continue
            candidate={**m,'start':et(w[0]['time']).strftime('%H:%M'),
                       'end':et(w[-1]['time']+300).strftime('%H:%M')}
            if best is None or candidate['quality']>best['quality']: best=candidate
        row['best_60m']=best
        # Fixed-time, past-only observations to separate hindsight ranking from usability.
        checkpoints={}
        for hm in ('10:00','10:30','11:00','12:00','14:00'):
            prefix=[b for b in bars if et(b['time']+300).strftime('%H:%M')<=hm]
            checkpoints[hm]=describe(prefix,emap)
        row['checkpoints']=checkpoints
        rows.append(row)
        data[symbol]=(bars,emap,minute)
    rows.sort(key=lambda r:r['quality'],reverse=True)
    eligible=[r for r in rows if r['eligible']]
    for rank,row in enumerate(eligible,1): row['rank']=rank
    top=eligible[:3]
    causal=[]
    for row in eligible:
        bars,emap,_=data[row['symbol']]
        first=None
        for end in range(12,len(bars)+1):
            w=bars[end-12:end]
            m=describe(w,emap)
            direction=1 if m['direction']=='long' else -1
            true_ranges=[max(b['high']-b['low'],abs(b['high']-a['close']),abs(b['low']-a['close'])) for a,b in zip(w,w[1:])]
            average_tr=statistics.mean(true_ranges)
            speed=direction*(emap[w[-1]['time']]-emap[w[-5]['time']])/average_tr if average_tr else 0
            # Research baseline only. All inputs are closed bars at this timestamp.
            if m['quality']>=80 and m['ema_efficiency']>=.6 and m['close_side_fraction']>=.75 and speed>=.5 and abs(m['return_pct'])>=.5:
                first={'confirmed_at':et(w[-1]['time']+300).strftime('%H:%M'),
                       'window_start':et(w[0]['time']).strftime('%H:%M'),
                       'direction':m['direction'],'quality':m['quality'],
                       'normalized_20m_ema_move':speed}
                break
        row['first_rolling_qualification']=first
        if first: causal.append({'symbol':row['symbol'],**first})
    causal.sort(key=lambda r:(r['confirmed_at'],r['symbol']))
    result={'date':DATE,'purpose':'Retrospective trend description; not a trade-entry or P&L backtest',
            'inputs':'Native TV 5m close; EMA7 seeded with cached 24h history. Metrics only over RTH. Native 1m used for coverage/liquidity.',
            'formula':'quality = 25 * (EMA directional efficiency + fraction of closes on trend side of EMA7 + fraction of aligned 30m blocks + 1/(1+maximum EMA retracement / abs(net EMA move)))',
            'direction':'Sign of full-window EMA7 movement (hindsight for full-day ranking)',
            'universe':'Single stocks and depositary receipts; funds, indices, commodities cached but excluded from top-three stock selection',
            'weights':'Four equal contributions selected before inspecting ranks. Exploratory, not fitted to returns.',
            'rolling_baseline':{'window_minutes':60,'minimum_quality':80,'minimum_ema_efficiency':.6,
                'minimum_close_side_fraction':.75,'minimum_normalized_20m_ema_move':.5,'minimum_absolute_window_return_pct':.5,
                'normalizer':'Mean true range of consecutive 5m bars within the same 60m window (11 samples), not strategy ATR.',
                'first_qualifications':causal,'note':'Initial illustrative thresholds; not optimized or validated out of sample. Each observation uses only bars closed by its timestamp.'},
            'top_three':[r['symbol'] for r in top], 'stock_count':len(eligible),'ranking':rows}
    result['local_analysis_seconds']=time.perf_counter()-started
    (ROOT/'trend-ranking.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    fig,axes=plt.subplots(3,2,figsize=(16,12),gridspec_kw={'width_ratios':[2.3,1]})
    colors={'long':'#16805d','short':'#cf4d5c'}
    for row,(ax,bx) in zip(top,axes):
        bars,emap,minute=data[row['symbol']]
        times=[et(b['time']) for b in bars]
        base=bars[0]['open']
        ax.plot(times,[(b['close']/base-1)*100 for b in bars],color='#9ba8bd',lw=1,label='5m close')
        ax.plot(times,[(emap[b['time']]/base-1)*100 for b in bars],color=colors[row['direction']],lw=2,label='EMA7 (24h warm-up)')
        ax.plot(times,[(v/base-1)*100 for v in regular_vwap(bars)],color='#c99924',lw=1.4,ls='--',label='RTH VWAP (5m HLC3)')
        ax.axhline(0,color='#bfc5ce',lw=.8)
        ax.set_title(f"#{row['rank']} {row['symbol']} | {row['direction'].upper()} | Quality {row['quality']:.1f}",loc='left',fontweight='bold')
        ax.set_ylabel('Change from RTH open (%)')
        ax.grid(alpha=.18)
        import matplotlib.dates as mdates
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M',tz=ET))
        ax.legend(loc='best',fontsize=8)
        labels=['EMA efficiency','Closes on EMA side','Aligned 30m blocks','EMA direction persistence']
        vals=[row['ema_efficiency'],row['close_side_fraction'],row['half_hour_consistency'],row['ema_same_direction_fraction']]
        bx.barh(labels[::-1],[v*100 for v in vals[::-1]],color=colors[row['direction']],height=.55)
        bx.set_xlim(0,110)
        for j,v in enumerate(vals[::-1]): bx.text(v*100+1,j,f'{v:.0%}',va='center',fontsize=9)
        bx.set_xlabel('Percent (%)')
        bx.set_title(f"RTH return {row['return_pct']:+.2f}% | EMA retrace {row['ema_max_retrace_pct']:.2f}%",fontsize=10)
        bx.grid(axis='x',alpha=.18)
    fig.suptitle('2026-11-18 | Retrospective trend quality | US Eastern time',fontsize=16,fontweight='bold')
    fig.text(.5,.01,'Descriptive whole-day ranking uses future information; no simulated fills, transaction costs or strategy profitability claims.',ha='center',fontsize=10,color='#556')
    fig.tight_layout(rect=(0,.035,1,.965))
    fig.savefig(ROOT/'trend-top-three.png',dpi=150)
    plt.close(fig)
    table=''
    for r in eligible:
        w=r['best_60m']
        table+=f"<tr><td>{r['rank']}</td><td>{html.escape(r['symbol'])}</td><td>{'多' if r['direction']=='long' else '空'}</td><td>{r['quality']:.1f}</td><td>{r['return_pct']:+.2f}%</td><td>{r['ema_efficiency']:.1%}</td><td>{r['close_side_fraction']:.1%}</td><td>{r['half_hour_consistency']:.1%}</td><td>{r['ema_max_retrace_pct']:.2f}%</td><td>{w['start']+'–'+w['end'] if w else '—'}</td></tr>"
    summary=audit['summary']
    first_table=''.join(f"<tr><td>{html.escape(r['symbol'])}</td><td>{r['first_rolling_qualification']['confirmed_at'] if r['first_rolling_qualification'] else '未达到'}</td><td>{r['checkpoints']['10:30']['quality']:.1f}</td><td>{r['checkpoints']['10:30']['return_pct']:+.2f}%</td></tr>" for r in top)
    document=f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>2026-11-18 趋势复盘</title>
    <style>body{{max-width:1350px;margin:35px auto;padding:0 24px;font:16px/1.7 system-ui;color:#20314a;background:#f7f9fc}}h1,h2{{color:#132744}}section{{background:white;padding:24px;margin:20px 0;border-radius:14px}}img{{width:100%}}table{{border-collapse:collapse;width:100%;font-size:14px}}th,td{{padding:8px 10px;border-bottom:1px solid #e1e7ef;text-align:right}}th:nth-child(2),td:nth-child(2){{text-align:left}}thead{{background:#edf2fa}}code{{background:#edf2fa;padding:2px 5px}}</style>
    <h1>2026 年 11 月 18 日：趋势质量复盘</h1>
    <p>全部时间采用美东时间。目标是识别价格重心持续推进、回撤受控的股票。此报告没有模拟成交或计算策略胜率。</p>
    <section><h2>本地数据</h2><p>股票池 54 个标的，原生 1 分钟及 5 分钟共 {summary['cached_series']} 份序列；共 {summary['raw_bars']:,} 根（含预热），当日 {summary['target_bars']:,} 根。54 个标的的 78 根常规盘 5 分钟线全部完整。40 个标的的 390 根分钟线完整，另 14 个合计缺少 49 个分钟时刻；独立常规时段复查返回相同缺口，不能断言这些时刻没有成交。数据未补造、未前向填充。{summary['parity_compared_5m_bars']:,} 组完整分钟聚合与原生 5 分钟 OHLC 差异 {summary['rth_ohlc_mismatches']} 根，详情见 cache-audit.json。</p><p>51 个股票/ETF 使用服务端确认的 24h 时段；3 个指数/商品按数据源默认时段。缓存保留请求和解析元数据、原始 JSON、SHA-256 及 SQLite。排名仅在常规盘 09:30–16:00 计算，ETF/指数/商品保留作为参照，5 分钟完整的个股及存托凭证共 {len(eligible)} 个进入个股排名。分钟缺口不参与填补或改变 5 分钟指标；前三名两种周期均完整。</p></section>
    <section><h2>如何定义趋势好</h2><p>采用 5 分钟 close 的 EMA7，预热来自已缓存 24h K 线。评分四项等权：① EMA7 净推进 / 逐步移动总距离；② 收盘位于趋势侧 EMA7 的比例；③ 同向 30 分钟区块比例；④ 1 /（1 + EMA7 最大逆向回撤 / EMA7 净推进）。取值总计 0–100，涨跌幅和流动性另外观察，不纳入优化。</p><p>方向取当个观察窗口 EMA7 净变化方向。全日评分使用了收盘后才能获得的信息，用来标记研究对象，不是可在开盘直接使用的选股信号。60 分钟段同样是事后搜索，仅展示幅度至少 0.5% 的区段。所有时间标签是 K 线开盘时间，区段结束为最后一根收盘时刻。</p><img src="trend-top-three.png" alt="前三名趋势图"></section>
    <section><h2>全部个股排名</h2><table><thead><tr><th>排名</th><th>股票</th><th>方向</th><th>质量分</th><th>开收涨跌</th><th>EMA效率</th><th>趋势侧占比</th><th>30分同向率</th><th>EMA最大回撤</th><th>较佳60分段</th></tr></thead><tbody>{table}</tbody></table></section>
    <section><h2>在当时能否看出来</h2><p>用过去 60 分钟滚动观测做首版研究筛选：质量分 ≥80、EMA 效率 ≥0.6、趋势侧占比 ≥75%、同向 20 分钟 EMA 推进 / 窗口平均真实波幅 ≥0.5、窗口开收幅度 ≥0.5%。归一化分母是窗口内 11 次连续 5 分钟真实波幅的均值，不是策略模型 ATR。以下时刻仅使用当时已经收盘的数据；10:30 表示已收到 10:25 K 线的收盘值。完整历史预热依然保留。</p><table><thead><tr><th>股票</th><th>首次达标</th><th>10:30 质量分</th><th>09:30–10:30 开收幅度</th></tr></thead><tbody>{first_table}</tbody></table><p>这是初始示例阈值，并未做样本外验证。早盘存在多只同分标的，不能根据全日排名倒推当时恰好只选这三只。所有首次达标记录保存在 trend-ranking.json；它们不是订单或盈利结果。</p></section>
    <section><h2>如何继续筛选</h2><p>将整日“标签”改为过去 30/60 分钟滚动观测：以当时 EMA7 速度确定方向，结合效率、同侧占比和最大逆向回撤，判断持续推进还是来回震荡。优先研究连续多个窗口均合格的标的；交易机会还必须结合波动空间、流动性和具体入场模型。不能用当日最高最低点、收盘方向或事后最佳区段做实时筛选。</p><p>下一步固定阈值后在其他交易日检验稳定性，并记录入选时刻和后续走势；趋势质量好不等于任意价位入场都盈利。本次不改策略模型或执行模型。</p></section>
    <section><h2>复现</h2><p>同目录：<code>request.json</code> 请求；<code>raw/</code> 原始缓存；<code>ohlcv.sqlite3</code> 本地查询；<code>cache-audit.json</code> 完整性与跨周期核对；<code>trend-ranking.json</code> 全部指标及定时截面。</p><p>离线重算：在项目根目录运行 <code>/opt/anaconda3/bin/python3.11 exports/review-data/2026-11-18/archive.py</code>，随后运行 <code>/opt/anaconda3/bin/python3.11 exports/review-data/2026-11-18/analyze.py</code>。无需 TV 或 TWS 连接。</p></section></html>'''
    (ROOT/'trend-review.html').write_text(document)
    print(json.dumps({'local_analysis_seconds':result['local_analysis_seconds'],'top_three':top},ensure_ascii=False,indent=2))


if __name__=='__main__': main()
