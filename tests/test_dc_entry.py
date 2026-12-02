"""DC-sourced manual direction is independent from VWAP, with no live broker."""
from copy import deepcopy
from datetime import datetime
from unittest.mock import AsyncMock
import pytest
from console.schemas import LimitStopOrderRequest
from console.services import trading
from execution.dc_entry import snapshot
from execution.entry_admission import manual_snapshot,check_manual_entry
from .test_candidate_entry_admission import frame,market,SYM,NOW,STAMP
from .test_risk_exposure import make_mgr
from .test_manual_market_direction import manual_market
from .conftest import run


def dc_frame(direction=-1,count=2):
    f=frame();rank={'symbol':SYM,'rank':1,'direction_sign':direction,'dc_count':count,
        'dc_position':.8*direction,'bar_time':STAMP-60,'confirmed_at':STAMP}
    views={'mixed':[rank],'long':[rank] if direction==1 else [],'short':[rank] if direction==-1 else []}
    f['sortings']={'dc_breakout':{'scoring':{'model':'dc_breakout_count_position_1m_v3','version':3,'pending':[]},'rankings':views}}
    return f


@pytest.mark.parametrize('direction',[1,-1])
@pytest.mark.parametrize('count',[0,2])
def test_dc_breakout_or_position_fill_direction_can_oppose_vwap(direction,count):
    prices=market(-direction);s=snapshot(dc_frame(direction,count),prices,NOW)
    side='long' if direction==1 else 'short'
    assert check_manual_entry(s,SYM,side)['ok']
    assert not check_manual_entry(s,SYM,'short' if direction==1 else 'long')['ok']
    normal=manual_snapshot(prices,NOW)
    assert not check_manual_entry(normal,SYM,side)['ok']
    assert s['ranking_snapshot']['id']==dc_frame()['ranking_snapshot']['id']
    assert s['rows'][0]['direction_fact']['tier']==('breakout' if count else 'position')


def test_dc_scope_rejects_missing_board_wrong_view_and_stale_price():
    prices=market();f=dc_frame()
    assert not check_manual_entry(snapshot(f,prices,NOW,view='long'),SYM,'short')['ok']
    f['status']='cached'
    assert not snapshot(f,prices,NOW)['ready']
    f=dc_frame();prices[SYM]['price_observed_at']=NOW-46
    assert not check_manual_entry(snapshot(f,prices,NOW),SYM,'short')['ok']
    f['sortings']['dc_breakout']['scoring']['version']=2
    assert not snapshot(f,market(),NOW)['ready']


def test_public_order_preflight_rechecks_dc_direction_before_send(tmp_path):
    m=make_mgr(tmp_path,dry_run=False);f=dc_frame();prices=market()
    m.manual_entry_admission=lambda symbol,side,now,**kw:check_manual_entry(snapshot(f,prices,NOW,view=kw.get('view','mixed')),symbol,side)
    m._gw.place_market_with_stop=AsyncMock()
    save=m._save
    def changed():
        save();f['sortings']=dc_frame(1)['sortings']
    m._save=changed
    lot,error=run(m.place_limit_stop_lot(SYM,'short',10,100,102,manual_entry=True,limit_type='market',entry_order_type='MKT',signal_snapshot={'candidate_sort':'dc_breakout'}))
    assert lot is None and 'DC' in error
    m._gw.place_market_with_stop.assert_not_awaited()


def test_dc_manual_http_uses_dc_as_advice_and_preserves_stop_and_source(manual_market,monkeypatch):
    c=manual_market;c.data.clear();c.data.update(deepcopy(market()[SYM]));c.data['ts_c']={'atr':2}
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return datetime.fromtimestamp(NOW,tz)
    monkeypatch.setattr(trading,'datetime',Clock)
    monkeypatch.setattr(c.app.research._market_rhythm,'read',lambda *a,**kw:dc_frame())
    c.app.order_mgr.manual_entry_admission=c.app.research.check_manual_entry
    req=LimitStopOrderRequest(symbol=SYM,side='short',limit_type='market',entry_mode='rhythm_atr',candidate_sort='dc_breakout',limit_px=1,stop_px=1)
    assert run(c.app.trading.api_place_limit_stop(req))['ok']
    sent=c.place.await_args.kwargs
    assert sent['side']=='short' and sent['stop_px']==104 and sent['entry_order_type']=='MKT'
    assert sent['signal_snapshot']['candidate_sort']=='dc_breakout'
    proof=sent['signal_snapshot']['candidate_admission']
    assert proof['entry_policy']=='manual_user_side_v1' and proof['recommended_side']=='short'
    assert proof['recommendation_source']=='confirmed_dc_breakout_v1'
    req.side='long'
    assert run(c.app.trading.api_place_limit_stop(req))['ok']
    assert c.place.await_args.kwargs['side']=='long'
