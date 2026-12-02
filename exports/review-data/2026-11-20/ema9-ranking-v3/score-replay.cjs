'use strict';
// Offline research: change the classification window only; no execution imports.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),crypto=require('node:crypto');
const B=require('./baseline-replay.cjs'),V2=require('./v2-reference.cjs');
const HERE=__dirname,read=n=>JSON.parse(fs.readFileSync(path.join(HERE,n)));
const manifest=read('source-manifest.json'),method=read('method.json'),END=manifest.common_until;
const clock=t=>new Intl.DateTimeFormat('en-GB',{timeZone:'America/New_York',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(t*1000));
const dump=(n,v)=>fs.writeFileSync(path.join(HERE,n),JSON.stringify(v,null,2)+'\n');
function classify15(minutes,emaByKnown,d,t,sessionOpen=B.START){
  const start=Math.max(sessionOpen,t-900),evidence=[];
  if(t<=start||![-1,1].includes(d)||t%60)return null;
  for(let stamp=start;stamp<t;stamp+=60){
    const p=minutes.get(stamp),end=stamp+60,expected=Math.floor(end/300)*300,q=emaByKnown.get(expected);
    if(!p||p[0]!==stamp||!(p[7]>0)||!q||q.known_at!==expected||!(q.ema9>0))return null;
    assert(q.known_at<=end&&end<=t);
    evidence.push({bar_time:stamp,confirmed_at:end,close:p[7],ema9:q.ema9,ema9_known_at:q.known_at,correct:d*(p[7]-q.ema9)>0});
  }
  const correct=evidence.filter(r=>r.correct).length;
  return {rate:correct/evidence.length,correct,n:evidence.length,start_bar:start,end_bar:t-60,evidence};
}
function compare(a,b){return b.score-a.score||b.aligned_slope-a.aligned_slope||b.classification15m-a.classification15m||b.old_score-a.old_score||a.symbol.localeCompare(b.symbol);}
function replay(source=B.frame,fiveSource=B.five,until=END,verify=false){
  const v2=V2.replay(source,fiveSource,until,verify),fives=B.prepareFive(fiveSource);
  const minutes=Object.fromEntries(B.symbols.map(s=>[s,new Map(source.series[s].points.map(p=>[p[0],p]))]));
  const emas=Object.fromEntries(B.symbols.map(s=>[s,new Map(fives[s].map(q=>[q.known_at,q]))]));
  const snapshots=v2.snapshots.map(s=>{
    const ranked=[],unavailable=[];
    for(const row of s.v2_all){
      const c=classify15(minutes[row.symbol],emas[row.symbol],row.direction_sign,s.as_of);
      if(!c){unavailable.push(row.symbol);continue;}
      const f={...row,classification_score:100*c.rate,classification15m:c.rate,classification_sample_count:c.n,
        classification_correct_count:c.correct,classification_start_bar:c.start_bar,classification_end_bar:c.end_bar};
      f.points={...row.points,classification:method.weights.classification_score*f.classification_score};
      f.score=V2.score(row.old_score,f);ranked.push(f);
    }
    ranked.sort(compare);ranked.forEach((r,i)=>r.rank=i+1);
    const v3=ranked.slice(0,10);assert.equal(new Set(v3.map(r=>r.symbol)).size,v3.length);assert(ranked.every(r=>r.score>=0&&r.score<=100));
    return {...s,v3,v3_all:ranked,unavailable_classification15m:unavailable};
  });
  return {snapshots,baseline_checks:v2.baseline_checks};
}
function turn(snaps,key){let adds=0,removes=0,changed=0;for(let i=1;i<snaps.length;i++){
  const a=new Set(snaps[i-1][key].map(r=>r.symbol)),b=new Set(snaps[i][key].map(r=>r.symbol));
  const ad=[...b].filter(s=>!a.has(s)).length,rm=[...a].filter(s=>!b.has(s)).length;adds+=ad;removes+=rm;changed+=ad+rm>0;
}return{adds,removes,changed_batches:changed,transitions:snaps.length-1};}
function verifyClassification(){
  const qs=[900,1200,1500,1800,2100].map((t,i)=>({known_at:t,ema9:100+10*i})),emas=new Map(qs.map(q=>[q.known_at,q]));
  const minutes=new Map();for(let stamp=900;stamp<1800;stamp+=60){const ref=emas.get(Math.floor((stamp+60)/300)*300);minutes.set(stamp,[stamp,0,0,0,0,0,0,ref.ema9+1]);}
  const c=classify15(minutes,emas,1,1800,900);assert.equal(c.n,15);assert.equal(c.rate,1);
  // The last/current EMA would incorrectly classify most earlier samples.
  assert.equal([...minutes.values()].filter(p=>p[7]>emas.get(1800).ema9).length,1);
  assert.equal(c.evidence.at(-2).ema9_known_at,1500);assert.equal(c.evidence.at(-1).ema9_known_at,1800);
  const equality=new Map(c.evidence.map(r=>[r.bar_time,[r.bar_time,0,0,0,0,0,0,r.ema9]]));assert.equal(classify15(equality,emas,1,1800,900).rate,0);
  const mirrored=new Map([...minutes].map(([t,p])=>[t,[...p.slice(0,7),300-p[7]]]));
  const mirroredEmas=new Map(qs.map(q=>[q.known_at,{...q,ema9:300-q.ema9}]));assert.equal(classify15(mirrored,mirroredEmas,-1,1800,900).rate,1);
  const missing=new Map(minutes);missing.delete(1440);assert.equal(classify15(missing,emas,1,1800,900),null);
  const missingReference=new Map(emas);missingReference.delete(1800);assert.equal(classify15(minutes,missingReference,1,1800,900),null);
  assert.equal(classify15(minutes,emas,1,960,900).n,1);
  const future=new Map(emas);future.set(2100,{known_at:2100,ema9:9999});assert.deepEqual(classify15(minutes,future,1,1800,900),c);
  const row={symbol:'A',score:50,aligned_slope:1,classification15m:1,old_score:50,bias_atr:999};
  assert(compare(row,{...row,symbol:'B',bias_atr:-999})<0);
  assert.equal(V2.score(50,{slope_score:50,classification_score:50,bias_atr:9999}),V2.score(50,{slope_score:50,classification_score:50,bias_atr:-9999}));
  return{fifteen_clock_minutes:true,historic_ema_asof_each_close:true,five_minute_boundary:true,equality_fails:true,long_short_mirror:true,
    missing_minute_unavailable:true,missing_ema_unavailable:true,startup_partial_explicit:true,future_ema_ignored:true,bias_unscored:true};
}
function main(){
  const started=performance.now(),hash=p=>crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex');
  for(const[n,h]of Object.entries(manifest.files))assert.equal(hash(path.join(HERE,'inputs',n)),h);
  assert.equal(hash(path.join(HERE,'baseline-replay.cjs')),manifest.baseline_replay_sha256);
  assert.equal(hash(path.join(HERE,'v2-reference.cjs')),manifest.v2_reference_sha256);
  const controlPath=path.join(HERE,manifest.v2_control_source);assert.equal(hash(controlPath),manifest.v2_control_sha256);
  const result=replay(B.frame,B.five,END,true),control=fs.readFileSync(controlPath,'utf8').trim().split('\n').map(JSON.parse);
  assert.equal(control.length,result.snapshots.length);
  for(let i=0;i<control.length;i++)for(const key of ['old','v1','v2','v2_all'])assert.deepEqual(result.snapshots[i][key],control[i][key]);
  const prefixChecks=[];for(const label of ['10:30','14:08','14:10','14:38']){
    const until=B.START+(Number(label.slice(0,2))*60+Number(label.slice(3))-570)*60,prefix=result.snapshots.filter(s=>s.as_of<=until);
    assert.deepEqual(replay(B.frame,B.five,until).snapshots,prefix);
    const changed=structuredClone(B.frame),five=structuredClone(B.five);
    for(const r of Object.values(changed.series))for(const p of r.points)if(p[0]+60>until){p[1]*=8;p[2]*=3;p[7]*=6;p[8]=-p[8];p[10]=-p[10];}
    for(const r of Object.values(five))for(const p of r.history)if(p[0]+300>until){p[1]*=3;p[2]*=5;p[3]*=2;p[4]*=4;p[6]*=7;}
    assert.deepEqual(replay(changed,five,until).snapshots,prefix);prefixChecks.push({cutoff:label,prefix_equal:true,future_corruption_equal:true});
  }
  const keys=['old','v2','v3'],window=result.snapshots.filter(s=>clock(s.bar_time)>='14:08'&&clock(s.bar_time)<'14:38');assert.equal(window.length,30);
  const pool=B.symbols.map(symbol=>({symbol,full:Object.fromEntries(keys.map(k=>[k,V2.summarize(result.snapshots,k,symbol)])),
    window:Object.fromEntries(keys.map(k=>[k,V2.summarize(window,k,symbol)]))}));
  const observers=Object.fromEntries(['NASDAQ:NVDA','NASDAQ:NFLX'].map(symbol=>[symbol,pool.find(r=>r.symbol===symbol)]));
  const pairs=window.map(s=>({bar_time:s.bar_time,confirmed_at:s.as_of,stocks:Object.fromEntries(['NASDAQ:NVDA','NASDAQ:NFLX'].map(symbol=>{
    const old=s.old_all.find(r=>r.symbol===symbol),v2=s.v2_all.find(r=>r.symbol===symbol),v3=s.v3_all.find(r=>r.symbol===symbol);
    return[symbol,{old_rank:old?.rank??null,v2_rank:v2?.rank??null,v3_rank:v3?.rank??null,v2_score:v2?.score??null,v3_score:v3?.score??null,
      classification6:v2?.classification6??null,classification15m:v3?.classification15m??null,n:v3?.classification_sample_count??null,
      v3_points:v3?.points??null,ema9_slope3:v3?.slope3_atr??null,bias_atr:v3?.bias_atr??null}];}))}));
  const summary={day:B.frame.day,until:END,batches:result.snapshots.length,stocks:B.symbols.length,weights:method.weights,
    observers,window:pairs,turnover:Object.fromEntries(keys.map(k=>[k,turn(result.snapshots,k)])),
    window_turnover:Object.fromEntries(keys.map(k=>[k,turn(window,k)])),
    nvda_ahead_of_nflx:pairs.filter(r=>r.stocks['NASDAQ:NVDA'].v3_rank!==null&&r.stocks['NASDAQ:NVDA'].v3_rank<(r.stocks['NASDAQ:NFLX'].v3_rank??99)).length};
  const prepared=B.prepareFive(B.five),evidence=window.map(s=>({as_of:s.as_of,stocks:Object.fromEntries(['NASDAQ:NVDA','NASDAQ:NFLX'].map(symbol=>{
    const r=s.v3_all.find(r=>r.symbol===symbol);return[symbol,r?classify15(new Map(B.frame.series[symbol].points.map(p=>[p[0],p])),
      new Map(prepared[symbol].map(q=>[q.known_at,q])),r.direction_sign,s.as_of):null];}))}));
  const validation={source_hashes:true,v2_control_identical_batches:control.length,production_baseline_checks:result.baseline_checks,
    weights_identical:true,prefix_checks:prefixChecks,classification_tests:verifyClassification(),
    method_sha256:hash(path.join(HERE,'method.json')),script_sha256:hash(__filename),live_changes:false,parameter_search:false,
    elapsed_seconds:(performance.now()-started)/1000};
  dump('summary.json',summary);dump('verification.json',validation);dump('all-pool-summary.json',pool);dump('classification-evidence.json',evidence);
  fs.writeFileSync(path.join(HERE,'minute-rankings.jsonl'),result.snapshots.map(s=>JSON.stringify(s)).join('\n')+'\n');
  console.log(JSON.stringify({until:clock(END),observers,turnover:summary.turnover,nvda_ahead:summary.nvda_ahead_of_nflx,validation},null,2));
}
if(require.main===module)main();
module.exports={classify15,compare,replay};
