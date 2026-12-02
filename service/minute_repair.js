'use strict';
// Read-only candle repair. No broker, TV indicators, or fabricated prices.
const fs=require('node:fs');
const path=require('node:path');
const {createHash}=require('node:crypto');
const checksum=records=>createHash('sha256').update(JSON.stringify(records)).digest('hex');
const {stockSession}=require('./market_session');
const {rankingSession}=require('./ranking_session');
function validBar(b){return b&&Number.isSafeInteger(b.time)&&b.time%60===0
  &&['open','high','low','close','volume'].every(k=>Number.isFinite(b[k]))
  &&Math.min(b.open,b.high,b.low,b.close)>0&&b.volume>=0
  &&b.high>=Math.max(b.open,b.close,b.low)&&b.low<=Math.min(b.open,b.close,b.high);}
function findMinuteGaps(rows,cutoff){
  if(!Number.isSafeInteger(cutoff)||cutoff%60||!rows?.length)return [];
  const scope=rankingSession(cutoff-60);
  if(!scope.regular)return [];
  // Never append fetched bars beyond the subscription's actual newest candle.
  const last=Math.max(...rows.filter(validBar).map(b=>b.time)),end=Math.min(cutoff,last);
  if(end<=scope.opening)return [];
  const have=new Set(rows.filter(validBar).map(b=>b.time)),missing=[];
  for(let t=scope.opening;t<end;t+=60)if(!have.has(t))missing.push(t);
  return missing;
}
function metadataKey(symbol,infos,session){return JSON.stringify([symbol,session,
  infos?.full_name||infos?.pro_name||symbol,infos?.timezone||null,
  infos?.minmov??infos?.minmove??null,infos?.pricescale??null]);}
function verifyMetadata(infos,metadata,session,symbol){return ['regular','extended'].includes(session)
  &&metadata?.session===session&&infos?.subsession_id===session
  &&metadata.resolved_symbol===(infos.full_name||infos.pro_name||symbol)
  &&metadata.timezone===infos.timezone
  &&(metadata.minmove??null)===(infos.minmov??infos.minmove??null)
  &&(metadata.pricescale??null)===(infos.pricescale??null);}
function mergeRepairRows(live,restored,cutoff){
  const valid=live.filter(validBar),current=new Map(live.map(b=>[b.time,b]));
  const first=Math.min(...valid.map(b=>b.time)),last=Math.max(...valid.map(b=>b.time));
  for(const b of restored||[]){
    if(validBar(b)&&b.time>=first&&b.time<last&&b.time+60<=cutoff&&!current.has(b.time))current.set(b.time,b);
  }
  return [...current.values()].sort((a,b)=>a.time-b.time);
}
function createMinuteRepair({fetch,cachePath=null,onRepair=()=>{},onStatus=()=>{},
  clock=()=>Date.now()/1000,graceSeconds=20,retrySeconds=60,maxAttempts=3,maxPerRound=2}={}){
  const observed=new Map(),records=new Map();let busy=false,stopped=false,lastCutoff=0,cacheError='',nextScan=0;
  if(cachePath&&fs.existsSync(cachePath)){
    try{
      if(fs.statSync(cachePath).size>8*1024*1024)throw Error('分钟修复缓存超出限制');
      const data=JSON.parse(fs.readFileSync(cachePath,'utf8'));
      if(data.version!==1||!Array.isArray(data.records))throw Error('分钟修复缓存版本错误');
      if(data.checksum!==checksum(data.records))throw Error('分钟修复缓存校验失败');
      for(const r of data.records){
        if(typeof r.key!=='string'||!Number.isInteger(r.attempts)||r.attempts<0||r.attempts>maxAttempts
          ||!Array.isArray(r.rows)||!r.rows.every(validBar))throw Error('分钟修复缓存记录无效');
        records.set(r.key,r);
      }
    }catch(error){cacheError=String(error.message||error);}
  }
  async function save(){
    if(!cachePath)return;
    if(cacheError)throw Error(cacheError);
    // This is a derived warm-start cache, not the research archive.
    const keep=new Set([...new Set([...records.values()].map(r=>r.day))].sort().slice(-7));
    for(const [key,r] of records)if(!keep.has(r.day))records.delete(key);
    const temporary=cachePath+'.'+process.pid+'.tmp';
    await fs.promises.mkdir(path.dirname(cachePath),{recursive:true});
    const values=[...records.values()];
    await fs.promises.writeFile(temporary,JSON.stringify({version:1,records:values,checksum:checksum(values)}),{mode:0o600});
    await fs.promises.rename(temporary,cachePath);
  }
  function recordFor(row,cutoff){
    const day=stockSession(cutoff-60,'regular').day,key=row.identity+'/'+day;
    return records.get(key)||{key,day,symbol:row.symbol,identity:row.identity,attempts:0,rows:[],next_at:0};
  }
  function hydrated(row,cutoff){return mergeRepairRows(row.rows,recordFor(row,cutoff).rows,cutoff);}
  function status(){
    const pending=[],cutoff=lastCutoff||Math.floor(clock()/60)*60;
    for(const row of observed.values()){
      const missing=findMinuteGaps(hydrated(row,cutoff),cutoff);
      if(missing.length){const r=recordFor(row,cutoff);pending.push({symbol:row.symbol,missing:missing.length,
        first_missing:missing[0],last_missing:missing.at(-1),attempts:r.attempts,
        state:r.attempts>=maxAttempts?'exhausted':busy?'repairing':'pending',error:r.error||''});}
    }
    return {version:1,active:busy,pending,cache_error:cacheError,max_attempts:maxAttempts};
  }
  function notify(){try{onStatus(status());}catch{}}
  function observe(symbol,rows,infos,session='regular'){
    if(stopped||!['regular','extended'].includes(session)||infos?.subsession_id!==session)return rows;
    const identity=metadataKey(symbol,infos,session),old=observed.get(symbol);
    const row={symbol,rows,infos:{...infos},session,identity,generation:old?.identity===identity?old.generation:{},
      seen_at:old?.identity===identity?old.seen_at:clock()};
    observed.set(symbol,row);return hydrated(row,Math.floor(clock()/60)*60);
  }
  async function pump(now=clock()){
    if(stopped||busy||now<nextScan)return;
    nextScan=now+5;
    const closed=[...observed.values()].flatMap(r=>r.rows.filter(b=>validBar(b)&&b.time+60<=now
      &&rankingSession(b.time).regular).map(b=>b.time+60));
    lastCutoff=Math.max(0,...closed);
    if(!lastCutoff)return;
    const candidates=[...observed.values()].filter(row=>{
      const record=recordFor(row,lastCutoff);
      return now-row.seen_at>=graceSeconds&&record.attempts<maxAttempts&&now>=record.next_at
        &&findMinuteGaps(hydrated(row,lastCutoff),lastCutoff).length;
    });
    if(!candidates.length||cacheError){notify();return;}
    busy=true;notify();let requests=0;
    try{
      for(const row of candidates){
        if(stopped||requests>=maxPerRound)break;
        if(now-row.seen_at<graceSeconds)continue;
        const missing=findMinuteGaps(hydrated(row,lastCutoff),lastCutoff);
        if(!missing.length)continue;
        const record=recordFor(row,lastCutoff);
        if(record.attempts>=maxAttempts||now<record.next_at||cacheError)continue;
        requests++;record.attempts++;record.next_at=now+retrySeconds;records.set(record.key,record);
        try{
          await save();
          const requestCutoff=lastCutoff,scope=stockSession(requestCutoff-60,'regular');
          const response=await fetch(row.symbol,{timeframe:'1',range:Math.min(400,Math.ceil((requestCutoff-scope.opening)/60)+5),
            to:requestCutoff,session:row.session,timeout:15000});
          const current=observed.get(row.symbol);
          if(stopped||current?.generation!==row.generation)continue;
          if(!verifyMetadata(row.infos,response?.metadata,row.session,row.symbol))throw Error('补取标的／时段／价格单位与实时订阅不一致');
          const wanted=new Set(missing),seen=new Map();
          for(const b of response.bars||[]){
            if(!validBar(b)||b.time+60>requestCutoff||!wanted.has(b.time))continue;
            if(seen.has(b.time)&&JSON.stringify(seen.get(b.time))!==JSON.stringify(b))throw Error('补取分钟重复且价格不一致');
            seen.set(b.time,b);
          }
          record.rows=[...new Map([...record.rows,...seen.values()].map(b=>[b.time,b])).values()].sort((a,b)=>a.time-b.time);
          record.error=seen.size?'':'源端未返回所缺分钟，保留缺口';record.recovered=(record.recovered||0)+seen.size;
          await save();
          if(seen.size)await onRepair(row.symbol,[...seen.values()],row.infos);
        }catch(error){record.error=String(error.message||error);try{await save();}catch{}}
        notify();
      }
    }finally{busy=false;notify();}
  }
  return {observe,pump,status,reset(symbol){observed.delete(symbol);},close(){stopped=true;}};
}
module.exports={validBar,findMinuteGaps,metadataKey,verifyMetadata,mergeRepairRows,createMinuteRepair};
