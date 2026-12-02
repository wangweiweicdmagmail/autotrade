'use strict';
// Offline candidate-score experiment; never imports production execution services.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),crypto=require('node:crypto');
const B=require('./baseline-replay.cjs');
const HERE=__dirname,read=n=>JSON.parse(fs.readFileSync(path.join(HERE,n)));
const manifest=read('source-manifest.json'),method=read('method.json'),END=manifest.common_until;
const clock=t=>new Intl.DateTimeFormat('en-GB',{timeZone:'America/New_York',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(t*1000));
const dump=(n,x)=>fs.writeFileSync(path.join(HERE,n),JSON.stringify(x,null,2)+'\n');
function feature(closed,d,t){
  const b=closed.at(-1),p1=closed.at(-2),p3=closed.at(-4),six=closed.slice(-6);
  if(!b||!p3||six.length!==6||b.known_at!==Math.floor(t/300)*300||!(b.atr>0)
    ||six.some(q=>!(q.ema9>0)||!(q.close>0)))return null;
  assert(closed.every(q=>q.known_at<=t));
  const slope=(b.ema9-p3.ema9)/(3*b.atr),aligned=d*slope,u=Math.max(0,aligned);
  const rate=ps=>ps.filter(q=>d*(q.close-q.ema9)>0).length/ps.length;
  const success=rate(six),bias=(b.close-b.ema9)/b.atr;
  let consecutive=0;for(const q of closed.toReversed()){if(d*(q.close-q.ema9)<=0)break;consecutive++;}
  return {ema9:b.ema9,ema9_bar:b.time,ema9_known_at:b.known_at,atr:b.atr,slope3_atr:slope,aligned_slope:aligned,
    slope_score:100*u/(u+.1),classification6:success,classification_score:100*success,
    classification20:closed.length>=20?rate(closed.slice(-20)):null,consecutive_same_side:consecutive,
    single_step_slope_atr:(b.ema9-p1.ema9)/b.atr,bias_atr:bias,bias_pct:100*(b.close/b.ema9-1)};
}
function score(oldScore,f){
  return method.weights.old_vwap_score*oldScore+method.weights.ema9_slope_score*f.slope_score
    +method.weights.classification_score*f.classification_score;
}
function compare(a,b){return b.score-a.score||b.aligned_slope-a.aligned_slope||b.classification6-a.classification6||b.old_score-a.old_score||a.symbol.localeCompare(b.symbol);}
function replay(source=B.frame,fiveSource=B.five,until=END,verify=false){
  const base=B.run(source,fiveSource,until,verify),fives=B.prepareFive(fiveSource);
  const snapshots=base.snapshots.map(s=>{
    const ranked=[],unavailable=[];
    for(const old of s.old_all){
      const f=feature(fives[old.symbol].filter(q=>q.known_at<=s.as_of),old.direction_sign,s.as_of);
      if(!f){unavailable.push(old.symbol);continue;}
      const points={vwap:method.weights.old_vwap_score*old.score,slope:method.weights.ema9_slope_score*f.slope_score,
        classification:method.weights.classification_score*f.classification_score};
      ranked.push({...old,...f,old_rank:old.rank,old_score:old.score,score:score(old.score,f),points});
    }
    ranked.sort(compare);ranked.forEach((r,i)=>r.rank=i+1);
    assert(ranked.every(r=>r.score>=0&&r.score<=100));
    const v2=ranked.slice(0,10);assert.equal(new Set(v2.map(r=>r.symbol)).size,v2.length);
    return {as_of:s.as_of,bar_time:s.bar_time,old:s.old,v1:s.new,v2,old_all:s.old_all,v2_all:ranked,
      no_confirmed5m:unavailable,invalid1m:s.invalid};
  });
  return {snapshots,baseline_checks:base.referenceChecks};
}
function summarize(snaps,key,symbol){
  const present=s=>s[key].find(r=>r.symbol===symbol);let runs=[],run=null,prior=false,entries=0,exits=0;
  for(const s of snaps){const r=present(s),inside=!!r;
    if(inside&&!prior){entries++;run={first:s.as_of,last:s.as_of,count:1,best:r.rank,worst:r.rank};runs.push(run);}
    else if(inside){run.last=s.as_of;run.count++;run.best=Math.min(run.best,r.rank);run.worst=Math.max(run.worst,r.rank);}
    else if(prior)exits++;prior=inside;
  }
  return {observations:snaps.length,covered:snaps.filter(present).length,first:runs[0]?.first??null,entries,exits,
    longest:Math.max(0,...runs.map(r=>r.count)),top1:snaps.filter(s=>present(s)?.rank===1).length,
    top3:snaps.filter(s=>(present(s)?.rank??99)<=3).length,top6:snaps.filter(s=>(present(s)?.rank??99)<=6).length,runs};
}
function turn(snaps,key){let adds=0,removes=0,changed=0;for(let i=1;i<snaps.length;i++){
  const a=new Set(snaps[i-1][key].map(r=>r.symbol)),b=new Set(snaps[i][key].map(r=>r.symbol));
  const plus=[...b].filter(s=>!a.has(s)).length,minus=[...a].filter(s=>!b.has(s)).length;adds+=plus;removes+=minus;changed+=plus+minus>0;
}return {adds,removes,changed_batches:changed,transitions:snaps.length-1};}
function verifyFeature(){
  // Each historic candle must be classified against its own EMA, not the current one.
  const ps=Array.from({length:6},(_,i)=>({time:300*i,known_at:300*(i+1),ema9:100+i,close:i%2?99+i:101+i,atr:2}));
  const f=feature(ps,1,1800);assert.equal(f.classification6,.5);
  const equality=ps.map(q=>({...q,close:q.ema9}));assert.equal(feature(equality,1,1800).classification6,0);
  const mirror=ps.map(q=>({...q,close:300-q.close,ema9:300-q.ema9}));
  const fm=feature(mirror,-1,1800);assert.equal(fm.classification6,f.classification6);assert(Math.abs(fm.slope_score-f.slope_score)<1e-10);
  const opposed=feature(ps,-1,1800);assert.equal(opposed.slope_score,0);
  assert.equal(score(70,f),score(70,{...f,bias_atr:1e20,bias_pct:-1e30}));
  const a={symbol:'A',score:50,aligned_slope:.1,classification6:1,old_score:60,bias_atr:2};
  const b={...a,symbol:'B',bias_atr:1000};assert(compare(a,b)<0);assert(compare({...a,bias_atr:-999},b)<0);
  assert.equal(feature(ps,1,1801).ema9_known_at,1800);assert.equal(feature(ps,1,2100),null);
  return {own_bar_classification:true,equality_not_success:true,long_short_mirror:true,opposing_slope_zero:true,bias_no_score_or_tie:true,closed5m_only:true};
}
function main(){
  const started=performance.now(),hash=p=>crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex');
  for(const [name,value]of Object.entries(manifest.files))assert.equal(hash(path.join(HERE,'inputs',name)),value);
  assert.equal(hash(path.join(HERE,'baseline-replay.cjs')),manifest.baseline_replay_sha256);
  const result=replay(B.frame,B.five,END,true),checks=[];
  for(const label of ['10:30','14:08','14:10','14:38']){
    const until=B.START+(Number(label.slice(0,2))*60+Number(label.slice(3))-570)*60;
    const prefix=result.snapshots.filter(s=>s.as_of<=until);
    assert.deepEqual(replay(B.frame,B.five,until).snapshots,prefix);
    const changed=structuredClone(B.frame),five=structuredClone(B.five);
    for(const r of Object.values(changed.series))for(const p of r.points)if(p[0]+60>until){p[1]*=8;p[2]*=3;p[7]*=6;p[8]=-p[8];p[10]=-p[10];}
    for(const r of Object.values(five))for(const p of r.history)if(p[0]+300>until){p[1]*=3;p[2]*=5;p[3]*=2;p[4]*=4;p[6]*=7;}
    assert.deepEqual(replay(changed,five,until).snapshots,prefix);checks.push({cutoff:label,prefix_equal:true,future_corruption_equal:true});
  }
  const window=result.snapshots.filter(s=>clock(s.bar_time)>='14:08'&&clock(s.bar_time)<'14:38');assert.equal(window.length,30);
  const keys=['old','v1','v2'];
  const pool=B.symbols.map(symbol=>({symbol,full:Object.fromEntries(keys.map(k=>[k,summarize(result.snapshots,k,symbol)])),window:Object.fromEntries(keys.map(k=>[k,summarize(window,k,symbol)]))}));
  const observers={};for(const symbol of ['NASDAQ:NVDA','NASDAQ:NFLX']){
    const p=pool.find(p=>p.symbol===symbol);observers[symbol]=p;
    // Trace the actual continuous run already present at the first window snapshot.
    const at=window[0].as_of;
    p.entered_before_window=Object.fromEntries(keys.map(k=>{const run=p.full[k].runs.find(r=>r.first<=at&&r.last>=at);return[k,run?run.first:null];}));
  }
  const pair=window.map(s=>({bar_time:s.bar_time,confirmed_at:s.as_of,stocks:Object.fromEntries(['NASDAQ:NVDA','NASDAQ:NFLX'].map(symbol=>{
    const old=s.old_all.find(r=>r.symbol===symbol),v1=s.v1.find(r=>r.symbol===symbol),v2=s.v2_all.find(r=>r.symbol===symbol);
    return[symbol,{old_rank:old?.rank??null,v1_rank:v1?.rank??null,v2_rank:v2?.rank??null,v2_points:v2?.points??null,
      v2_score:v2?.score??null,ema9_slope3:v2?.slope3_atr??null,classification6:v2?.classification6??null,
      bias_atr:v2?.bias_atr??null,ema9_known_at:v2?.ema9_known_at??null}];}))}));
  const summary={day:B.frame.day,until:END,cache_as_of:B.frame.as_of,stocks:B.symbols.length,batches:result.snapshots.length,
    weights:method.weights,observers,turnover:Object.fromEntries(keys.map(k=>[k,turn(result.snapshots,k)])),window_turnover:Object.fromEntries(keys.map(k=>[k,turn(window,k)])),window:pair,
    last:Object.fromEntries(keys.map(k=>[k,result.snapshots.at(-1)[k]])),
    nvda_ahead_of_nflx:pair.filter(r=>r.stocks['NASDAQ:NVDA'].v2_rank!==null&&(r.stocks['NASDAQ:NVDA'].v2_rank<(r.stocks['NASDAQ:NFLX'].v2_rank??99))).length};
  const verification={source_hashes:true,method_sha256:hash(path.join(HERE,'method.json')),script_sha256:hash(__filename),baseline_checks:result.baseline_checks,
    prefix_checks:checks,features:verifyFeature(),parameter_search:false,live_changes:false,elapsed_seconds:(performance.now()-started)/1000};
  dump('summary.json',summary);dump('all-pool-summary.json',pool);dump('verification.json',verification);
  fs.writeFileSync(path.join(HERE,'minute-rankings.jsonl'),result.snapshots.map(r=>JSON.stringify(r)).join('\n')+'\n');
  dump('five-minute-features.json',B.prepareFive(B.five));
  console.log(JSON.stringify({until:clock(END),observers,turnover:summary.turnover,nvda_ahead:summary.nvda_ahead_of_nflx,verification},null,2));
}
if(require.main===module)main();
module.exports={feature,score,compare,replay,summarize};
