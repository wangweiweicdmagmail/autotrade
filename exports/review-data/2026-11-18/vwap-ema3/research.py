"""Offline EMA3/VWAP descriptive research. Imports no broker or live runtime."""
from __future__ import annotations

import hashlib
import html
import json
import math
import os
import statistics
import time
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent
METHOD = json.loads((HERE / 'method.json').read_text())
ET = ZoneInfo(METHOD['timezone'])
START = int(datetime.fromisoformat(METHOD['date'] + 'T09:30').replace(tzinfo=ET).timestamp())
EVALUATE = START + 15 * 60
END = START + 390 * 60
LOOKBACK = METHOD['rail_speed_lookback_minutes'] * 60


@lru_cache(maxsize=50000)
def clock(t):
    return datetime.fromtimestamp(t, ET)


def regular(t):
    d = clock(t)
    return d.weekday() < 5 and 570 <= d.hour * 60 + d.minute < 960


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n')


def calculate(bars):
    """EMA carries across RTH days; VWAP uses volume-weighted HLC3 and daily reset."""
    ema = None
    date = None
    weight = mean = m2 = 0.0
    opened = False
    output = []
    for b in bars:
        if not regular(b['time']):
            continue
        day = clock(b['time']).date()
        if day != date:
            date = day
            weight = mean = m2 = 0.0
            opened = False
        d = clock(b['time'])
        if d.hour == 9 and d.minute == 30:
            opened = True
        ema = b['close'] if ema is None else ema + METHOD['ema_alpha'] * (b['close'] - ema)
        if b['volume'] > 0:
            x = (b['high'] + b['low'] + b['close']) / 3
            delta = x - mean
            weight += b['volume']
            mean += delta * b['volume'] / weight
            m2 += b['volume'] * delta * (x - mean)
        sigma = math.sqrt(max(0.0, m2 / weight)) if weight and opened else None
        vwap = mean if weight and opened else None
        valid = sigma is not None and sigma > max(1e-10, abs(mean) * 1e-12)
        output.append({'time':b['time'], 'ema3':ema, 'vwap':vwap, 'sigma':sigma,
                       'upper':vwap + sigma if vwap is not None else None,
                       'lower':vwap - sigma if vwap is not None else None,
                       'z':(ema - mean) / sigma if valid else None})
    return output


def add_speed(points):
    by_time = {p['time']:p for p in points}
    for p in points:
        prior = by_time.get(p['time'] - LOOKBACK)
        for key, value in [('vwap_speed', 'vwap'), ('upper_speed', 'upper'), ('lower_speed', 'lower')]:
            p[key] = ((p[value] - prior[value]) / p['sigma']
                      if p['z'] is not None and prior is not None and prior[value] is not None else None)


def transitions(points, boundary):
    """Hysteresis state machine; gaps break continuity instead of inventing a crossing."""
    state = 0
    previous = None
    events = []
    for p in points:
        if previous is not None and p['time'] != previous + 60:
            state = 0
        previous = p['time']
        z = p['z']
        if z is None:
            state = 0
            continue
        side = 1 if z > boundary else -1 if z < -boundary else 0
        if side:
            if state and side != state:
                events.append({'time':p['time'], 'from':state, 'to':side, 'z':z})
            state = side
    return events


def longest_run(points, predicate):
    length = best = 0
    previous = None
    for p in points:
        if previous is not None and p['time'] != previous + 60:
            length = 0
        previous = p['time']
        length = length + 1 if p['z'] is not None and predicate(p) else 0
        best = max(best, length)
    return best


def measure(points):
    evaluation = [p for p in points if EVALUATE <= p['time'] < END]
    valid = [p for p in evaluation if p['z'] is not None]
    if not valid:
        return None
    net = valid[-1]['vwap'] - valid[0]['vwap']
    d = 1 if net > 0 else -1 if net < 0 else 0
    speed = [d * p['vwap_speed'] for p in valid if p['vwap_speed'] is not None]
    if not d or not speed:
        return None
    centers = transitions(evaluation, METHOD['center_crossing_hysteresis_sigma'])
    raw_centers = transitions(evaluation, 0)
    full = transitions(evaluation, METHOD['outer_threshold_sigma'])
    count = len(valid)
    band_valid = [p for p in valid if p['upper_speed'] is not None and p['lower_speed'] is not None]
    return {
        'direction':'long' if d == 1 else 'short', 'direction_sign':d,
        'evaluation_points':len(evaluation), 'valid_evaluation_points':count,
        'rail_net_sigma':d * net / valid[-1]['sigma'],
        'median_10m_speed':statistics.median(speed),
        'rail_direction_fraction':sum(s > 0 for s in speed) / len(speed),
        'both_bands_aligned_fraction':sum(d*p['upper_speed'] > 0 and d*p['lower_speed'] > 0 for p in band_valid) / len(band_valid) if band_valid else None,
        'outer_fraction':sum(d*p['z'] > 1 for p in valid) / count,
        'same_side_fraction':sum(d*p['z'] > 0 for p in valid) / count,
        'opposite_outer_fraction':sum(d*p['z'] < -1 for p in valid) / count,
        'center_crossings':len(centers), 'full_channel_traversals':len(full),
        'raw_center_crossings':len(raw_centers),
        'center_events':centers, 'traversal_events':full,
        'longest_outer_minutes':longest_run(evaluation, lambda p:d*p['z'] > 1),
        'longest_same_side_minutes':longest_run(evaluation, lambda p:d*p['z'] > 0),
        'center_near_minutes':sum(abs(p['z']) <= .15 for p in valid),
    }


def percentile(value, values):
    n = len(values)
    if n < 2:
        return .5
    less = sum(x < value and not math.isclose(x, value, rel_tol=1e-12, abs_tol=1e-12) for x in values)
    equal = sum(math.isclose(x, value, rel_tol=1e-12, abs_tol=1e-12) for x in values)
    # Midrank for ties, clamp provisional scores outside the reference cohort.
    return min(1., max(0., (less + max(0, equal-1)/2) / (n-1)))


def verify(all_data):
    # Independent batch weighted-moment check, excluding all pre/post-market bars.
    error_mean = error_sigma = 0.0
    for symbol, content in all_data.items():
        bars = content['bars']
        points = content['points']
        if not points or points[-1]['vwap'] is None:
            continue
        weight = sum(b['volume'] for b in bars)
        if not weight:
            continue
        expected = math.fsum((b['high']+b['low']+b['close'])/3 * b['volume'] for b in bars) / weight
        variance = math.fsum(b['volume']*((b['high']+b['low']+b['close'])/3 - expected)**2 for b in bars) / weight
        error_mean = max(error_mean, abs(expected-points[-1]['vwap']))
        error_sigma = max(error_sigma, abs(math.sqrt(variance)-points[-1]['sigma']))
        assert abs(expected-points[-1]['vwap']) < 1e-8
        assert abs(math.sqrt(variance)-points[-1]['sigma']) < 1e-8
    chosen = all_data['NASDAQ:QQQ']
    prefix_end = START + 120*60
    prefix = [b for b in chosen['source_bars'] if b['time'] <= prefix_end]
    a = calculate(prefix)[-1]
    b = next(p for p in chosen['points'] if p['time'] == prefix_end)
    assert all(a[k] == b[k] for k in ('ema3','vwap','sigma','z')), 'Future bars changed a past point'
    # EMA3 and VWAP coordinates should survive an affine change of price units.
    transformed = [{**b, **{k:7*b[k]+123 for k in ('open','high','low','close')}} for b in chosen['source_bars']]
    rescaled = calculate(transformed)
    last = rescaled[-1]
    assert math.isclose(last['z'], chosen['points'][-1]['z'], abs_tol=1e-8)
    synthetic = [{'time':START+i*60, 'open':p,'high':p,'low':p,'close':p,'volume':v} for i,(p,v) in enumerate([(1,1),(3,3),(5,0)])]
    known = calculate(synthetic)
    assert known[1]['ema3'] == 2 and known[2]['ema3'] == 3.5
    assert known[1]['vwap'] == 2.5 and math.isclose(known[1]['sigma'], math.sqrt(.75))
    assert known[2]['vwap'] == known[1]['vwap']
    extreme = {'time':START-60,'open':99999,'high':99999,'low':99999,'close':99999,'volume':9999999}
    assert calculate([extreme]+synthetic) == known
    gap = [{'time':START,'z':1.5},{'time':START+60,'z':0}, {'time':START+120,'z':-1.5}]
    assert len(transitions(gap,.1)) == len(transitions(gap,1)) == 1
    assert not transitions([gap[0],gap[-1]],.1), 'Gap manufactured a crossing'
    return {'weighted_batch_check_max_vwap_error':error_mean,
            'weighted_batch_check_max_sigma_error':error_sigma,
            'prefix_invariance':True,'price_affine_invariance':True,
            'hand_calculated_ema_and_weighted_variance':True,
            'extended_hours_excluded':True,'gap_does_not_invent_crossings':True}


def main():
    begin = time.perf_counter()
    audit = json.loads((SOURCE/'cache-audit.json').read_text())
    assert not audit['missing']
    (HERE/'series').mkdir(exist_ok=True)
    all_data, ranking = {}, []
    for file in sorted((SOURCE/'raw').glob('*_1m.json')):
        source = json.loads(file.read_text())
        symbol = source['symbol']
        assert source['date'] == METHOD['date'] and source['interval'] == 1
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        audited = next(x for x in audit['series'] if x['symbol']==symbol and x['interval']==1)
        assert digest == audited['sha256'], f'Source changed after audit: {symbol}'
        all_points = calculate(source['bars'])
        points = [p for p in all_points if START <= p['time'] < END]
        bars = [b for b in source['bars'] if START <= b['time'] < END and regular(b['time'])]
        add_speed(points)
        warmup = sum(p['time'] < START for p in all_points)
        missing = sorted(set(range(START, END, 60)) - {b['time'] for b in bars})
        row = {'symbol':symbol,'type':source['metadata'].get('type'),
               'rth_bars':len(bars),'warmup_bars':warmup,
               'missing_minutes':[clock(t).strftime('%H:%M') for t in missing],
               'source_sha256':digest, 'return_pct':100*(bars[-1]['close']/bars[0]['open']-1) if bars else None}
        metrics = measure(points)
        is_stock = row['type'] in ('stock','dr')
        row['eligible'] = bool(is_stock and not missing and warmup>=30 and metrics and metrics['valid_evaluation_points']==375)
        row['quality'] = 'complete' if not missing else 'incomplete'
        row['metrics'] = metrics
        if not row['eligible']:
            row['exclusion'] = 'benchmark_not_single_stock' if not is_stock else 'missing_or_invalid_1m_data'
        all_data[symbol] = {'points':points,'bars':bars,'source_bars':source['bars']}
        ranking.append(row)
        dump(HERE/'series'/file.name, {'symbol':symbol,'source_sha256':digest,
             'method_file':'../method.json', 'points':points})
    eligible = [r for r in ranking if r['eligible']]
    strengths = [max(0, r['metrics']['median_10m_speed']) for r in eligible]
    for row in ranking:
        m = row['metrics']
        if m is None:
            row['score'] = None
            continue
        m['rail_speed_percentile'] = percentile(max(0,m['median_10m_speed']),strengths)
        m['rail_component'] = m['rail_speed_percentile']*m['rail_direction_fraction']
        m['crossing_component'] = 1/(1+m['center_crossings']+2*m['full_channel_traversals'])
        row['score'] = 25*(m['rail_component']+m['outer_fraction']+m['same_side_fraction']+m['crossing_component'])
    eligible.sort(key=lambda r:(-r['score'],r['symbol']))
    for i,row in enumerate(eligible,1): row['rank'] = i
    top = eligible[:3]
    verification = verify(all_data)
    result = {'date':METHOD['date'],'method':METHOD,
              'universe':{'cached_symbols':len(ranking),'single_stocks':sum(r['type'] in ('stock','dr') for r in ranking),
                          'primary_complete_stocks':len(eligible),
                          'provisional_incomplete_stocks':sum(r['type'] in ('stock','dr') and not r['eligible'] for r in ranking)},
              'top_three':[r['symbol'] for r in top],
              'primary_ranking':eligible,
              'provisional_stocks':sorted([r for r in ranking if r['type'] in ('stock','dr') and not r['eligible']],key=lambda r:-(r['score'] or 0)),
              'benchmarks':[r for r in ranking if r['type'] not in ('stock','dr')],
              'calculation_seconds':time.perf_counter()-begin,'verification':verification}
    dump(HERE/'ranking.json',result)
    dump(HERE/'verification.json',verification)
    print(json.dumps({'universe':result['universe'],'seconds':result['calculation_seconds'],
                      'top':[{k:r[k] for k in ('symbol','score','metrics')} for r in top],
                      'provisional_top':[(r['symbol'],r['score']) for r in result['provisional_stocks'][:3]]},ensure_ascii=False,indent=2))
    plot(top,all_data)
    report(result)


def plot(top, all_data):
    os.environ.setdefault('MPLCONFIGDIR','/private/tmp/autotrade-ema3-matplotlib')
    os.environ.setdefault('XDG_CACHE_HOME','/private/tmp/autotrade-ema3-cache')
    import matplotlib
    matplotlib.use('Agg')
    from matplotlib import pyplot as plt, dates as mdates, font_manager
    font = '/System/Library/Fonts/Supplemental/Arial Unicode.ttf'
    if Path(font).exists():
        font_manager.fontManager.addfont(font)
        plt.rcParams['font.family'] = font_manager.FontProperties(fname=font).get_name()
    plt.rcParams.update({'axes.unicode_minus':False,'font.size':10,'axes.spines.top':False,'axes.spines.right':False})
    fig, axes = plt.subplots(3,3,figsize=(23,14),sharex=True)
    for row, axs in zip(top, axes):
        p = [p for p in all_data[row['symbol']]['points'] if EVALUATE <= p['time'] < END and p['z'] is not None]
        t = [clock(x['time']) for x in p]
        m = row['metrics']
        color = '#16976f' if m['direction']=='long' else '#d34e60'
        base = p[0]
        y = {key:[(x[key]-base['vwap'])/base['sigma'] for x in p] for key in ('ema3','vwap','upper','lower')}
        ax,bx,cx = axs
        ax.fill_between(t,y['lower'],y['upper'],color='#6b8eb4',alpha=.12,label='VWAP ±1σ')
        ax.plot(t,y['upper'],color='#9eb6cf',lw=.8)
        ax.plot(t,y['lower'],color='#9eb6cf',lw=.8)
        ax.plot(t,y['vwap'],color='#ca9b24',lw=1.8,label='VWAP 中线')
        ax.plot(t,y['ema3'],color=color,lw=1.1,label='EMA3(close)')
        ax.axhline(0,color='#a8adb6',lw=.8)
        ax.set_ylabel('相对 09:45 VWAP 的距离 / 09:45 σ')
        ax.set_title(f"#{row['rank']} {row['symbol'].split(':')[-1]} · {'多头' if m['direction']=='long' else '空头'} · {row['score']:.1f}分\n固定坐标：观察轨道的整体移动",loc='left',fontweight='bold',pad=12)
        z = [x['z'] for x in p]
        bx.axhspan(-1,1,color='#e9edf3',alpha=.9)
        bx.axhline(0,color='#c0951d',lw=1.6,label='中线 0')
        bx.axhline(1,color='#36a27b',lw=1.2,ls='--',label='上轨 +1')
        bx.axhline(-1,color='#d96872',lw=1.2,ls='--',label='下轨 −1')
        bx.plot(t,z,color=color,lw=1.15,label='EMA3 相对位置')
        bx.fill_between(t,z,1,where=[v>1 for v in z],color='#36a27b',alpha=.17)
        bx.fill_between(t,z,-1,where=[v<-1 for v in z],color='#d96872',alpha=.17)
        if m['center_events']:
            bx.scatter([clock(e['time']) for e in m['center_events']], [e['z'] for e in m['center_events']],c='#dc941e',s=23,zorder=5,label='跨中线确认')
        bx.set_ylim(min(-1.4,min(z)-.25),max(1.4,max(z)+.25))
        bx.set_ylabel('(EMA3 − 当前 VWAP) / 当前 σ')
        bx.set_title(f"动态坐标：外轨保持 {m['outer_fraction']:.1%}\n跨零 原始{m['raw_center_crossings']} / 确认{m['center_crossings']} · 整轨{m['full_channel_traversals']}",loc='left',fontweight='bold',pad=12)
        cx.plot(t,[x['upper_speed'] for x in p],color='#4aaf8b',lw=.8,alpha=.8,label='上轨推进')
        cx.plot(t,[x['lower_speed'] for x in p],color='#db7d89',lw=.8,alpha=.8,label='下轨推进')
        cx.plot(t,[x['vwap_speed'] for x in p],color='#3c70ae',lw=1.8,label='VWAP 推进')
        cx.axhline(0,color='#525e6e',lw=1)
        cx.set_ylabel('过去 10 分钟位移 / 当前 σ')
        cx.set_title(f"轨道推进：同向时间 {m['rail_direction_fraction']:.1%}\n中线净推进 {m['rail_net_sigma']:.2f} 个收盘 σ",loc='left',fontweight='bold',pad=12)
        for chart in axs:
            chart.grid(alpha=.15)
            chart.legend(loc='best',fontsize=8,framealpha=.85)
            chart.xaxis.set_major_locator(mdates.HourLocator(byhour=range(10,17),tz=ET))
            chart.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M',tz=ET))
            chart.tick_params(axis='x',labelbottom=True)
            chart.set_xlabel('美东时间 · K线开盘标签')
    fig.suptitle('2026-11-18｜一分钟 EMA3 × VWAP：趋势质量前三名',fontsize=20,fontweight='bold',y=.99)
    fig.text(.5,.955,'VWAP/标准差从09:30累计；09:45起评分和绘图。左：固定参考坐标；中：当前轨道坐标；右：10分钟归一化轨道位移。',ha='center',fontsize=12,color='#49596e')
    fig.text(.5,.014,'全日方向和排名为事后复盘；曲线本身仅使用各时刻已知数据。±1σ为轨道尺度，不代表价格概率或交易胜率。',ha='center',fontsize=11,color='#586477')
    fig.tight_layout(rect=(.005,.04,.995,.94),h_pad=3,w_pad=2)
    fig.savefig(HERE/'top-three-normalized.png',dpi=150,facecolor='white')
    fig.savefig(HERE/'top-three-normalized.svg',facecolor='white')
    plt.close(fig)
    # A readable inline view; the full nine-panel plot remains in the report.
    fig, axes=plt.subplots(3,1,figsize=(12,11),sharex=True)
    for row,ax in zip(top,axes):
        p=[p for p in all_data[row['symbol']]['points'] if EVALUATE<=p['time']<END and p['z'] is not None]
        m=row['metrics']
        t=[clock(x['time']) for x in p]
        z=[x['z'] for x in p]
        color='#16976f' if m['direction']=='long' else '#d34e60'
        ax.axhspan(-1,1,color='#e9edf3',alpha=.85)
        ax.axhline(0,color='#c0951d',lw=1.6)
        ax.axhline(1,color='#36a27b',lw=1.2,ls='--')
        ax.axhline(-1,color='#d96872',lw=1.2,ls='--')
        ax.plot(t,z,color=color,lw=1.4)
        ax.fill_between(t,z,1,where=[v>1 for v in z],color='#36a27b',alpha=.18)
        ax.fill_between(t,z,-1,where=[v<-1 for v in z],color='#d96872',alpha=.18)
        ax.set_title(f"#{row['rank']} {row['symbol'].split(':')[-1]}  {'多头' if m['direction']=='long' else '空头'}  |  外轨 {m['outer_fraction']:.1%}  |  中线净推进 {m['rail_net_sigma']:.2f}σ\n跨零：原始 {m['raw_center_crossings']} / 缓冲确认 {m['center_crossings']} 次；上下外轨完整穿越 {m['full_channel_traversals']} 次",loc='left',fontsize=12,pad=9)
        ax.set_ylabel('(EMA3 − VWAP) / σ')
        ax.set_ylim(min(-1.35,min(z)-.15),max(1.35,max(z)+.15))
        ax.xaxis.set_major_locator(mdates.HourLocator(byhour=range(10,17),tz=ET))
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M',tz=ET))
        ax.tick_params(axis='x',labelbottom=True)
        ax.grid(alpha=.15)
    fig.suptitle('2026-11-18｜EMA3 在 VWAP 轨道中的位置',fontsize=17,fontweight='bold',y=.985)
    fig.text(.5,.949,'中线=0，上轨=+1，下轨=−1；灰色为轨道内，彩色填充为轨道之外。',ha='center',fontsize=11)
    axes[-1].set_xlabel('美东时间 · 1分钟K线开盘标签（收盘后确认）')
    fig.text(.5,.015,'09:45–15:59 评分；跨零确认使用 ±0.1σ 缓冲。轨道净推进以收盘σ归一化。全日排名属于事后复盘。',ha='center',fontsize=10,color='#586477')
    fig.tight_layout(rect=(0,.035,1,.932),h_pad=2.3)
    fig.savefig(HERE/'relative-position.png',dpi=150,facecolor='white')
    plt.close(fig)


def report(result):
    def table(rows, provisional=False):
        out=''
        for r in rows:
            m=r['metrics']
            if m is None: continue
            out+=f"<tr><td>{r.get('rank','*')}</td><td>{html.escape(r['symbol'])}</td><td>{'多' if m['direction']=='long' else '空'}</td><td>{r['score']:.1f}</td><td>{m['rail_net_sigma']:.2f}σ</td><td>{m['median_10m_speed']:.4f}σ</td><td>{m['rail_direction_fraction']:.1%}</td><td>{m['outer_fraction']:.1%}</td><td>{m['same_side_fraction']:.1%}</td><td>{m['raw_center_crossings']}/{m['center_crossings']}</td><td>{m['full_channel_traversals']}</td><td>{m['longest_outer_minutes']}分</td><td>{r['rth_bars']}/390</td></tr>"
        header='<tr><th>排名</th><th>股票</th><th>方向</th><th>质量分</th><th>中线净推进</th><th>10分速度中位数</th><th>轨道同向率</th><th>外轨保持率</th><th>同侧保持率</th><th>跨零原始/确认</th><th>整轨穿越</th><th>最长外轨连续</th><th>分钟完整性</th></tr>'
        return '<table><thead>'+header+'</thead><tbody>'+out+'</tbody></table>'
    u=result['universe']
    doc=f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>EMA3 × VWAP 趋势复盘 · 2026-11-18</title>
    <style>body{{max-width:1650px;margin:32px auto;padding:0 25px;background:#f3f6fb;color:#22324a;font:16px/1.75 system-ui}}section{{background:white;border-radius:14px;padding:24px;margin:20px 0}}h1,h2{{color:#183451}}img{{width:100%}}table{{border-collapse:collapse;width:100%;font-size:13px}}th,td{{padding:8px;border-bottom:1px solid #e3e9f0;text-align:right;white-space:nowrap}}th:nth-child(2),td:nth-child(2){{text-align:left}}thead{{background:#edf3f9}}.scroll{{overflow:auto}}code{{background:#edf3f9;padding:3px 5px}}</style>
    <h1>一分钟 EMA3 × VWAP：昨日趋势质量复盘</h1><p>2026 年 11 月 18 日，美东常规盘。仅使用本地缓存；本次为研究分析，没有模拟成交，没有改动实盘。</p>
    <section><h2>样本与口径</h2><p>54 个股票池标的全部计算并保留每分钟数据。其中 44 个为个股/存托凭证；{u['primary_complete_stocks']} 个具有完整 390 根常规盘分钟线，进入主排名。{u['provisional_incomplete_stocks']} 个存在已知分钟缺口，单独列为暂定结果，不插值。7 个 ETF 和 3 个指数/商品作为参照，不参与个股前三选择。</p><p>EMA3 使用 1 分钟 close，α=0.5，盘前盘后排除，用此前常规盘数据预热、跨日延续。VWAP 使用 HLC3×成交量，自09:30累计；σ为同一成交量权重的总体标准差。它是分钟柱口径，不是逐笔成交精确 VWAP。</p><p>开盘前15分钟继续参与计算；评分和图形统一取09:45–15:59共375个收盘确认点。时间标签取K线开盘时间：例如10:00这一分钟的数据到10:01才完整已知。方向取09:45至收盘VWAP净位移方向，属于事后标签。</p></section>
    <section><h2>同一套归一化语言</h2><p><b>位置 Z=(EMA3−VWAP)/σ：</b>中线0，上轨+1，下轨−1。外轨保持率按多头Z&gt;1/空头Z&lt;−1统计；同侧保持率按多头Z&gt;0/空头Z&lt;0统计。</p><p><b>轨道10分钟速度=(当前VWAP−10分钟前VWAP)/当前σ：</b>不是归一化位置Z的变化。上轨和下轨用相同方式计算，因此能看出整体移动或仅仅变宽。中线净推进=(收盘VWAP−09:45VWAP)/收盘σ，再按趋势方向取正；这是全日描述，不是每分钟速度。速度中位数取方向对齐后的375个值。</p><p><b>跨中线：</b>从&gt;+0.1σ的稳定一侧到&lt;−0.1σ，或反向，计一次；中间缓冲区不反复计数。<b>整轨穿越：</b>从上轨外到下轨外，或反向，计一次。缺失/无效分钟中断状态，不连接出假穿越。保持率分母是评分区间有效分钟数，主排名均为375。</p><p><b>质量分=25×[轨道速度百分位×轨道同向率 + 外轨保持率 + 同侧保持率 + 1/(1+跨中线次数+2×整轨穿越次数)]。</b>速度百分位在完整个股中计算，四项等权，参数在查看本轮结果前固定。评分是探索性排序，不代表收益、概率或已验证的交易策略。含缺口的暂定分数只作参考。</p></section>
    <section><h2>前三名的归一化走势图</h2><p>左列固定09:45的VWAP为0、σ为1，显示真实轨道推进；中列以每分钟当前轨道为基准，显示EMA3在轨道内外的位置；右列分别显示VWAP与上下轨的10分钟归一化位移。右列零轴用于判断方向。左中列坐标基准不同，不能把两个纵轴数字直接相减。</p><img src="top-three-normalized.png" alt="前三名归一化走势图"><p><a href="top-three-normalized.svg">打开可放大的矢量图</a></p></section>
    <section><h2>完整个股主排名</h2><div class="scroll">{table(result['primary_ranking'])}</div></section>
    <section><h2>存在分钟缺口的暂定结果</h2><p>这些标的的盘中VWAP可能受到缺失成交量影响，穿越次数也可能少计。没有将缺失分钟作为横盘、零成交或未穿越处理，因此不直接与完整样本争夺前三。原始缺口已在上一级cache-audit.json记录并通过另一常规盘请求复查。</p><div class="scroll">{table(result['provisional_stocks'],True)}</div></section>
    <section><h2>复现与核对</h2><p>全量排名：ranking.json；每分钟EMA3、VWAP、上下轨、σ、Z和轨道速度：series/；方法：method.json；计算核对：verification.json。原始OHLCV继续保留在上一级raw/及ohlcv.sqlite3，文件SHA-256已复核。</p><p>离线执行：<code>/opt/anaconda3/bin/python3.11 exports/review-data/2026-11-18/vwap-ema3/research.py</code>。没有连接TV/TWS，没有调用任何下单组件。计算用时{result['calculation_seconds']:.2f}秒（不含绘图）。</p><p>已独立核对批量加权均值/方差、手算EMA3与加权方差、盘前排除、历史前缀不变性、价格单位变换不变性和缺口不制造穿越。研究数据只表示每分钟收盘状态，不能复现分钟内触价先后。</p></section></html>'''
    (HERE/'report.html').write_text(doc)


if __name__ == '__main__':
    main()
