'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs/promises'),os=require('node:os'),path=require('node:path');
const {findMinuteGaps,mergeRepairRows,createMinuteRepair}=require('../service/minute_repair');
const {createCalculator,getDefinition}=require('../service/pinets_runtime');
const {calculateSeries}=require('../service/market_rhythm');
const OPEN=Date.parse('2026-11-18T14:30:00Z')/1000,NOW=OPEN+1805,SYM='NASDAQ:TEST';
const info={full_name:'BATS:TEST',timezone:'America/New_York',minmov:1,pricescale:100,subsession_id:'regular',type:'stock'};
const metadata={resolved_symbol:info.full_name,timezone:info.timezone,minmove:1,pricescale:100,session:'regular',type:'stock'};
const bar=(time,n)=>({time,open:100+n*.1,high:100.2+n*.1,low:99.8+n*.1,close:100.1+n*.1,volume:100});
function dataset(){return [...Array.from({length:50},(_,i)=>bar(OPEN-86400+i*60,i)),...Array.from({length:31},(_,i)=>bar(OPEN+i*60,i+50))];}
function fixture(extra={}){
 let now=NOW,calls=[],fixed=[],notices=[];
 const complete=dataset(),broken=complete.filter(b=>b.time!==OPEN+20*60);
 const repair=createMinuteRepair({clock:()=>now,graceSeconds:0,fetch:async(symbol,options)=>{
   calls.push({symbol,options});return{metadata,bars:complete};},onRepair:(...args)=>fixed.push(args),onStatus:s=>notices.push(s),...extra});
 repair.observe(SYM,broken,info);
 return {repair,calls,fixed,notices,complete,broken,setNow:v=>now=v};
}
test('detects internal and opening gaps without requesting the forming or future minute',()=>{
 const {broken}=fixture();assert.deepEqual(findMinuteGaps(broken,OPEN+1800),[OPEN+1200]);
 assert.deepEqual(findMinuteGaps(broken.filter(b=>b.time!==OPEN),OPEN+1800),[OPEN,OPEN+1200]);
 assert.deepEqual(findMinuteGaps(broken,OPEN),[]);
 const stale=broken.filter(b=>b.time<OPEN+29*60);
 assert(!findMinuteGaps(stale,OPEN+1800).includes(OPEN+29*60));
});
test('merges only missing closed candles; original subscription wins and price time is unchanged',()=>{
 const {broken}=fixture(),quote=broken.at(-1);
 const filled=mergeRepairRows(broken,[bar(OPEN+1200,70),{...quote,close:999},bar(OPEN+2400,99)],OPEN+1800);
 assert.equal(filled.length,broken.length+1);assert.deepEqual(filled.at(-1),quote);
 assert(!filled.some(b=>b.time===OPEN+2400));
});
test('repairs through a read-only 1m request and publishes diagnostic progress',async()=>{
 const f=fixture();await f.repair.pump();assert.equal(f.calls.length,1);
 assert.deepEqual(f.fixed[0][1],[f.complete.find(b=>b.time===OPEN+1200)]);
 assert.equal(f.calls[0].options.timeframe,'1');assert.equal(f.calls[0].options.session,'regular');
 assert.equal(f.calls[0].options.to,OPEN+1800);
 const hydrated=f.repair.observe(SYM,f.broken,info);
 assert.equal(hydrated.length,f.complete.length);assert.deepEqual(f.repair.status().pending,[]);
 f.setNow(NOW+6);await f.repair.pump();assert.equal(f.calls.length,1);
 assert(f.notices.some(s=>s.active));
});
test('verified fills and retry budgets survive restart, in a temporary derived cache',async()=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'minute-repair-'));
 try{
  const file=path.join(dir,'cache.json'),f=fixture({cachePath:file});await f.repair.pump();
  const saved=JSON.parse(await fs.readFile(file));assert.equal(saved.records[0].attempts,1);
  let calls=0;const restored=createMinuteRepair({cachePath:file,clock:()=>NOW,graceSeconds:0,
   fetch:async()=>{calls++;throw Error('must reuse local verified data');}});
  const rows=restored.observe(SYM,f.broken,info);assert.equal(rows.length,f.complete.length);
  await restored.pump();assert.equal(calls,0);
 }finally{await fs.rm(dir,{recursive:true,force:true});}
});
for(const fault of ['session','symbol','scale','timezone'])test('rejects mismatched historical '+fault,async()=>{
 const bad={...metadata};if(fault==='session')bad.session='extended';else if(fault==='symbol')bad.resolved_symbol='NASDAQ:OTHER';
 else if(fault==='scale')bad.pricescale=1000;else bad.timezone='UTC';
 const f=fixture({fetch:async()=>({metadata:bad,bars:dataset()})});await f.repair.pump();
 assert.equal(f.fixed.length,0);assert.equal(f.repair.observe(SYM,f.broken,info).length,f.broken.length);
 assert.match(f.repair.status().pending[0].error,/不一致/);
});
test('source absence is never filled with a forward price and retry stops at three attempts',async()=>{
 let calls=0;const f=fixture({fetch:async()=>{calls++;return{metadata,bars:[]};}});
 for(let i=0;i<5;i++){f.setNow(NOW+i*61);await f.repair.pump();}
 assert.equal(calls,3);assert.equal(f.repair.status().pending[0].state,'exhausted');
 assert.equal(f.repair.observe(SYM,f.broken,info).length,f.broken.length);
});
test('at most two serial requests per round, and concurrent pump calls cannot duplicate a request',async()=>{
 let release,calls=0,active=0,max=0;
 const wait=new Promise(r=>release=r);
 const f=fixture({fetch:async(symbol)=>{calls++;active++;max=Math.max(active,max);await wait;active--;
  return{metadata:{...metadata,resolved_symbol:symbol},bars:dataset()};}});
 for(let i=0;i<4;i++)f.repair.observe('NASDAQ:S'+i,f.broken,{...info,full_name:'NASDAQ:S'+i});
 const first=f.repair.pump();await Promise.resolve();await f.repair.pump();release();await first;
 assert.equal(calls,2);assert.equal(max,1);
});
test('late response after a chart reset is discarded',async()=>{
 let release;const waiting=new Promise(r=>release=r);
 const f=fixture({fetch:async()=>{await waiting;return{metadata,bars:dataset()};}});
 const task=f.repair.pump();await Promise.resolve();f.repair.reset(SYM);f.repair.observe(SYM,f.broken,info);release();await task;
 assert.equal(f.fixed.length,0);assert.equal(f.repair.observe(SYM,f.broken,info).length,f.broken.length);
});
test('indices/default and 24h sessions never enter stock repair',async()=>{
 let calls=0;const repair=createMinuteRepair({clock:()=>NOW,graceSeconds:0,fetch:async()=>{calls++;}});
 repair.observe('CAPITALCOM:NAS100',dataset(),info,'default');
 repair.observe(SYM,dataset(),{...info,subsession_id:'24h'},'24h');await repair.pump();assert.equal(calls,0);
});
test('corrupt derived cache remains intact and blocks unbounded recovery',async()=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'minute-bad-'));
 try{const file=path.join(dir,'bad.json');await fs.writeFile(file,'broken');const f=fixture({cachePath:file});await f.repair.pump();
  assert(f.repair.status().cache_error);assert.equal(await fs.readFile(file,'utf8'),'broken');assert.equal(f.calls.length,0);
 }finally{await fs.rm(dir,{recursive:true,force:true});}
});
test('a verified minute rebuilds real PineTS ST counts and the perception gap without a fresh quote',async()=>{
 const f=fixture();const calc=createCalculator(getDefinition('st_consistency'),{version:require('../package.json').dependencies.pinets});
 const input=bars=>({symbol:SYM,bars,daily:[],metadata});
 const before=await calc(input(f.broken));assert.equal(before.at(-2).ready,0);
 assert.equal(calculateSeries(SYM,f.broken,NOW,[],{marketSession:'regular'}).issue,'minute_gap');
 await f.repair.pump();const recovered=f.repair.observe(SYM,f.broken,info);
 const after=await calc(input(recovered)),baseline=await calc(input(f.complete));
 assert.deepEqual(after,baseline);assert.equal(after.at(-2).ready,1);
 assert.equal(calculateSeries(SYM,recovered,NOW,[],{marketSession:'regular'}).issue,null);
 assert.deepEqual(recovered.at(-1),f.broken.at(-1));
});
test('daemon repair callback wakes minute computation, archives provenance, and never refreshes quote timestamps',()=>{
 const source=require('node:fs').readFileSync(require.resolve('../service/tv_cloud_daemon.js'),'utf8');
 const callback=source.slice(source.indexOf('onRepair:(symbol,rows,infos)=>{'),source.indexOf('  const sleep ='));
 assert(callback.includes("'live_gap_backfill'"));assert(callback.includes('minuteWork?.notify()'));
 assert(!callback.includes('minuteReceivedAt='));assert(!callback.includes('rhythmPrice1m ='));
 assert(source.includes('minuteRepair.observe(symbol,liveRows,chart.infos,requestedSession)'));
});

test('invalid live rows stay visible to downstream validation instead of being silently removed',()=>{
 const rows=dataset();rows.at(-1).close=NaN;
 const merged=mergeRepairRows(rows,[],OPEN+1800);
 assert.equal(merged.length,rows.length);assert(Number.isNaN(merged.at(-1).close));
});
test('a valid-JSON cache with altered historical prices fails its checksum',async()=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'minute-checksum-'));
 try{
  const file=path.join(dir,'data.json'),f=fixture({cachePath:file});await f.repair.pump();
  const edited=JSON.parse(await fs.readFile(file));edited.records[0].rows[0].volume+=10;await fs.writeFile(file,JSON.stringify(edited));
  const g=fixture({cachePath:file});await g.repair.pump();assert.match(g.repair.status().cache_error,/校验失败/);assert.equal(g.calls.length,0);
 }finally{await fs.rm(dir,{recursive:true,force:true});}
});

test('extended repair fetches the matching session, fills only RTH gaps and preserves real premarket',async()=>{
 const complete=dataset(),prefix=[bar(OPEN-19800,80),bar(OPEN-3600,81)];
 const broken=[...complete.slice(0,50),...prefix,...complete.slice(50)].filter(b=>b.time!==OPEN+1200);
 const infos={...info,subsession_id:'extended'},meta={...metadata,session:'extended'};
 let request,repaired=[];
 const repair=createMinuteRepair({clock:()=>NOW,graceSeconds:0,
  fetch:async(s,o)=>{request=o;return{metadata:meta,bars:[bar(OPEN-120,900),...complete]};},
  onRepair:(s,b)=>{repaired=b;}});
 repair.observe(SYM,broken,infos,'extended');await repair.pump();
 assert.equal(request.session,'extended');assert.equal(request.timeout,15000);
 assert.deepEqual(repaired,[complete.find(b=>b.time===OPEN+1200)]);
 const hydrated=repair.observe(SYM,broken,infos,'extended');
 assert.deepEqual(hydrated.filter(b=>b.time<OPEN),broken.filter(b=>b.time<OPEN));
 assert.deepEqual(hydrated.at(-1),broken.at(-1));assert.equal(repair.status().pending.length,0);
 const calc=createCalculator(getDefinition('st_consistency'),{version:require('../package.json').dependencies.pinets});
 assert.equal((await calc({symbol:SYM,bars:hydrated,metadata:meta})).at(-2).ready,1);
 assert.equal(calculateSeries(SYM,hydrated,NOW).issue,null);
});
