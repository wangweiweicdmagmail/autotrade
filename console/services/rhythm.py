"""Accept complete minute snapshots for both display and admission. No broker access."""

import json
from .premarket_ranking import validate_premarket
from .boundary_ranking import validate_boundary
from .ema_vwap_ranking import validate_ema_vwap
from .session_range_ranking import MODEL as SESSION_RANGE_MODEL, validate_session_range
import math
from pathlib import Path
import threading
import time
import hashlib
from copy import deepcopy
from datetime import datetime
from zoneinfo import ZoneInfo

from execution.state_store import atomic_write


def _encoded(frame):
    return json.dumps(frame, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':'))


def _premarket_reason(frame, expected_symbols, now):
    stamp = frame['as_of']
    at = datetime.fromtimestamp(stamp-60, ZoneInfo('America/New_York'))
    session = frame['ranking_session']
    release = session.get('ready_after')
    generated = frame.get('generated_at')
    if (session.get('version') != 1 or session.get('cohort') != 'available'
            or at.weekday() >= 5 or not 240 <= at.hour*60+at.minute < 570
            or release != stamp+10 or not isinstance(generated, (int, float))
            or not math.isfinite(generated) or generated < release
            or now is not None and now < release):
        return '盘前本分钟正在收集，保留上一批榜单'
    universe = frame.get('universe')
    if (not isinstance(universe, list) or not universe or any(not isinstance(s, str) for s in universe)
            or len(set(universe)) != len(universe)
            or expected_symbols is not None and set(universe) != expected_symbols):
        return '等待当前盘前股票池声明'
    coverage, series = frame.get('coverage') or {}, frame['series']
    if (type(coverage.get('total')) is not int or coverage['total'] != len(universe)
            or coverage.get('received') != len(series) or not set(series) <= set(universe)):
        return '盘前股票池覆盖信息不一致'
    aligned = set()
    for symbol, row in series.items():
        if row.get('last_closed') == stamp-60 and sum(p[0] == stamp-60 for p in row['points']) == 1:
            aligned.add(symbol)
    missing = coverage.get('missing')
    if (not aligned or type(coverage.get('aligned')) is not int or coverage['aligned'] != len(aligned)
            or not isinstance(missing, list) or len(missing) != len(set(missing))
            or set(missing) != set(universe)-aligned):
        return '等待盘前有效收盘分钟及准确缺数清单'
    pending = {r.get('symbol') for r in frame['scoring']['pending'] if isinstance(r, dict)}
    ranked = frame.get('ranks') or []
    if len({r.get('symbol') for r in ranked}) != len(ranked):
        return '盘前候选重复'
    for rank in ranked:
        symbol = rank.get('symbol')
        if symbol not in aligned or series[symbol].get('issue') or symbol in pending or rank.get('ready') is not True:
            return '等待盘前候选行情与指标齐备'
    return ''


# Observation references never belong to the stock scoring universe.
_RANKING_REFERENCES = frozenset(('CAPITALCOM:NAS100','CAPITALCOM:SPX500','BLACKBULL:WTI',
    'NASDAQ:QQQ','AMEX:SPY','NASDAQ:SMH','AMEX:XLB','AMEX:XLP','AMEX:XLU','AMEX:XLV'))


def _cohort_reason(frame):
    """Validate the common source cohort and explicit premarket-reference exclusions."""
    cohort = frame.get('ranking_cohort')
    if cohort is None:  # Verified historical caches keep their original contract.
        return ''
    if (not isinstance(cohort, dict) or type(cohort.get('version')) is not int or cohort['version'] != 1
            or cohort.get('policy') != 'exclude_confirmed_minute_gaps_v1'):
        return '缺数排除清单版本无效'
    universe = frame.get('universe')
    adaptive_pre = (frame.get('scoring') or {}).get('model') == SESSION_RANGE_MODEL and frame['ranking_cycle']['phase'] == 'premarket'
    if (not isinstance(universe, list) or any(not isinstance(s,str) for s in universe)
            or len(set(universe)) != len(universe) or (not set(frame['series']) <= set(universe) if adaptive_pre else set(universe) != set(frame['series']))):
        return '缺数排除清单与订阅股票池不一致'
    at = datetime.fromtimestamp(frame['as_of']-60, ZoneInfo('America/New_York'))
    opening = int(at.replace(hour=9,minute=30,second=0,microsecond=0).timestamp())
    expected = []
    for symbol in sorted(set(universe)-_RANKING_REFERENCES):
        row = frame['series'].get(symbol, {})
        if row.get('issue') != 'minute_gap':
            continue
        times = {p[0] for p in row['points']}
        missing = [t for t in range(opening, int(frame['as_of']), 60) if t not in times]
        if not missing:
            return '缺数排除缺少真实分钟缺口证据'
        expected.append({'symbol':symbol,'reason':'minute_gap','missing_minutes':missing})
    if cohort.get('excluded') != expected:
        return '缺数排除清单与原始分钟缺口不一致'
    eligible = sorted(set(universe)-_RANKING_REFERENCES-{r['symbol'] for r in expected})
    if adaptive_pre:
        eligible = [s for s in eligible if frame['series'].get(s, {}).get('last_closed') == frame['as_of']-60]
    if cohort.get('eligible') != eligible:
        return '三个排行榜的有效股票池不一致'
    for variant in [frame, *(frame.get('sortings') or {}).values()]:
        scoring = variant.get('scoring') or {}
        current_eligible = eligible
        if scoring.get('model') == SESSION_RANGE_MODEL:
            unavailable = {r['symbol'] for r in scoring.get('excluded', [])}
            current_eligible = [s for s in eligible if s not in unavailable]
        if scoring.get('model') == 'premarket_midpoint_position_1m_v1':
            unavailable = validate_premarket(frame, variant)
            current_eligible = [s for s in eligible if s not in unavailable]
        pending = scoring.get('pending')
        if (scoring.get('eligible') != len(current_eligible) or not isinstance(pending,list)
                or scoring.get('ready') != len(current_eligible)-len(pending)
                or any(not isinstance(r,dict) or r.get('symbol') not in current_eligible for r in pending)
                or len({r['symbol'] for r in pending}) != len(pending)):
            return '有效股票池评分尚未齐备'
        members = [r.get('symbol') for r in variant.get('ranks',[])]
        members += [r.get('symbol') for rows in (variant.get('rankings') or {}).values() for r in rows]
        members += [s for positions in (variant.get('rank_positions') or {}).values() for s in positions]
        if any(s not in current_eligible for s in members):
            return '缺数股票不得进入排行榜'
    return ''


def _batch_reason(frame, expected_symbols=None, *, now=None, market_session=None, allow_legacy_ema=False):
    """One acceptance contract shared by the API and execution admission reader."""
    as_of = frame.get('as_of')
    if (isinstance(as_of, bool) or not isinstance(as_of, (int, float))
            or not math.isfinite(as_of) or as_of <= 0 or as_of % 60):
        return '等待完整的一分钟收盘时刻'
    scoring = frame.get('scoring')
    adaptive = isinstance(scoring, dict) and scoring.get('model') == SESSION_RANGE_MODEL
    if (not isinstance(scoring, dict) or not (scoring.get('model') == 'opening15_midpoint_v7' and type(scoring.get('version')) is int and scoring['version'] == 7 or adaptive and type(scoring.get('version')) is int and scoring['version'] == 8)
            or scoring.get('stock_session') not in ('regular','extended')
            or market_session is not None and scoring.get('stock_session') != market_session):
        return '等待重建开盘小区间位置榜单'
    pending = scoring.get('pending')
    if not isinstance(pending, list):
        raise ValueError('候选评分就绪字段无效')
    premarket = isinstance(frame.get('ranking_session'), dict) and frame['ranking_session'].get('phase') == 'premarket'
    if premarket:
        if not adaptive:
            return '盘前指标预热中；小区间与ST榜单09:45起按完整批次发布'
        reason = _premarket_reason(frame, expected_symbols, now)
        if reason:
            return reason
    if pending and any(r.get('reason')=='opening_range_forming' for r in pending if isinstance(r,dict)):
        n=max((r.get('completed_minutes',0) for r in pending if isinstance(r,dict)),default=0)
        return f'小区间形成中，已收盘{int(n)}/15分钟；09:45起发布榜单，手动开仓另按时间开关检查'
    if pending:
        names = ', '.join(str(r.get('symbol', '未知')) for r in pending[:4] if isinstance(r, dict))
        return f"评分数据 {scoring.get('ready', 0)}/{scoring.get('eligible', 0)}，等待 {names}"
    coverage = frame.get('coverage')
    if (not isinstance(coverage, dict) or type(coverage.get('total')) is not int
            or coverage['total'] <= 0 or type(coverage.get('aligned')) is not int
            or not premarket and (coverage['aligned'] != coverage['total'] or coverage.get('missing') != [])):
        return '等待一分钟收盘数据收齐'
    series = frame['series']
    if not premarket and (len(series) != coverage['total'] or expected_symbols is not None and set(series) != expected_symbols):
        return '等待当前订阅股票池的一分钟收盘数据收齐'
    for row in ([] if premarket else series.values()):
        stamp = row.get('last_closed')
        if (isinstance(stamp, bool) or not isinstance(stamp, (int, float))
                or not math.isfinite(stamp) or stamp + 60 != as_of
                or sum(p[0] == stamp for p in row['points']) != 1):
            return '等待全部标的对齐同一分钟收盘'
    cohort_reason = _cohort_reason(frame)
    if cohort_reason:
        return cohort_reason
    variants=frame.get('sortings') or {}
    if adaptive and premarket and 'ema_vwap' not in variants and not allow_legacy_ema:
        return '等待盘前EMA9趋势保持v4完整批次，旧版缓存仅供查看'
    for key, variant in variants.items():
        score=variant.get('scoring') or {}
        if score.get('pending'):
            names=', '.join(str(r.get('symbol','未知')) for r in score['pending'][:4])
            label={'st_consistency':'ST同向计数','dc_breakout':'DC持续突破','premarket_position':'盘前高低点','opening_boundary':'小区间边界','ema_vwap':'EMA9／VWAP'}[key]
            return f"{label} {score.get('ready',0)}/{score.get('eligible',0)}，等待 {names}"
        if key == 'ema_vwap' and score.get('version') in (1, 2, 3) and not allow_legacy_ema:
            return '等待EMA9趋势保持v4完整批次，旧版缓存仅供查看'
    return ''


def _freeze(frame):
    frame = deepcopy(frame)
    as_of = frame['as_of']
    for row in frame['series'].values():
        row['points'] = [p for p in row['points'] if p[0] + 60 <= as_of]
        row['events'] = [e for e in row.get('events', []) if e['time'] + 60 <= as_of]
        td = row.get('td')
        if isinstance(td, dict) and isinstance(td.get('counts'), list):
            td['counts'] = [p for p in td['counts'] if isinstance(p, list) and len(p) == 2
                and all(isinstance(v, (int, float)) and math.isfinite(v) for v in p) and p[0] + 60 <= as_of]
    return frame


def _validate(frame):
    if not isinstance(frame, dict) or frame.get("version") != 1:
        raise ValueError("联动行情缓存版本不匹配")
    if not isinstance(frame.get("series"), dict) or not isinstance(frame.get("beta"), list):
        raise ValueError("联动行情缓存结构不完整")
    if not isinstance(frame.get("as_of"), (int, float)) or not math.isfinite(frame["as_of"]):
        raise ValueError("联动行情确认时间无效")
    if not isinstance(frame.get("columns"), list) or not isinstance(frame.get("ranks"), list):
        raise ValueError("联动行情缓存字段不完整")
    for row in frame["series"].values():
        if not isinstance(row, dict) or not isinstance(row.get("points"), list):
            raise ValueError("联动行情序列无效")
        for p in row["points"]:
            if not isinstance(p, list) or len(p) != 11 or not isinstance(p[0], (int, float)):
                raise ValueError("联动行情K线字段无效")
        if not isinstance(row.get("events", []), list) or any(
            not isinstance(e, dict) or not isinstance(e.get("time"), (int, float))
            for e in row.get("events", [])
        ):
            raise ValueError("联动行情事件字段无效")
    if any(not isinstance(r, dict) or r.get("symbol") not in frame["series"] for r in frame["ranks"]):
        raise ValueError("联动行情候选字段无效")

    views=frame.get('rankings')
    if views is not None:
        if not isinstance(views,dict) or set(views)!={'mixed','long','short'} or views['mixed']!=frame['ranks']:
            raise ValueError('方向榜与混合榜契约不一致')
        for view,rows in views.items():
            if not isinstance(rows,list) or len(rows)>10 or len({r.get('symbol') for r in rows if isinstance(r,dict)})!=len(rows):
                raise ValueError('方向榜名单无效')
            for i,r in enumerate(rows):
                if not isinstance(r,dict) or r.get('symbol') not in frame['series'] or r.get('rank')!=i+1:
                    raise ValueError('方向榜名次无效')
                if view!='mixed' and r.get('direction_sign')!=(1 if view=='long' else -1):
                    raise ValueError('方向榜方向无效')

    positions = frame.get('rank_positions')
    if positions is not None:
        if not isinstance(positions, dict) or views is None or positions.keys() != views.keys():
            raise ValueError('全池名次视图无效')
        for view, by_symbol in positions.items():
            if (not isinstance(by_symbol, dict)
                    or any(symbol not in frame['series'] or type(rank) is not int
                           for symbol, rank in by_symbol.items())
                    or set(by_symbol.values()) != set(range(1, len(by_symbol) + 1))):
                raise ValueError('全池名次无效')
            top = sorted((rank, symbol) for symbol, rank in by_symbol.items() if rank <= 10)
            if top != [(row['rank'], row['symbol']) for row in views[view]]:
                raise ValueError('全池名次与前十榜不一致')

    if (frame.get('scoring') or {}).get('model') == SESSION_RANGE_MODEL:
        validate_session_range(frame)

    variants=frame.get('sortings')
    if variants is not None:
        if not isinstance(variants,dict) or not variants or not set(variants)<={'st_consistency','dc_breakout','premarket_position','opening_boundary','ema_vwap'}:
            raise ValueError('候选排序算法声明无效')
        at=datetime.fromtimestamp(frame['as_of']-60,ZoneInfo('America/New_York'))
        opening=int(at.replace(hour=9,minute=30,second=0,microsecond=0).timestamp())
        for key, variant in variants.items():
            if not isinstance(variant,dict):raise ValueError('候选排序结构无效')
            score=variant.get('scoring') or {}
            if key in ('premarket_position','opening_boundary','ema_vwap'):
                {'premarket_position':validate_premarket,'opening_boundary':validate_boundary,'ema_vwap':validate_ema_vwap}[key](frame,variant)
                child={**frame,**variant};child.pop('sortings',None)
                _validate(child)
                continue
            common=(type(score.get('version')) is int and score['version'] in ((1,) if key=='st_consistency' else (1,2,3)) and score.get('interval_seconds')==60
                and score.get('stock_session') in ('regular','extended')
                and score.get('stock_session')==(frame.get('scoring') or {}).get('stock_session')
                and isinstance(score.get('pending'),list))
            st=key=='st_consistency'
            model=('st_direction_count_1m_v1' if st else 'dc_breakout_count_1m_v1' if score.get('version')==1 else 'dc_breakout_count_position_1m_v2' if score.get('version')==2 else 'dc_breakout_count_position_1m_v3')
            source='pinets:'+key
            params=(score.get('atr_period')==10 and score.get('multiplier')==3 if st else
                    score.get('channel_length')==60 and score.get('window_minutes')==10)
            if not common or score.get('model')!=model or score.get('source')!=source or not params:
                raise ValueError(('ST同向' if st else 'DC突破')+'排序参数或版本无效')
            child={**frame,**variant};child.pop('sortings',None)
            _validate(child)
            for rows in (variant.get('rankings') or {}).values():
                for row in rows:
                    if (row.get('bar_time')!=frame['as_of']-60 or row.get('confirmed_at')!=frame['as_of']
                            or row.get('opening_start')!=opening or row.get('source')!=source):
                        raise ValueError('候选计数不属于当前确认分钟')
                    if st:
                        count=row.get('st_count');n=row.get('st_bars')
                        if (type(count) is not int or not count or type(n) is not int or n!=abs(count)
                                or row.get('score')!=n or row.get('direction_sign')!=(1 if count>0 else -1)
                                or row.get('streak_start')!=frame['as_of']-60-(n-1)*60 or row['streak_start']<opening):
                            raise ValueError('ST同向计数不属于当日连续区间')
                    else:
                        n=min(10,int((frame['as_of']-opening)/60));start=frame['as_of']-n*60
                        count=row.get('dc_count');direction=row.get('direction_sign');run=row.get('dc_run')
                        last=row.get('dc_last_at');first=row.get('dc_first_at')
                        up=row.get('dc_up_count');down=row.get('dc_down_count')
                        if (type(count) is not int or not (0 if score['version']==3 else 1)<=count<=n or row.get('score')!=count or direction not in (-1,1)
                                or any(type(v) is not int or not 0<=v<=n for v in (up,down))
                                or count!=(up if direction==1 else down) or count!=max(up,down)
                                or type(run) is not int or not 0<=run<=int((frame['as_of']-opening)/60)
                                or (count>0 and (type(last) is not int or last%60 or not start<=last<frame['as_of']
                                    or type(first) is not int or first%60 or not opening<=first<=last))
                                or (count==0 and (last is not None or run!=0 or first is not None and
                                    (type(first) is not int or first%60 or not opening<=first<frame['as_of'])))
                                or run>0 and (last!=frame['as_of']-60 or count<min(n,run))
                                or row.get('window_start')!=start or row.get('window_bars')!=n):
                            raise ValueError('DC突破计数或时间窗口无效')
                        if score['version']>=2:
                            close=row.get('direction_price');upper=row.get('dc_upper');lower=row.get('dc_lower')
                            position=row.get('dc_position');strength=row.get('dc_position_strength')
                            values=(close,upper,lower,position,strength)
                            if (any(type(v) not in (int,float) or not math.isfinite(v) for v in values)
                                    or not 0<lower<upper or not lower<=close<=upper or abs(position)>1+1e-7
                                    or abs(position-(close-(upper+lower)/2)/((upper-lower)/2))>1e-7
                                    or abs(strength-position*direction)>1e-7
                                    or close!=frame['series'][row['symbol']]['points'][-1][7]):
                                raise ValueError('DC相对位置与本分钟通道价格不一致')
                            if count==0 and direction!=(1 if position>0 else -1 if position<0 else 0):
                                raise ValueError('DC零次补位方向与区间位置不一致')


class MarketRhythmReader:
    def __init__(self, path: Path, *, symbols=None, market_session=None, adaptive_required=False):
        self.adaptive_required = adaptive_required
        if market_session not in (None, "regular", "extended", "24h"):
            raise ValueError("榜单股票时段必须为regular或extended")
        self.market_session = market_session
        self.path = path
        self.accepted_path = path.with_name(path.stem + '.accepted.json')
        self.expected_symbols = set(symbols) if symbols is not None else None
        self._lock = threading.Lock()
        self._stamp = None
        self._frame = None
        self._accepted = None
        self._accepted_id = None
        self._accepted_at = None
        self._restored = False
        self._display_cache = None
        self._display_cache_id = None
        self._display_cache_at = None
        self._loaded_from_disk = False

    def _restore(self):
        if self._restored:
            return
        try:
            saved = json.loads(self.accepted_path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            self._restored = True
            return
        if (not isinstance(saved, dict) or type(saved.get('version')) is not int
                or saved['version'] != 1 or not isinstance(saved.get('frame'), dict)):
            raise ValueError('已接纳榜单快照版本无效')
        frame = saved['frame']
        _validate(frame)
        identity = hashlib.sha256(_encoded(frame).encode()).hexdigest()
        if identity != saved.get('id'):
            raise ValueError('已接纳榜单快照校验失败')
        # An older score/session is a different model, not a damaged ledger.
        # Leave its cache on disk until a valid new-model batch is accepted.
        score=frame.get('scoring') or {}
        if (score.get('model') in ('ema9_15m_v3','vwap_z_v4','vwap_close_z_v5','vwap_open_ema5_v6')
                or score.get('model')=='opening15_midpoint_v7' and score.get('version')==7
                and score.get('stock_session') not in ('regular','extended')):
            self._restored=True
            return
        # Keep verified old-universe evidence for display, without granting entry.
        if _batch_reason(frame, now=saved.get('accepted_at'), allow_legacy_ema=True):
            raise ValueError('已接纳榜单快照不完整')
        self._display_cache, self._display_cache_id = frame, identity
        self._display_cache_at = saved.get('accepted_at')
        self._loaded_from_disk = True
        if ((self.expected_symbols is None or set(frame.get('universe') or frame['series']) == self.expected_symbols)
                and (self.market_session is None or score.get('stock_session') == self.market_session)
                and ((frame.get('sortings') or {}).get('ema_vwap', {}).get('scoring') or {}).get('version') not in (1, 2, 3)
                and not (score.get('model') == SESSION_RANGE_MODEL
                    and (frame.get('ranking_cycle') or {}).get('phase') == 'premarket'
                    and 'ema_vwap' not in (frame.get('sortings') or {}))
                and (not self.adaptive_required or score.get('model') == SESSION_RANGE_MODEL)):
            self._accepted, self._accepted_id = frame, identity
            self._accepted_at = saved.get('accepted_at')
        self._restored = True

    def _accept(self, frame, now):
        frozen = _freeze(frame)
        identity = hashlib.sha256(_encoded(frozen).encode()).hexdigest()
        saved = {'version': 1, 'id': identity, 'accepted_at': now, 'frame': frozen}
        # Publish only after durable atomic replacement. Never expose an uncommitted selection.
        atomic_write(self.accepted_path, _encoded(saved))
        self._accepted, self._accepted_id, self._accepted_at = frozen, identity, now
        self._display_cache, self._display_cache_id, self._display_cache_at = frozen, identity, now
        self._loaded_from_disk = False

    def read(self, symbol: str = "", *, watch: str = "", now=None, latest_only=False):
        now = time.time() if now is None else now
        with self._lock:
            source_error = ''
            try:
                self._restore()
            except (OSError, ValueError, TypeError) as error:
                return {"status": "error", "message": f"已接纳榜单缓存读取失败：{error}", "tracks": [], "ranks": []}
            try:
                stat = self.path.stat()
                stamp = (stat.st_mtime_ns, stat.st_size)
                if stamp != self._stamp:
                    if stat.st_size > 16 * 1024 * 1024:
                        raise ValueError("联动行情缓存超出大小限制")
                    frame = json.loads(self.path.read_text(encoding="utf-8"))
                    _validate(frame)
                    self._frame, self._stamp = frame, stamp
            except FileNotFoundError:
                self._stamp = None
                if self._accepted is None and self._display_cache is None:
                    return {"status": "waiting", "message": "等待一分钟收盘数据；首次加载需完成行情订阅", "tracks": [], "ranks": []}
                self._frame = {'as_of': 0, 'coverage': {}, 'scoring': {}}
            except (OSError, ValueError, TypeError) as error:
                if self._display_cache is None:
                    return {"status": "error", "message": f"联动行情缓存读取失败：{error}", "tracks": [], "ranks": []}
                source_error = f"新行情缓存读取失败：{error}；显示已校验缓存"
                self._frame = {'as_of': 0, 'coverage': {}, 'scoring': {}}
                self._stamp = None
            frame = self._frame
            as_of = frame.get("as_of") or 0
            if not as_of and self._accepted is None and self._display_cache is None:
                return {"status": "waiting", "message": "正在订阅一分钟行情，等待首批收盘数据", "tracks": [], "ranks": []}
            if as_of > now:
                return {"status": "error", "message": "联动行情确认时间晚于当前时间", "tracks": [], "ranks": []}
            try:
                reason = source_error or ('等待五分钟区间切换榜单，旧榜仅供查看' if self.adaptive_required and (frame.get('scoring') or {}).get('model') != SESSION_RANGE_MODEL else '') or _batch_reason(frame, self.expected_symbols, now=now, market_session=self.market_session)
                previous = self._accepted or self._display_cache or {}
                missing_algorithms = set(previous.get('sortings') or {}) - set(frame.get('sortings') or {})
                if (frame.get('scoring') or {}).get('model') == SESSION_RANGE_MODEL:
                    missing_algorithms &= set(frame['ranking_cycle']['active_sortings'])
                if not reason and missing_algorithms:
                    labels={'st_consistency':'ST同向计数','dc_breakout':'DC持续突破','premarket_position':'盘前高低点','opening_boundary':'小区间边界','ema_vwap':'EMA9／VWAP'}
                    reason='等待'+ '、'.join(labels[k] for k in sorted(missing_algorithms))+'同分钟完整批次，保留上一批'
                # Adding the observer is a schema upgrade, not a same-minute rank revision.
                # Upgrade once at the same cutoff only when the old position board and
                # every current candle are identical; never reshuffle legacy membership.
                old_sorts=(self._accepted or {}).get('sortings') or {}
                new_sorts=frame.get('sortings') or {}
                old_dc=(old_sorts.get('dc_breakout') or {}).get('scoring') or {}
                new_dc=(new_sorts.get('dc_breakout') or {}).get('scoring') or {}
                dc_upgrade=(new_dc.get('version') in (2,3) and old_dc.get('version') in (1,2)
                    and new_dc.get('version')>old_dc.get('version')
                    and old_sorts.keys()==new_sorts.keys()
                    and all(new_sorts.get(k)==v for k,v in old_sorts.items() if k!='dc_breakout'))
                added_sort=(set(new_sorts)>set(old_sorts) and all(new_sorts.get(k)==v for k,v in old_sorts.items()))
                policy_upgrade = (self._accepted is not None and as_of == self._accepted['as_of'] and (frame.get('scoring') or {}).get('model') == SESSION_RANGE_MODEL and (self._accepted.get('scoring') or {}).get('model') != SESSION_RANGE_MODEL)
                upgrade = policy_upgrade or bool(self._accepted is not None and as_of == self._accepted['as_of']
                    and (added_sort or dc_upgrade)
                    and all(frame.get(k) == self._accepted.get(k)
                            for k in ('scoring','ranks','rankings','rank_positions'))
                    and all(row['points'][-1:] == self._accepted['series'].get(symbol,{}).get('points',[])[-1:]
                            for symbol,row in frame['series'].items()))
                baseline = self._accepted or self._display_cache
                if not reason and (baseline is None or as_of > baseline['as_of'] or upgrade
                                   or self._accepted is None and as_of == baseline['as_of']):
                    self._accept(frame, now)
            except (OSError, ValueError, TypeError) as error:
                return {'status': 'error', 'message': f'榜单快照接纳失败：{error}', 'tracks': [], 'ranks': []}
            progress = {'waiting': bool(reason), 'as_of': as_of, 'coverage': deepcopy(frame.get('coverage')),
                        'scoring': deepcopy(frame.get('scoring')), 'message': reason,
                        'ranking_cohort': deepcopy(frame.get('ranking_cohort')),
                        'sortings': {key: {'scoring': deepcopy(value.get('scoring') or {})}
                                     for key, value in (frame.get('sortings') or {}).items()},
                        'minute_repair': deepcopy(frame.get('minute_repair') or {})}
            if self._accepted is not None and as_of and not source_error and as_of < self._accepted['as_of']:
                progress.update(waiting=True, message='源批次回退，保留已接纳榜单')
            if self._accepted is None and self._display_cache is None:
                return {'status': 'waiting', 'message': reason, 'batch_progress': progress, 'tracks': [], 'ranks': []}
            display_only = self._accepted is None or bool(source_error)
            frame = self._accepted or self._display_cache
            snapshot_id = self._accepted_id or self._display_cache_id
            snapshot_at = self._accepted_at if self._accepted is not None else self._display_cache_at
            universe_matches = self.expected_symbols is None or set(frame.get('universe') or frame['series']) == self.expected_symbols
            session_matches = self.market_session is None or frame['scoring'].get('stock_session') == self.market_session
            cache_active = display_only or self._loaded_from_disk or bool(progress['waiting'])
            cache_reason = ''
            if cache_active:
                cache_reason = (source_error or '后台正在补齐行情，暂时显示上一份完整榜单') if universe_matches else '股票池已变更，缓存仅供查看，等待新股票池完整批次'
            if cache_active and not session_matches:
                cache_reason = '行情时段已变更，缓存仅供查看，等待新时段完整批次'
            as_of = frame['as_of']
            if as_of > now:
                return {'status': 'error', 'message': '已接纳榜单确认时间晚于当前时间', 'tracks': [], 'ranks': []}
            scoring = frame['scoring']
            available = [s for s in frame["series"] if s not in frame["beta"]]
            ranks = deepcopy((frame.get("ranks") or [])[:10])
            ranked_symbols = [r["symbol"] for r in ranks]
            watched = list(dict.fromkeys(s for s in watch.split(",")[:10] if s in available))
            alternate_symbols=[r['symbol'] for variant in (frame.get('sortings') or {}).values()
                for rows in (variant.get('rankings') or {}).values() for r in rows]
            selected = symbol if symbol in [*frame["beta"], *ranked_symbols, *watched,*alternate_symbols] else next(iter(ranked_symbols), "")
            tracks = []
            slots = [("beta", ticker, None) for ticker in frame["beta"]]
            slots.extend(("candidate", ranks[i]["symbol"] if i < len(ranks) else "", i + 1) for i in range(10))
            base_count = len(slots)
            slots.extend(("watch", ticker, None) for ticker in watched if ticker not in ranked_symbols)
            ranked_views=deepcopy(frame.get("rankings") or {"mixed":ranks,"long":[],"short":[]})
            extra_symbols=list(dict.fromkeys(r["symbol"] for rows in [*ranked_views.values(),*[rows for v in (frame.get("sortings") or {}).values() for rows in v.get("rankings",{}).values()]] for r in rows if r["symbol"] not in ranked_symbols and r["symbol"] not in watched))
            watch_end=len(slots)
            slots.extend(("ranking",ticker,None) for ticker in extra_symbols)
            for role, ticker, rank in slots:
                row = frame["series"].get(ticker) or {"symbol": ticker, "points": [], "events": [], "issue": "missing_data"}
                metrics = next((r for r in ranks if r["symbol"] == ticker), {})
                td = row.get("td")
                if isinstance(td, dict) and isinstance(td.get("counts"), list):
                    td = {**td, "counts": [p for p in td["counts"] if isinstance(p, list) and len(p) == 2
                        and isinstance(p[0], (int, float)) and math.isfinite(p[0]) and p[0] + 60 <= as_of]}
                else:
                    td = None
                points = [p for p in row["points"] if p[0] + 60 <= as_of]
                if latest_only:
                    points = points[-1:]
                    if td:
                        td['counts'] = [p for p in td['counts'] if p[0] == as_of-60]
                tracks.append({**row, "points": points,
                    "td": td,
                    "events": [] if latest_only else [e for e in row.get("events", []) if e["time"] + 60 <= as_of],
                    "role": role, "rank": rank, "score": metrics.get("score"),
                    "direction_sign": metrics.get("direction_sign", next((p[10] for p in reversed(row["points"])
                        if p[0] + 60 <= as_of), 0)),
                    "is_beta": role == "beta", "aligned": (row.get("last_closed") or 0) + 60 == as_of})
            result = {"status": "cached" if display_only else "ready", "day": frame.get("day"), "as_of": as_of,
                "message": cache_reason,
                "cache_display": {"active": cache_active, "display_only": display_only,
                    "reason": cache_reason, "universe_matches": universe_matches, "session_matches": session_matches,
                    "day": frame.get('day'), "as_of": as_of, "accepted_at": snapshot_at},
                "ranking_session": deepcopy(frame.get('ranking_session')),
                "ranking_cohort": deepcopy(frame.get('ranking_cohort')),
                **({"ranking_cycle": deepcopy(frame["ranking_cycle"])} if frame.get("ranking_cycle") else {}),
                "ranking_batch_id": frame.get('ranking_batch_id'),
                "ranking_snapshot": {'version': 1, 'id': snapshot_id, 'as_of': as_of,
                                     'day': frame.get('day'), 'accepted_at': snapshot_at},
                "batch_progress": progress,
                "scoring": deepcopy(scoring),
                "generated_at": frame.get("generated_at"), "age_seconds": max(0, now - as_of),
                "columns": list(frame["columns"]), "coverage": deepcopy(frame.get("coverage")),
                "selected": selected, "symbols": sorted(available), "ranks": ranks,
                "tracks": tracks[:base_count],
                "watch_tracks": tracks[base_count:watch_end], "ranking_tracks":tracks[watch_end:],
                "rankings":ranked_views, "rank_positions":frame.get('rank_positions'), "sortings":deepcopy(frame.get('sortings') or {}), "revision": snapshot_id}
            return deepcopy(result)
