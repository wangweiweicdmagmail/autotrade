'use strict';
// Same scoring and PineTS EMA5 as production, with caller-supplied causal database candles.
const {calculateSeries,buildFrame}=require('./market_rhythm');
const {createCalculator,getDefinition}=require('./pinets_runtime');
const {stockSession}=require('./market_session');
const {fiveMinutes}=require('./minute_candles');
const {rankingInput,rankingSession}=require('./ranking_session');
const {ema9Evidence}=require('./ema_vwap_ranking');

async function replayRanking({datasets,as_of,day,market_session,adaptiveRanking=true}){
 const requestedAsOf=as_of;
 if(adaptiveRanking)as_of=Math.min(Math.floor(as_of/300)*300,rankingSession(as_of-60).close);
 const sessions=new Set(Object.values(datasets).map(d=>d.metadata?.session));
 const marketSession=market_session||sessions.values().next().value||require('./market_session').STOCK_SESSION;
 if(!['regular','extended'].includes(marketSession)||[...sessions].some(s=>s!==marketSession))throw Error('研究输入时段不一致');
 const version=require('../package-lock.json').packages['node_modules/pinets'].version;
 const calculator=createCalculator(getDefinition('opening_position'),{version}),stCalculator=createCalculator(getDefinition('st_consistency'),{version}),dcCalculator=createCalculator(getDefinition('dc_breakout'),{version}),pmCalculator=createCalculator(getDefinition('premarket_position'),{version}),emaCalculator=createCalculator(getDefinition('e9pb'),{version}),ema9Five={},series={},history={},openingPositions={},stConsistency={},dcBreakout={},premarketPositions={},errors=[];
 for(const [symbol,data] of Object.entries(datasets)){
  try{
   const minute=adaptiveRanking?rankingInput(data.bars,as_of,{publicationSeconds:300,includePremarket:true}):data.bars.filter(b=>b.time+60<=as_of);
   if(!minute.length)throw Error('缺少时点之前的真实K线');
   const openingBars=minute.filter(b=>b.time>=stockSession(as_of-60,'regular').opening);
   const outputs=openingBars.length?await calculator({symbol,metadata:data.metadata,bars:openingBars,daily:[]},{tail:1}):[];
   openingPositions[symbol]=outputs.at(-1);
   stConsistency[symbol]=(await stCalculator({symbol,metadata:data.metadata,bars:minute,daily:[]},{tail:1})).at(-1);
   dcBreakout[symbol]=(await dcCalculator({symbol,metadata:data.metadata,bars:minute,daily:[]},{tail:1})).at(-1);
   premarketPositions[symbol]=(await pmCalculator({symbol,metadata:data.metadata,bars:minute,daily:[]},{tail:1})).at(-1);
   const five=fiveMinutes(minute).filter(b=>b.time+300<=as_of);
   const emaRows=five.length?await emaCalculator({symbol,metadata:data.metadata,bars:five,daily:[]}):[];
   ema9Five[symbol]=ema9Evidence(emaRows,five,data.metadata.session,as_of);
   series[symbol]=calculateSeries(symbol,minute,as_of,[],{marketSession});
  }catch(error){errors.push({symbol,reason:error.message});}
 }
 const frame=buildFrame(series,Object.keys(datasets),as_of,history,{marketSession,openingPositions,stConsistency,dcBreakout,premarketPositions,ema9Five,adaptiveRanking});
 if(frame.as_of!==as_of)errors.push({reason:'requested_minute_unavailable',requested_as_of:as_of,available_as_of:frame.as_of});
 const modelSource=require('crypto').createHash('sha256').update(getDefinition('opening_position').source).digest('hex');
 return {requested_as_of:requestedAsOf,...(frame.ranking_cycle?{ranking_cycle:frame.ranking_cycle}:{}),day:day||frame.day,source_day:frame.day,as_of,source_as_of:frame.as_of,ranks:frame.as_of===as_of?frame.ranks:[],rankings:frame.as_of===as_of?frame.rankings:{mixed:[],long:[],short:[]},scoring:frame.scoring,sortings:frame.as_of===as_of?frame.sortings:{},coverage:frame.coverage,ranking_cohort:frame.ranking_cohort,
  ema9_indicator_source_sha256:require('crypto').createHash('sha256').update(getDefinition('e9pb').source).digest('hex'),
  dc_indicator_source_sha256:require('crypto').createHash('sha256').update(getDefinition('dc_breakout').source).digest('hex'),
  premarket_indicator_source_sha256:require('crypto').createHash('sha256').update(getDefinition('premarket_position').source).digest('hex'),
  st_indicator_source_sha256:require('crypto').createHash('sha256').update(getDefinition('st_consistency').source).digest('hex'),
  errors,indicator_source_sha256:modelSource,pinets_version:version,
  ranking_source_sha256:require('crypto').createHash('sha256').update(require('fs').readFileSync(require.resolve('./rhythm_score'))).update(require('fs').readFileSync(require.resolve('./market_rhythm'))).update(require('fs').readFileSync(require.resolve('./premarket_position'))).update(require('fs').readFileSync(require.resolve('./opening_boundary'))).update(require('fs').readFileSync(require.resolve('./ema_vwap_ranking'))).update(require('fs').readFileSync(require.resolve('./session_range_ranking'))).digest('hex'),
  excluded:frame.coverage.excluded,source_complete:!frame.coverage.missing.length&&!frame.coverage.excluded.length,complete:!frame.coverage.missing.length&&!frame.scoring.pending.length&&!Object.values(frame.sortings||{}).some(v=>v.scoring.pending.length)&&!errors.length};
}
if(require.main===module){const chunks=[];process.stdin.on('data',c=>chunks.push(c));process.stdin.on('end',()=>
 replayRanking(JSON.parse(Buffer.concat(chunks))).then(r=>process.stdout.write(JSON.stringify(r))).catch(e=>{process.stderr.write(e.message);process.exitCode=1}));}
module.exports={replayRanking};
