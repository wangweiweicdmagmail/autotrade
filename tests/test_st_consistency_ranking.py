"""Two sorts share durable minutes; selecting ST never changes manual entry direction."""
from copy import deepcopy
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from console.schemas import LimitStopOrderRequest, CandidateOrderOptions
from console.services.rhythm import MarketRhythmReader
from .test_ranking_snapshot import raw, put, SYM, OTHER, UNIVERSE, STAMP, NOW, admission
from .confirmed_minute_helpers import minute_data
from .test_manual_market_direction import manual_market
from .conftest import run


def both(at=STAMP):
    f=raw(at)
    opening=int(datetime.fromtimestamp(at,ZoneInfo('America/New_York')).replace(hour=9,minute=30,second=0,microsecond=0).timestamp())
    def row(symbol,count,rank=1):
        return {'symbol':symbol,'rank':rank,'score':abs(count),'st_count':count,'st_bars':abs(count),
                'direction_sign':1 if count>0 else -1,'opening_start':opening,
                'streak_start':at-abs(count)*60,'bar_time':at-60,'confirmed_at':at,'source':'pinets:st_consistency'}
    a,b=row(SYM,5),row(OTHER,-12)
    f['sortings']={'st_consistency':{'scoring':{'model':'st_direction_count_1m_v1','version':1,
        'stock_session':'regular','source':'pinets:st_consistency','atr_period':10,'multiplier':3,'interval_seconds':60,
        'pending':[],'ready':2,'eligible':2},'ranks':[b,{**a,'rank':2}],
        'rankings':{'mixed':[b,{**a,'rank':2}],'long':[a],'short':[b]},
        'rank_positions':{'mixed':{OTHER:1,SYM:2},'long':{SYM:1},'short':{OTHER:1}}}}
    return f


def test_one_accepted_id_contains_six_views_and_st_only_chart_sources(tmp_path):
    path=tmp_path/'frame.json';put(path,both())
    reader=MarketRhythmReader(path,symbols=UNIVERSE);result=reader.read(OTHER,now=NOW)
    assert result['status']=='ready'
    assert result['ranks'][0]['symbol']==SYM
    assert result['sortings']['st_consistency']['ranks'][0]['symbol']==OTHER
    assert result['selected']==OTHER
    assert OTHER in {r['symbol'] for r in result['ranking_tracks']}
    saved=reader.read(now=NOW+1,latest_only=True)
    assert saved['ranking_snapshot']==result['ranking_snapshot']
    assert saved['sortings']==result['sortings']
    # Automatic and signal scope stays on original position mixed board.
    assert admission(reader,SYM)['ok']
    assert not admission(reader,OTHER)['ok']


def test_pending_st_retains_both_previous_sorts_and_same_minute_revisions_cannot_reshuffle(tmp_path):
    path=tmp_path/'frame.json';put(path,both());reader=MarketRhythmReader(path,symbols=UNIVERSE)
    original=reader.read(now=NOW)
    changed=both(STAMP+60);changed['sortings']['st_consistency']['scoring']['pending']=[{'symbol':OTHER,'reason':'st_count_pinets_pending'}]
    put(path,changed);waiting=reader.read(now=NOW+60)
    assert waiting['ranking_snapshot']==original['ranking_snapshot']
    assert waiting['sortings']==original['sortings']
    assert waiting['batch_progress']['waiting'] and 'ST同向计数' in waiting['batch_progress']['message']
    changed['sortings']['st_consistency']['scoring']['pending']=[];put(path,changed)
    current=reader.read(now=NOW+61);assert current['ranking_snapshot']['as_of']==STAMP+60
    changed['sortings']['st_consistency']['rankings']['long']=[]
    changed['sortings']['st_consistency']['rank_positions']['long']={}
    put(path,changed);assert reader.read(now=NOW+62)['sortings']==current['sortings']
    assert MarketRhythmReader(path,symbols=UNIVERSE).read(now=NOW+63)['sortings']==current['sortings']


@pytest.mark.parametrize('fault',['factor4','wrong_minute','overnight_count','bad_sign','unknown_sort','missing_pending','fraction_count'])
def test_invalid_st_contract_cannot_become_an_accepted_snapshot(tmp_path,fault):
    f=both();s=f['sortings']['st_consistency'];r=s['ranks'][0]
    if fault=='factor4':s['scoring']['multiplier']=4
    elif fault=='wrong_minute':r['bar_time']+=60
    elif fault=='overnight_count':r['streak_start']-=86400
    elif fault=='bad_sign':r['direction_sign']=1
    elif fault=='unknown_sort':f['sortings']['td']={}
    elif fault=='missing_pending':s['scoring'].pop('pending')
    else:r['st_count']=-12.5
    path=tmp_path/'frame.json';put(path,f);reader=MarketRhythmReader(path,symbols=UNIVERSE)
    assert reader.read(now=NOW)['status']=='error'
    assert not reader.accepted_path.exists()


def test_legacy_position_snapshot_is_preserved_without_inventing_st_data(tmp_path):
    path=tmp_path/'frame.json';put(path,raw());result=MarketRhythmReader(path,symbols=UNIVERSE).read(now=NOW)
    assert result['status']=='ready' and result['ranks'][0]['symbol']==SYM
    assert result['sortings']=={}


def test_manual_source_records_st_sort_without_reintroducing_st_or_top_ten_entry_filters(manual_market,monkeypatch):
    c=manual_market;now=c.data['bar']['time']+5
    c.data.update(price_observed_at=now,**minute_data(now-5,1,vwap=99))
    c.data['candidate_st_1m_c']={'direction':-1}  # Opposes the allowed VWAP long; remains observation only.
    c.app.order_mgr.manual_entry_admission=c.app.research.check_manual_entry
    c.app.order_mgr.entry_admission=lambda *a,**k:pytest.fail('manual source does not alter automatic admission')
    monkeypatch.setattr(c.app.research._market_rhythm,'read',lambda *a,**k:pytest.fail('manual cards do not require rankings'))
    req=LimitStopOrderRequest(symbol=SYM,side='long',limit_type='market',entry_mode='rhythm_atr',
        manual_stop_mode='atr_1',candidate_sort='st_consistency',candidate_view='short',
        limit_px=999,stop_px=1,candidate_order=CandidateOrderOptions())
    assert run(c.app.trading.api_place_limit_stop(req))['ok']
    assert c.place.await_args.kwargs['signal_snapshot']['candidate_sort']=='st_consistency'
    assert c.place.await_args.kwargs['signal_snapshot']['candidate_view']=='short'
    with pytest.raises(ValidationError):LimitStopOrderRequest(symbol=SYM,limit_px=100,stop_px=99,candidate_sort='td')


def test_first_st_schema_upgrade_can_publish_at_yesterday_close_without_changing_position_lists(tmp_path):
    path=tmp_path/'frame.json';put(path,raw());reader=MarketRhythmReader(path,symbols=UNIVERSE)
    old=reader.read(now=NOW)
    changed=both();put(path,changed);current=reader.read(now=NOW+1)
    assert current['as_of']==old['as_of']
    assert current['ranks']==old['ranks'] and current['scoring']==old['scoring']
    assert current['sortings']['st_consistency']['ranks'][0]['symbol']==OTHER
    assert current['ranking_snapshot']['id']!=old['ranking_snapshot']['id']
    changed['sortings']['st_consistency']['rankings']['long']=[]
    changed['sortings']['st_consistency']['rank_positions']['long']={}
    put(path,changed);assert reader.read(now=NOW+2)['ranking_snapshot']==current['ranking_snapshot']


def test_st_upgrade_waits_for_next_minute_when_original_position_membership_would_change(tmp_path):
    path=tmp_path/'frame.json';put(path,raw());reader=MarketRhythmReader(path,symbols=UNIVERSE)
    old=reader.read(now=NOW)
    changed=both();changed['ranks'][0]['symbol']=OTHER;put(path,changed)
    retained=reader.read(now=NOW+1)
    assert retained['ranking_snapshot']==old['ranking_snapshot'] and retained['sortings']=={}
