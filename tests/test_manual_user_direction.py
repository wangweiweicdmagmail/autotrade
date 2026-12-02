"""User-selected manual sides retain pricing/risk and never authorize strategy overrides."""
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from execution.manual_direction import snapshot, POLICY
from execution.entry_admission import check_manual_entry
from console.schemas import LimitStopOrderRequest, CandidateOrderOptions
from .test_candidate_entry_admission import NOW, SYM, market
from .test_manual_market_direction import manual_market
from .test_manual_symbol_entry import minute_data
from .test_risk_exposure import make_mgr
from .conftest import run


@pytest.mark.parametrize('advice',[1,-1,0,None])
def test_advice_never_limits_user_side_or_requires_direction_data(advice):
    prices=market(1)
    if advice is None:prices[SYM].pop('rhythm_confirmed_1m')
    else:prices[SYM]['rhythm_confirmed_1m']['vwap']={1:99,-1:101,0:100}[advice]
    snap=snapshot(prices,NOW)
    for side in ('long','short'):
        result=check_manual_entry(snap,SYM,side)
        assert result['ok'],result
        assert result['evidence']['side']==side
        assert result['evidence']['direction_selection']=='user'
    assert not check_manual_entry(snap,'UNKNOWN','long')['ok']
    assert not check_manual_entry(snap,SYM,'invalid')['ok']


@pytest.mark.parametrize('fault',['price','scope','policy','session'])
def test_manual_selection_still_requires_price_and_valid_contract(fault):
    snap=snapshot(market(),NOW)
    if fault=='price':snap['rows'][0].update(entry_allowed=False,quote_ready=False)
    elif fault=='scope':snap['candidate_membership_required']=True
    elif fault=='policy':snap['direction_source']='other'
    else:snap.update(ready=False,reason='手动入场仅限当日常规盘')
    assert not check_manual_entry(snap,SYM,'short')['ok']


@pytest.mark.parametrize('side',['long','short'])
@pytest.mark.parametrize('kind',['market','vwap_limit'])
@pytest.mark.parametrize('stop_mode',['atr_1','vwap_sigma'])
def test_http_uses_selected_side_and_recomputes_stop_quantity(manual_market,side,kind,stop_mode):
    c=manual_market;at=c.data['bar']['time']
    c.data.update(price_observed_at=at+5,**minute_data(at,1 if side=='short' else -1,vwap=99 if side=='short' else 101))
    c.app.order_mgr.manual_entry_admission=c.app.research.check_manual_entry
    request=LimitStopOrderRequest(symbol=SYM,side=side,limit_type=kind,entry_mode='rhythm_atr',
        market_direction_mode='manual',manual_stop_mode=stop_mode,
        vwap_limit_level='lower' if side=='short' else 'upper',candidate_order=CandidateOrderOptions(),
        limit_px=9999,stop_px=1,risk_usd=20)
    assert run(c.app.trading.api_place_limit_stop(request))['ok']
    sent=c.place.await_args.kwargs;proof=sent['signal_snapshot']
    assert sent['side']==side and sent['manual_entry'] and not sent.get('force',False)
    assert proof['recommended_side']==('long' if side=='short' else 'short')
    assert proof['direction_selection']=='user' and proof['market_direction_mode']=='manual'
    assert proof['candidate_admission']['entry_policy']==POLICY
    assert 0<sent['qty']*abs(sent['limit_px']-sent['stop_px'])<=20.000001
    assert sent['stop_px']<sent['limit_px'] if side=='long' else sent['stop_px']>sent['limit_px']


@pytest.mark.parametrize('sort',['position','dc_breakout'])
def test_atr_market_entry_does_not_wait_for_vwap_but_rail_pricing_still_requires_it(manual_market,monkeypatch,sort):
    c=manual_market;c.data['price_observed_at']=c.data['bar']['time']+5
    c.app.order_mgr.manual_entry_admission=c.app.research.check_manual_entry
    def unavailable(*a,**kw):raise OSError('ranking temporarily unavailable')
    monkeypatch.setattr(c.app.research._market_rhythm,'read',unavailable)
    request=LimitStopOrderRequest(symbol=SYM,side='short',limit_type='market',entry_mode='rhythm_atr',
        market_direction_mode='manual',limit_px=1,stop_px=1,candidate_sort=sort)
    assert run(c.app.trading.api_place_limit_stop(request))['ok']
    c.place.reset_mock();request.manual_stop_mode='vwap_sigma'
    with pytest.raises(HTTPException,match='确认VWAP轨道未就绪'):
        run(c.app.trading.api_place_limit_stop(request))
    c.place.assert_not_awaited()


@pytest.mark.parametrize('automatic', [False,True])
def test_final_manager_uses_user_direction_only_for_ordinary_manual(tmp_path,automatic):
    async def go():
        mgr=make_mgr(tmp_path)
        mgr._gw.place_market_with_stop=AsyncMock(return_value={'ok':True,'dry_run':True,'entry_order_id':1,'stop_order_id':2})
        mgr.manual_entry_admission=lambda symbol,side,now:check_manual_entry(snapshot(market(),NOW),symbol,side)
        mgr.entry_admission=lambda *a,**kw:{'ok':False,'reason':'strategy direction rejected'}
        lot,error=await mgr.place_limit_stop_lot(SYM,'short',10,100,105,manual_entry=True,limit_type='market',entry_order_type='MKT',
            signal_snapshot={'strategy_id':'ema7'} if automatic else {})
        if automatic:
            assert lot is None and error=='strategy direction rejected'
            mgr._gw.place_market_with_stop.assert_not_awaited()
        else:assert lot is not None,error
    run(go())
