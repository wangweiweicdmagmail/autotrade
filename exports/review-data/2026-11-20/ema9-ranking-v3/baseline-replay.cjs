'use strict';
// Offline perception research. No console, order manager, broker or network imports.
const fs=require('node:fs');
const path=require('node:path');
const crypto=require('node:crypto');
const assert=require('node:assert/strict');
const HERE=__dirname;
const reference=require('./inputs/market_rhythm.reference.cjs');
const {emaFromPeriods}=require('./inputs/ema.reference.cjs');
const {priorBodyEma10}=require('./inputs/candle_metrics.reference.cjs');
const frame=JSON.parse(fs.readFileSync(path.join(HERE,'inputs/rhythm.json')));
const five=JSON.parse(fs.readFileSync(path.join(HERE,'inputs/five-minute.json')));
const method=JSON.parse(fs.readFileSync(path.join(HERE,'method.json')));
const manifest=JSON.parse(fs.readFileSync(path.join(HERE,'source-manifest.json')));
const symbols=manifest.ranked_universe;
const START=Math.min(...symbols.flatMap(s=>frame.series[s].points.map(p=>p[0])));
const END=frame.as_of;
const clock=t=>new Intl.DateTimeFormat('en-GB',{timeZone:'America/New_York',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(t*1000));
const dump=(name,value)=>fs.writeFileSync(path.join(HERE,name),JSON.stringify(value,null,2)+'\n');
const finite=n=>Number.isFinite(n)&&n>0;
function percentile(v,vs){
  if(!(v>0)||!vs.length)return 0;
  if(vs.length<2)return .5;
  const eq=x=>Math.abs(x-v)<=Math.max(1e-12,1e-12*Math.max(Math.abs(x),Math.abs(v)));
  return Math.max(0,Math.min(1,(vs.filter(x=>x<v&&!eq(x)).length+Math.max(0,vs.filter(eq).length-1)/2)/(vs.length-1)));
}
function golden(b){
  const body=Math.abs(b.close-b.open),span=b.high-b.low,d=Math.sign(b.close-b.open);
  const extreme=d===1?b.high:b.low;
  const level=Math.round((extreme+(b.open-extreme)*.38)*100)/100;
  return body/b.open*100>.6&&body>span*.5&&span>0&&d*(b.close-level)>0?d:0;
}
function prepareFive(data){
  const output={};
  for(const s of symbols){
    const periods=(data[s]?.history||[]).map(r=>({time:r[0],open:r[1],high:r[2],low:r[3],close:r[4],atr:r[6]})).sort((a,b)=>b.time-a.time);
    output[s]=periods.map((b,i)=>({...b,known_at:b.time+300,ema9:periods.length-i>=30?emaFromPeriods(periods,i,9):null,golden:golden(b)})).reverse();
  }
  return output;
}
class Episode{
  constructor(d){this.d=d;this.ps=[];this.peak=-Infinity;this.dd=0;this.outside=0;}
  add(p){this.ps.push(p);this.peak=Math.max(this.peak,this.d*p[1]);this.dd=Math.max(this.dd,this.peak-this.d*p[1]);this.outside+=this.d*p[8]>1;}
  metrics(){
    const ps=this.ps,p=ps.at(-1),first=ps[0],by=new Map(ps.map(q=>[q[0],q])),ref=by.get(Math.max(first[0],p[0]-180));
    const a=by.get(p[0]-180),b=by.get(p[0]-360),dt=(p[0]-ref[0])/60;
    return {direction_sign:this.d,age_points:ps.length,episode_start_bar:first[0],
      outer_fraction:this.outside/ps.length,confidence:Math.min(ps.length/10,1),
      rail_speed:dt?this.d*(p[2]-ref[2])/(dt*p[3]):0,
      rail_acceleration:a&&b?this.d*(p[2]-2*a[2]+b[2])/(9*p[3]):null,
      drawdown_quality:1/(1+this.dd/p[3]),maximum_drawdown_sigma:this.dd/p[3],z:p[8],phase:p[9]};
  }
}
function baseline(rows){
  const speeds=rows.map(r=>Math.max(0,r.rail_speed)),accs=rows.map(r=>Math.max(0,r.rail_acceleration||0));
  for(const r of rows){
    r.rail_component=.75*percentile(Math.max(0,r.rail_speed),speeds)+.25*percentile(Math.max(0,r.rail_acceleration||0),accs);
    r.score=100*(.4*r.outer_fraction+.2*r.confidence+.2*r.rail_component+.2*r.drawdown_quality);
  }
  rows.sort((a,b)=>b.score-a.score||b.rail_speed-a.rail_speed||b.direction_sign*b.z-a.direction_sign*a.z||a.symbol.localeCompare(b.symbol));
  return rows.map((r,i)=>({...r,rank:i+1}));
}
function run(source=frame,fiveSource=five,until=END,verifyReference=false){
  const fives=prepareFive(fiveSource),states={},events=[],snapshots=[],legRecords=[];
  for(const s of symbols)states[s]={by:new Map(source.series[s].points.map(p=>[p[0],p])),seen:[],episode:null,gap:false,leg:null,number:0};
  const seats=[null,null],challenges=[null,null];let referenceChecks=0;
  for(let t=START+60;t<=until;t+=60){
    const metrics=[],features={};
    for(const s of symbols){
      const state=states[s],p=state.by.get(t-60);
      if(!p||p[9]==='data_gap')state.gap=true;
      if(p)state.seen.push(p);
      const valid=p&&!state.gap&&Number.isFinite(p[8])&&p[3]>0&&source.series[s].warmup>=30;
      if(!valid||!p[10])state.episode=null;
      else{
        if(!state.episode||state.episode.d!==p[10])state.episode=new Episode(p[10]);
        state.episode.add(p);
        metrics.push({symbol:s,...state.episode.metrics()});
      }
      const confirmed=fives[s].filter(q=>q.known_at<=t),fc=confirmed.at(-1),previous=confirmed.at(-2);
      const triggerAtr=fives[s].findLast(q=>q.known_at<=t-60&&finite(q.atr));
      const p3=state.by.get(t-240),prev=state.by.get(t-120),d=state.episode?.d||0;
      const freshGolden=fc?.known_at===t&&fc.time>=START?fc.golden:0;
      const fiveReady=!!(finite(fc?.ema9)&&fc.known_at===Math.floor(t/300)*300);
      const correct=!!(p&&fiveReady&&d*(p[7]-fc.ema9)>0);
      features[s]={p,fc,previous,valid:valid&&fiveReady,d,freshGolden,correct,triggerAtr,p3,prev};
    }
    const old=baseline(metrics);
    if(verifyReference){
      const series=Object.fromEntries(symbols.map(s=>[s,{symbol:s,day:source.day,points:states[s].seen,events:[],issue:states[s].gap?'minute_gap':null,
        last_closed:states[s].seen.at(-1)?.[0]??null,metrics:metrics.find(r=>r.symbol===s)||null}]));
      const expected=reference.buildFrame(series,symbols,t).ranks;
      assert.deepEqual(old.slice(0,10).map(r=>r.symbol),expected.map(r=>r.symbol));
      old.slice(0,10).forEach((r,i)=>assert(Math.abs(r.score-expected[i].score)<1e-8));referenceChecks++;
    }
    function finish(s,reason){
      const leg=states[s].leg;if(!leg)return;
      events.push({time:t,symbol:s,type:'end',reason,leg:leg.id});
      legRecords.push({...leg,end:t,end_reason:reason});states[s].leg=null;
    }
    for(const s of symbols){
      const state=states[s],f=features[s],{p,fc,previous,d,valid,correct,freshGolden,p3,prev}=f;
      let ended=false;
      if(state.leg){
        const leg=state.leg,ld=leg.d;
        if(!valid||!d||d!==ld){finish(s,!valid?'data_unavailable':'vwap_episode_ended');ended=true;}
        else if(freshGolden&&freshGolden!==ld){finish(s,'opposite_golden');ended=true;}
        else{
          const v3=p3?ld*(p[1]-p3[1])/(3*leg.atr):0;
          leg.peak=Math.max(leg.peak,ld*p[1]);leg.dd=Math.max(leg.dd,leg.peak-ld*p[1]);
          leg.wrongEma=correct?0:leg.wrongEma+1;leg.nonpositive=v3<=0?leg.nonpositive+1:0;
          if(freshGolden===ld){leg.golden_count++;leg.lastEvidence=t;leg.lastGolden=t;}
          if(ld*p[1]>=leg.evidencePeak+.25*leg.atr){leg.lastEvidence=t;leg.evidencePeak=ld*p[1];}
          if(leg.wrongEma>=2){finish(s,'two_closes_beyond_ema9');ended=true;}
          else if(leg.dd>1.5*leg.atr&&leg.nonpositive>=2){finish(s,'deep_pullback_and_reversal');ended=true;}
          else if(t-leg.lastEvidence>=600&&leg.nonpositive>=3){finish(s,'stalled_without_evidence');ended=true;}
        }
      }
      if(!state.leg&&!ended&&valid&&d&&d*p[8]>1&&correct&&prev&&p3&&finite(f.triggerAtr?.atr)){
        const atr=f.triggerAtr.atr,v3=d*(p[1]-p3[1])/(3*atr),before=state.seen.slice(-6,-1);
        const periods=state.seen.map(q=>({open:q[4],close:q[7]})).reverse(),bodyBase=priorBodyEma10(periods,0);
        const body=Math.abs(p[7]-p[4]),span=p[5]-p[6];
        const extreme=before.length===5&&(d===1?p[7]>Math.max(...before.map(q=>q[5])):p[7]<Math.min(...before.map(q=>q[6])));
        const minuteImpulse=bodyBase>0&&body>=2*bodyBase&&body>span*.5&&extreme&&v3>=.1;
        if(v3>0&&(freshGolden===d||minuteImpulse)){
          assert(f.triggerAtr.known_at<=p[0]);assert(fc.known_at<=t);
          state.leg={id:s+'/'+(++state.number),symbol:s,d,start:t,signal_bar:p[0],atr,atr_bar:f.triggerAtr.time,atr_known_at:f.triggerAtr.known_at,
            anchor:prev[1],peak:d*p[1],dd:0,evidencePeak:d*p[1],lastEvidence:t,lastGolden:freshGolden===d?t:null,
            golden_count:freshGolden===d?1:0,wrongEma:0,nonpositive:0,trigger:freshGolden===d?'confirmed_golden':'one_minute_impulse'};
          events.push({time:t,symbol:s,type:'start',leg:state.leg.id,direction:d,trigger:state.leg.trigger,atr,atr_known_at:f.triggerAtr.known_at});
        }
      }
    }
    const fast=[];
    for(const s of symbols){
      const leg=states[s].leg;if(!leg)continue;
      const {p,p3,fc,previous,correct}=features[s];
      const v3=p3?leg.d*(p[1]-p3[1])/(3*leg.atr):0,progress=Math.max(0,leg.d*(p[1]-leg.anchor)/leg.atr),speed=Math.max(0,v3);
      const emaConfirm=.5*Number(correct)+.5*Number(finite(previous?.ema9)&&leg.d*(fc.ema9-previous.ema9)>0);
      const score=40*speed/(speed+.1)+20*progress/(progress+1)+20/(1+leg.dd/leg.atr)+10*emaConfirm+10*Math.exp(-(t-leg.lastEvidence)/600);
      fast.push({symbol:s,direction_sign:leg.d,score,leg_id:leg.id,leg_start:leg.start,locked_atr:leg.atr,
        speed_atr_per_minute:v3,progress_atr:progress,maximum_drawdown_atr:leg.dd/leg.atr,golden_count:leg.golden_count,
        ema9:fc.ema9,ema9_known_at:fc.known_at,ema9_slope_atr:previous?(fc.ema9-previous.ema9)/leg.atr:null,
        phase:v3>0?'impulse_progress':'impulse_pullback'});
    }
    fast.sort((a,b)=>b.score-a.score||a.symbol.localeCompare(b.symbol));
    const byFast=new Map(fast.map(r=>[r.symbol,r]));
    for(let i=0;i<2;i++)if(seats[i]&&!byFast.has(seats[i])){seats[i]=null;challenges[i]=null;}
    for(let i=0;i<2;i++)if(!seats[i]){seats[i]=fast.find(r=>!seats.includes(r.symbol))?.symbol||null;challenges[i]=null;}
    const outsiders=fast.filter(r=>!seats.includes(r.symbol));
    if(outsiders.length&&seats.every(Boolean)){
      const i=byFast.get(seats[0]).score<=byFast.get(seats[1]).score?0:1;
      const challenger=outsiders[0];
      if(challenger.score>byFast.get(seats[i]).score+10){
        challenges[1-i]=null;const prior=challenges[i];
        challenges[i]={symbol:challenger.symbol,count:prior?.symbol===challenger.symbol?prior.count+1:1};
        if(challenges[i].count>=2){events.push({time:t,type:'seat_replaced',symbol:seats[i],replacement:challenger.symbol});seats[i]=challenger.symbol;challenges[i]=null;}
      }else challenges.fill(null);
    }else challenges.fill(null);
    const selected=seats.filter(Boolean).map(s=>({...byFast.get(s),channel:'impulse'}));
    for(const r of old){if(selected.length>=10)break;if(!selected.some(q=>q.symbol===r.symbol))selected.push({...r,channel:'persistent'});}
    selected.forEach((r,i)=>r.rank=i+1);
    assert(selected.length<=10);assert(new Set(selected.map(r=>r.symbol)).size===selected.length);
    assert(selected.every(r=>symbols.includes(r.symbol)));
    snapshots.push({as_of:t,bar_time:t-60,old:old.slice(0,10),old_all:old,new:selected,impulses:fast,
      invalid:symbols.filter(s=>!features[s].valid),impulse_seats:[...seats]});
  }
  for(const s of symbols)if(states[s].leg)legRecords.push({...states[s].leg,end:until,end_reason:'right_censored'});
  return {snapshots,events,legs:legRecords,referenceChecks};
}
function membershipSummary(snaps,key,symbol){
  let runs=[],current=null,entries=0,exits=0,previous=false;
  for(const s of snaps){
    const row=s[key].find(r=>r.symbol===symbol),inside=!!row;
    if(inside&&!previous){entries++;current={first_confirmed:s.as_of,last_confirmed:s.as_of,snapshots:1,min_rank:row.rank,max_rank:row.rank};runs.push(current);}
    else if(inside){current.last_confirmed=s.as_of;current.snapshots++;current.min_rank=Math.min(current.min_rank,row.rank);current.max_rank=Math.max(current.max_rank,row.rank);}
    if(!inside&&previous)exits++;previous=inside;
  }
  return {covered:snaps.filter(s=>s[key].some(r=>r.symbol===symbol)).length,observations:snaps.length,entries,exits,
    first_confirmed:runs[0]?.first_confirmed??null,longest_snapshots:Math.max(0,...runs.map(r=>r.snapshots)),runs};
}
function turnover(snaps,key){
  let adds=0,removes=0,changes=0;
  for(let i=1;i<snaps.length;i++){
    const a=new Set(snaps[i-1][key].map(r=>r.symbol)),b=new Set(snaps[i][key].map(r=>r.symbol));
    const ad=[...b].filter(s=>!a.has(s)).length,rm=[...a].filter(s=>!b.has(s)).length;
    adds+=ad;removes+=rm;changes+=ad+rm>0;
  }
  return {adds,removes,changed_batches:changes,transitions:Math.max(0,snaps.length-1)};
}
function main(){
  const started=performance.now();
  for(const [name,hash]of Object.entries(manifest.files))assert.equal(crypto.createHash('sha256').update(fs.readFileSync(path.join(HERE,'inputs',name))).digest('hex'),hash);
  const result=run(frame,five,END,true);
  const cacheRanks=frame.ranks;
  const reconstructed=result.snapshots.at(-1).old;
  assert.deepEqual(reconstructed.map(r=>r.symbol),cacheRanks.map(r=>r.symbol));
  const cacheMaxScoreError=Math.max(...cacheRanks.map((r,i)=>Math.abs(r.score-reconstructed[i].score)));
  assert(cacheMaxScoreError<1e-4);
  const checks=[];
  for(const label of ['10:30','14:15','14:38']){
    const until=START+(Number(label.slice(0,2))*60+Number(label.slice(3))-570)*60;
    const expected=result.snapshots.filter(s=>s.as_of<=until);
    assert.deepEqual(run(frame,five,until).snapshots,expected);
    const changed=structuredClone(frame),changedFive=structuredClone(five);
    for(const row of Object.values(changed.series))for(const p of row.points)if(p[0]+60>until){p[1]*=7;p[2]*=3;p[7]*=5;p[8]=-p[8];p[10]=-p[10];}
    for(const row of Object.values(changedFive))for(const b of row.history)if(b[0]+300>until){b[1]*=4;b[2]*=5;b[3]*=2;b[4]*=3;b[6]*=8;}
    assert.deepEqual(run(changed,changedFive,until).snapshots,expected);
    checks.push({cutoff:label,prefix_equal:true,future_corruption_equal:true,batches:expected.length});
  }
  const prepared=prepareFive(five),emaChecks=[];
  for(const s of symbols){const source=five[s],p=prepared[s].find(p=>p.time===source.confirmed_time);if(p&&finite(source.confirmed_ema9))emaChecks.push({symbol:s,error:Math.abs(p.ema9-source.confirmed_ema9)});}
  assert(emaChecks.length===symbols.length);assert(emaChecks.every(c=>c.error<1e-4));
  const target=result.snapshots.filter(s=>clock(s.bar_time)>='14:08'&&clock(s.bar_time)<'14:38');
  assert.equal(target.length,30);
  const allPool=symbols.map(s=>({symbol:s,old:membershipSummary(result.snapshots,'old',s),new:membershipSummary(result.snapshots,'new',s),
    window_old:membershipSummary(target,'old',s),window_new:membershipSummary(target,'new',s)}));
  const nvda=allPool.find(r=>r.symbol==='NASDAQ:NVDA');
  const validation={source_hashes:true,method_sha256:crypto.createHash('sha256').update(fs.readFileSync(path.join(HERE,'method.json'))).digest('hex'),
    replay_sha256:crypto.createHash('sha256').update(fs.readFileSync(__filename)).digest('hex'),baseline_reference_batches:result.referenceChecks,cacheMaxScoreError,prefix_checks:checks,
    ema9_aligned_stocks:emaChecks.length,ema9_max_error:Math.max(...emaChecks.map(c=>c.error)),no_duplicates:true,only_closed_inputs:true,capacity:10,
    parameter_search:false,execution_modules_imported:false,elapsed_seconds:(performance.now()-started)/1000};
  const summary={day:frame.day,first_confirmation:START+60,last_confirmation:END,stocks:symbols.length,reference_symbols:manifest.references.length,
    batches:result.snapshots.length,nvda,turnover:{old:turnover(result.snapshots,'old'),new:turnover(result.snapshots,'new'),
      window_old:turnover(target,'old'),window_new:turnover(target,'new')},
    membership_difference_batches:result.snapshots.filter(s=>s.old.map(r=>r.symbol).sort().join()!==s.new.map(r=>r.symbol).sort().join()).length,
    impulse_starts:result.events.filter(e=>e.type==='start').length,impulse_stocks:new Set(result.events.filter(e=>e.type==='start').map(e=>e.symbol)).size,
    window:target.map(s=>({bar_time:s.bar_time,confirmed_at:s.as_of,old_rank:s.old_all.find(r=>r.symbol==='NASDAQ:NVDA')?.rank??null,
      new_rank:s.new.find(r=>r.symbol==='NASDAQ:NVDA')?.rank??null,new_channel:s.new.find(r=>r.symbol==='NASDAQ:NVDA')?.channel??null,
      fast:s.impulses.find(r=>r.symbol==='NASDAQ:NVDA')||null,old:s.old.map(r=>r.symbol),new:s.new.map(r=>r.symbol)}))};
  fs.writeFileSync(path.join(HERE,'minute-rankings.jsonl'),result.snapshots.map(r=>JSON.stringify(r)).join('\n')+'\n');
  dump('events.json',result.events);dump('impulse-legs.json',result.legs);dump('all-pool-summary.json',allPool);dump('summary.json',summary);dump('verification.json',validation);
  dump('five-minute-features.json',prepared);
  console.log(JSON.stringify({nvda_window_old:nvda.window_old,nvda_window_new:nvda.window_new,turnover:summary.turnover,impulse_starts:summary.impulse_starts,validation},null,2));
}
if(require.main===module)main();
module.exports={run,golden,baseline,prepareFive,frame,five,START,END,symbols};
