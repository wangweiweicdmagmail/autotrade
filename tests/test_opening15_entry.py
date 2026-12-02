"""Opening trial changes time gating only; fixtures never contact live services."""
from datetime import datetime
from unittest.mock import AsyncMock
import pytest
import config
from execution.entry_window import entry_window_state
from execution.entry_admission import manual_snapshot,check_manual_entry,candidate_snapshot
from .test_candidate_entry_admission import market,SYM
from .test_risk_exposure import make_mgr
from .conftest import run
from .test_manual_market_direction import manual_market
from .confirmed_minute_helpers import minute_data


def stamp(value):return datetime.fromisoformat(value).timestamp()

@pytest.mark.parametrize('day,offset',[('2026-10-07','-04:00'),('2026-11-19','-05:00')])
@pytest.mark.parametrize('clock,phase,allowed',[('09:29:59','premarket',False),('09:30:00','opening_15m',True),
 ('09:31:05','opening_15m',True),('09:44:59','opening_15m',True),('09:45:00','regular_after_15m',True),('16:00:00','afterhours',False)])
def test_enabled_time_gate_and_research_label_follow_eastern_time(day,offset,clock,phase,allowed,monkeypatch):
 monkeypatch.setattr(config,'OPENING_15M_ENTRY_ENABLED',True)
 now=stamp(day+'T'+clock+offset);state=entry_window_state(now)
 assert state['phase']==phase and state['allowed'] is allowed
 assert manual_snapshot(market(now=now),now)['ready'] is allowed
 assert state['entry_start']=='09:30'


def test_disabled_trial_restores_the_original_fifteen_minute_gate(monkeypatch):
 monkeypatch.setattr(config,'OPENING_15M_ENTRY_ENABLED',False)
 now=stamp('2026-11-19T09:44:59-05:00')
 assert not manual_snapshot(market(now=now),now)['ready']
 assert entry_window_state(now)['entry_start']=='09:45'
 later=stamp('2026-11-19T09:45:00-05:00')
 assert manual_snapshot(market(now=later),later)['ready']

@pytest.mark.parametrize('side,sign',[('long',1),('short',-1)])
def test_before_0945_direction_and_fresh_quote_are_still_required(side,sign):
 now=stamp('2026-11-19T09:31:05-05:00');prices=market(sign,now=now)
 prices[SYM]['rhythm_confirmed_1m']['session']='extended'
 snapshot=manual_snapshot(prices,now)
 assert check_manual_entry(snapshot,SYM,side)['ok']
 opposite='short' if side=='long' else 'long'
 assert not check_manual_entry(snapshot,SYM,opposite)['ok']
 prices[SYM]['price_observed_at']=now-46
 assert not check_manual_entry(manual_snapshot(prices,now),SYM,side)['ok']
 prices[SYM]['price_observed_at']=now;prices[SYM]['rhythm_confirmed_1m']['vwap']=None
 assert not check_manual_entry(manual_snapshot(prices,now),SYM,side)['ok']


def test_early_manual_is_independent_of_unformed_ranking_but_signal_scope_is_preserved():
 now=stamp('2026-11-19T09:35:05-05:00');prices=market(now=now)
 assert check_manual_entry(manual_snapshot(prices,now),SYM,'long')['ok']
 frame={'status':'waiting','message':'小区间形成中','ranks':[]}
 snapshot=candidate_snapshot(frame,now,prices)
 assert not snapshot['ready'] and snapshot['reason']=='小区间形成中'


def test_weekend_remains_closed():
 now=stamp('2026-11-21T09:35:05-05:00')
 assert not entry_window_state(now)['allowed']
 assert not manual_snapshot(market(now=now),now)['ready']


def test_order_session_tag_is_saved_with_intent_without_changing_historical_records(tmp_path,monkeypatch):
 import execution.order_lot as lots_module
 now=stamp('2026-11-19T09:35:05-05:00');monkeypatch.setattr(lots_module.time,'time',lambda:now)
 mgr=make_mgr(tmp_path);prices=market(now=now)
 mgr.manual_entry_admission=lambda symbol,side,t:check_manual_entry(manual_snapshot(prices,t),symbol,side)
 row,error=run(mgr.place_limit_stop_lot(SYM,'long',10,100,99,manual_entry=True))
 assert row is not None,error
 tag=row.signal_snapshot['entry_session']
 assert tag['phase']=='opening_15m' and tag['minutes_after_open']==5 and tag['opening_15m_entry_enabled']
 restored=make_mgr(tmp_path).get(row.lot_id)
 assert restored.signal_snapshot['entry_session']==tag


def test_runtime_reports_the_same_trial_setting_as_entry_admission(console_app):
 assert config.OPENING_15M_ENTRY_ENABLED is True
 status=run(console_app.snapshot.build_snapshot())['status']
 assert status['opening_15m_entry_enabled'] is True and status['entry_window_start']=='09:30'
 assert status['risk_per_trade_usd']==800 and status['max_total_risk_usd']==3000
 assert status['daily_loss_limit_usd']==2000 and not status['daily_loss_halt_enabled']


@pytest.mark.parametrize('side', ['long', 'short'])
@pytest.mark.parametrize('kind', ['market', 'vwap_limit'])
@pytest.mark.parametrize('mode', ['atr_1', 'vwap_sigma'])
def test_opening_manual_http_keeps_existing_direction_stop_and_risk(manual_market, monkeypatch, side, kind, mode):
    from console.schemas import LimitStopOrderRequest
    from console.services import trading

    c = manual_market
    now = stamp('2026-11-19T09:35:05-05:00')
    minute = now - 5

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(now, tz)

    monkeypatch.setattr(trading, 'datetime', Clock)
    c.data['bar']['time'] = minute
    c.data.update(price_observed_at=now, **minute_data(minute, 1 if side == 'long' else -1,
        session='extended', vwap=99 if side == 'long' else 101))
    c.app.order_mgr.manual_entry_admission = c.app.research.check_manual_entry
    c.app.order_mgr.entry_admission = lambda *a, **k: pytest.fail('Ordinary manual entry must not use the unformed ranking')
    request = LimitStopOrderRequest(symbol='NASDAQ:NVDA', side=side, limit_type=kind,
        entry_mode='rhythm_atr', manual_stop_mode=mode, limit_px=999, stop_px=1)
    assert run(c.app.trading.api_place_limit_stop(request))['ok']
    sent = c.place.await_args.kwargs
    assert sent['entry_order_type'] == ('MKT' if kind == 'market' else 'LMT')
    assert sent['risk_usd'] == 800
    assert 0 < sent['qty'] * abs(sent['limit_px'] - sent['stop_px']) <= 800
    if mode == 'atr_1':
        assert sent['stop_px'] == (94.99 if side == 'long' else 105.01)
    else:
        assert sent['stop_px'] == sent['limit_px'] + (-2 if side == 'long' else 2)
    assert sent['signal_snapshot']['candidate_admission']['entry_scope'] == 'manual_all_symbols_v1'


@pytest.mark.parametrize('side,expected', [('long', 94.99), ('short', 105.01)])
def test_missing_atr_fallback_is_only_available_for_first_ten_minutes(manual_market, side, expected):
    c = manual_market
    c.data['ts_c']['atr'] = None
    first = datetime.fromisoformat('2026-11-19T09:35:05-05:00')
    c.data['bar']['time'] = first.timestamp() - 5
    assert c.app.trading._manual_stop_price(c.data, side, 100, 'atr_1', first) == expected
    later = datetime.fromisoformat('2026-11-19T09:40:00-05:00')
    c.data['bar']['time'] = later.timestamp()
    with pytest.raises(ValueError, match='ATR 数据缺失'):
        c.app.trading._manual_stop_price(c.data, side, 100, 'atr_1', later)
