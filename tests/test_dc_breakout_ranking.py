"""Third ranking contracts are isolated from execution, settings and live services."""
from copy import deepcopy
from datetime import datetime
import json
import subprocess
from pathlib import Path
from zoneinfo import ZoneInfo
import pytest
from pydantic import ValidationError
from console.schemas import LimitStopOrderRequest
from console.services.rhythm import MarketRhythmReader
from .test_st_consistency_ranking import both
from .test_ranking_snapshot import put, SYM, OTHER, UNIVERSE, STAMP, NOW, admission


def three(at=STAMP):
    at=int(at);f=both(at);opening=int(datetime.fromtimestamp(at,ZoneInfo('America/New_York')).replace(hour=9,minute=30,second=0,microsecond=0).timestamp())
    def row(symbol,count,direction,rank=1):
        return {'symbol':symbol,'rank':rank,'score':count,'dc_count':count,'dc_direction':direction,
          'dc_up_count':count if direction==1 else 0,'dc_down_count':count if direction==-1 else 0,
          'dc_run':3,'dc_last_at':at-60,'dc_first_at':opening+300,'direction_sign':direction,
          'direction_price':f['series'][symbol]['points'][-1][7],
          'dc_upper':f['series'][symbol]['points'][-1][7]+1,'dc_lower':f['series'][symbol]['points'][-1][7]-1,
          'dc_midpoint':f['series'][symbol]['points'][-1][7],'dc_position':0,'dc_position_strength':0,
          'window_start':at-600,'window_bars':10,'opening_start':opening,'bar_time':at-60,'confirmed_at':at,'source':'pinets:dc_breakout'}
    a,b=row(SYM,7,1),row(OTHER,9,-1)
    f['sortings']['dc_breakout']={'scoring':{'model':'dc_breakout_count_position_1m_v2','version':2,'stock_session':'regular',
      'source':'pinets:dc_breakout','channel_length':60,'window_minutes':10,'interval_seconds':60,'pending':[],'eligible':2,'ready':2},
      'ranks':[b,{**a,'rank':2}],'rankings':{'mixed':[b,{**a,'rank':2}],'long':[a],'short':[b]},
      'rank_positions':{'mixed':{OTHER:1,SYM:2},'long':{SYM:1},'short':{OTHER:1}}}
    return f


def test_nine_views_share_one_snapshot_and_admission_still_uses_position(tmp_path):
    path=tmp_path/'frame.json';f=three();put(path,f);reader=MarketRhythmReader(path,symbols=UNIVERSE)
    result=reader.read(OTHER,now=NOW)
    assert result['status']=='ready' and result['selected']==OTHER
    assert result['sortings']['dc_breakout']['rankings']['short'][0]['dc_count']==9
    assert admission(reader,SYM)['ok'] and not admission(reader,OTHER)['ok']
    restored=MarketRhythmReader(path,symbols=UNIVERSE).read(now=NOW+1)
    assert restored['ranking_snapshot']==result['ranking_snapshot'] and restored['sortings']==result['sortings']


def test_pending_dc_preserves_all_previous_views_until_the_entire_new_batch_is_ready(tmp_path):
    path=tmp_path/'frame.json';put(path,three());reader=MarketRhythmReader(path,symbols=UNIVERSE)
    first=reader.read(now=NOW);f=three(STAMP+60)
    f['sortings']['dc_breakout']['scoring']['pending']=[{'symbol':OTHER,'reason':'dc_count_pinets_pending'}]
    put(path,f);pending=reader.read(now=NOW+60)
    assert pending['ranking_snapshot']==first['ranking_snapshot'] and pending['sortings']==first['sortings']
    assert 'DC持续突破' in pending['batch_progress']['message']
    f['sortings']['dc_breakout']['scoring']['pending']=[];put(path,f);complete=reader.read(now=NOW+61)
    assert complete['ranking_snapshot']['id']!=first['ranking_snapshot']['id']
    assert complete['as_of']==STAMP+60
    f['sortings']['dc_breakout']['rankings']['short'][0]['dc_run']=2;put(path,f)
    assert reader.read(now=NOW+62)['ranking_snapshot']==complete['ranking_snapshot']


def test_addition_can_upgrade_same_cutoff_only_when_all_existing_boards_and_candles_are_unchanged(tmp_path):
    path=tmp_path/'frame.json';put(path,both());reader=MarketRhythmReader(path,symbols=UNIVERSE);old=reader.read(now=NOW)
    put(path,three());upgraded=reader.read(now=NOW+1)
    assert upgraded['as_of']==old['as_of'] and upgraded['ranking_snapshot']['id']!=old['ranking_snapshot']['id']
    assert upgraded['ranks']==old['ranks'] and upgraded['sortings']['st_consistency']==old['sortings']['st_consistency']
    changed=three();changed['sortings']['dc_breakout']['scoring']['ready']=1;put(path,changed)
    assert reader.read(now=NOW+2)['ranking_snapshot']==upgraded['ranking_snapshot']


@pytest.mark.parametrize('change',[{'channel_length':20},{'window_minutes':60},{'stock_session':'extended'},{'model':'unknown'}])
def test_wrong_parameters_never_replace_valid_cache(tmp_path,change):
    path=tmp_path/'frame.json';f=three();f['sortings']['dc_breakout']['scoring'].update(change);put(path,f)
    assert MarketRhythmReader(path,symbols=UNIVERSE).read(now=NOW)['status']=='error'


@pytest.mark.parametrize('change',[{'dc_count':11},{'dc_last_at':STAMP},{'dc_first_at':0},{'window_start':STAMP-660},{'dc_run':-1},{'bar_time':STAMP}])
def test_wrong_counts_or_future_timestamps_are_rejected(tmp_path,change):
    path=tmp_path/'frame.json';f=three()
    for rows in (f['sortings']['dc_breakout']['ranks'],*f['sortings']['dc_breakout']['rankings'].values()):
        for row in rows:row.update(change)
    put(path,f);assert MarketRhythmReader(path,symbols=UNIVERSE).read(now=NOW)['status']=='error'


def test_manual_card_source_accepts_dc_without_creating_an_executable_strategy():
    assert LimitStopOrderRequest(symbol=SYM,side='long',entry_mode='default',limit_px=100,stop_px=99,candidate_sort='dc_breakout').candidate_sort=='dc_breakout'
    with pytest.raises(ValidationError):LimitStopOrderRequest(symbol=SYM,side='long',entry_mode='default',limit_px=100,stop_px=99,candidate_sort='unknown')
    models=json.loads((Path(__file__).resolve().parents[1]/'service/pine_strategies.json').read_text())
    assert 'dc_breakout' not in {m['id'] for m in models['strategies']}


def test_real_pinets_production_frame_is_accepted_by_python_reader(tmp_path):
    root=Path(__file__).resolve().parents[1]
    code=r"""
const {createCalculator,getDefinition}=require('./service/pinets_runtime');
const {calculateSeries,buildFrame}=require('./service/market_rhythm');
const version=require('./package.json').dependencies.pinets,symbol='NASDAQ:TEST';
const open=Date.parse('2026-11-27T14:30:00Z')/1000,asOf=open+1200;
const candle=(time,p)=>({time,open:p,high:p+.2,low:p-.2,close:p,volume:100});
const bars=[...Array.from({length:100},(_,i)=>candle(open-19800+i*60,100)),...Array.from({length:20},(_,i)=>candle(open+i*60,101+i))];
const data={symbol,bars,metadata:{timezone:'America/New_York',minmove:1,pricescale:100,type:'stock',session:'extended'}};
(async()=>{const outputs={};for(const key of ['opening_position','st_consistency','dc_breakout'])outputs[key]=(await createCalculator(getDefinition(key),{version})(data,{tail:1})).at(-1);
const frame=buildFrame({[symbol]:calculateSeries(symbol,bars,asOf)},[symbol],asOf,{}, {openingPositions:{[symbol]:outputs.opening_position},stConsistency:{[symbol]:outputs.st_consistency},dcBreakout:{[symbol]:outputs.dc_breakout}});
process.stdout.write(JSON.stringify(frame));})().catch(e=>{console.error(e.message);process.exitCode=1;});
"""
    proc=subprocess.run(['node','-e',code],cwd=root,capture_output=True,text=True,timeout=30)
    assert proc.returncode==0,proc.stderr
    frame=json.loads(proc.stdout);path=tmp_path/'rhythm.json';put(path,frame)
    result=MarketRhythmReader(path,symbols=['NASDAQ:TEST'],market_session='extended').read(now=frame['as_of']+5)
    assert result['status']=='ready',result
    dc=result['sortings']['dc_breakout']['ranks'][0]
    assert dc['dc_count']==10 and dc['dc_run']==20
    assert result['sortings']['st_consistency']['ranks'][0]['st_count']>0


def test_later_frame_cannot_silently_drop_an_already_enabled_sort(tmp_path):
    path=tmp_path/'frame.json';put(path,three());reader=MarketRhythmReader(path,symbols=UNIVERSE)
    old=reader.read(now=NOW);put(path,both(STAMP+60));waiting=reader.read(now=NOW+60)
    assert waiting['ranking_snapshot']==old['ranking_snapshot'] and waiting['sortings']==old['sortings']
    assert 'DC持续突破' in waiting['batch_progress']['message']
    put(path,three(STAMP+60));assert reader.read(now=NOW+61)['ranking_snapshot']['id']!=old['ranking_snapshot']['id']


def test_dc_sort_version_upgrade_freezes_other_boards_and_cannot_repeat(tmp_path):
    path=tmp_path/'frame.json';legacy=three();legacy['sortings']['dc_breakout']['scoring'].update(model='dc_breakout_count_1m_v1',version=1)
    put(path,legacy);reader=MarketRhythmReader(path,symbols=UNIVERSE);old=reader.read(now=NOW)
    put(path,three());updated=reader.read(now=NOW+1)
    assert updated['ranking_snapshot']['id']!=old['ranking_snapshot']['id']
    assert updated['ranks']==old['ranks'] and updated['sortings']['st_consistency']==old['sortings']['st_consistency']
    assert updated['sortings']['dc_breakout']['scoring']['version']==2
    revised=three();revised['sortings']['dc_breakout']['rankings']['long'][0]['dc_run']=2;put(path,revised)
    assert reader.read(now=NOW+2)['ranking_snapshot']==updated['ranking_snapshot']


@pytest.mark.parametrize('change',[{'dc_position':1.5},{'dc_position_strength':-1},{'dc_upper':0},{'direction_price':999}])
def test_dc_position_is_verified_against_the_same_confirmed_close_and_channel(tmp_path,change):
    path=tmp_path/'frame.json';f=three()
    for rows in (f['sortings']['dc_breakout']['ranks'],*f['sortings']['dc_breakout']['rankings'].values()):
        for row in rows:row.update(change)
    put(path,f);assert MarketRhythmReader(path,symbols=UNIVERSE).read(now=NOW)['status']=='error'


def zero_fill():
    f=three();dc=f['sortings']['dc_breakout'];dc['scoring'].update(model='dc_breakout_count_position_1m_v3',version=3)
    for rows in (dc['ranks'],*dc['rankings'].values()):
        for r in rows:
            sign=r['direction_sign'];price=r['direction_price']
            r.update(score=0,dc_count=0,dc_up_count=0,dc_down_count=0,dc_run=0,
                     dc_last_at=None,dc_first_at=None,dc_upper=price+2-sign,dc_lower=price-2-sign,
                     dc_midpoint=price-sign,dc_position=.5*sign,dc_position_strength=.5)
    return f


def test_v3_position_fill_is_accepted_and_upgrade_keeps_both_old_boards(tmp_path):
    path=tmp_path/'frame.json';put(path,three());reader=MarketRhythmReader(path,symbols=UNIVERSE)
    before=reader.read(now=NOW);put(path,zero_fill());after=reader.read(now=NOW+1)
    assert after['status']=='ready'
    assert after['ranking_snapshot']['id']!=before['ranking_snapshot']['id']
    assert len(after['sortings']['dc_breakout']['ranks'])==2
    assert all(r['dc_count']==0 for r in after['sortings']['dc_breakout']['ranks'])
    assert after['ranks']==before['ranks']
    assert after['sortings']['st_consistency']==before['sortings']['st_consistency']


def test_v3_zero_count_cannot_have_a_fake_breakout_or_wrong_position_direction(tmp_path):
    for change in ({'dc_last_at':STAMP-60},{'dc_run':1},{'dc_direction':-1,'direction_sign':-1}):
        f=zero_fill()
        for rows in (f['sortings']['dc_breakout']['ranks'],*f['sortings']['dc_breakout']['rankings'].values()):
            for r in rows:
                if r['symbol']==SYM:r.update(change)
        path=tmp_path/'invalid.json';put(path,f)
        assert MarketRhythmReader(path,symbols=UNIVERSE).read(now=NOW)['status']=='error'
