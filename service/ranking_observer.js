'use strict';
const {createLocalIndicators}=require('./pinets_live');
const {MINUTE_HISTORY}=require('./market_session');
const {rankingInput}=require('./ranking_session');
const {fiveMinutes}=require('./minute_candles');
const {ema9Evidence}=require('./ema_vwap_ranking');
const {REFERENCES}=require('./market_rhythm');
const keys=['opening_position','st_consistency','dc_breakout','premarket_position'];
// Isolated calculation view: do not overwrite realtime strategy snapshots/quotes.
function createRankingObservers({rhythm,onError=()=>{},clock=()=>Date.now()/1000,makeLocal=createLocalIndicators,makeFiveLocal=makeLocal,adaptiveRanking=false}={}){
 const local=makeLocal({intervalSeconds:60,barLimit:MINUTE_HISTORY,minBars:adaptiveRanking?2:10,workers:2,indicatorKeys:keys,
  onResult(symbol,{outputs}){
   const now=clock();
   const closed=key=>{const value=outputs[key]?.[0];return value&&value.time+60<=now?value:null;};
   rhythm.observeOpeningPosition(symbol,closed('opening_position'),now);
   rhythm.observeStConsistency(symbol,closed('st_consistency'),now);
   rhythm.observeDcBreakout(symbol,closed('dc_breakout'),now);
   rhythm.observePremarketPosition?.(symbol,closed('premarket_position'),now);
  },onError});
 const five=makeFiveLocal({intervalSeconds:300,barLimit:Math.ceil(MINUTE_HISTORY/5),minBars:2,workers:1,indicatorKeys:['e9pb'],historyTail:0,
  onResult(symbol,{outputs,dataset}){
   const last=dataset.bars.at(-1);
   rhythm.observeEma9Five?.(symbol,ema9Evidence(outputs.e9pb||[],dataset.bars,dataset.metadata.session,last.time+300),clock());
  },onError});
 return {
  observe(symbol,rows,infos,receivedAt){
   const selected=rankingInput(rows,clock(),adaptiveRanking?{publicationSeconds:300,includePremarket:true}:{});if(selected.length<2)return;
   local.observe(symbol,[...selected].reverse(),infos,{bar:selected.at(-1),bar_c:selected.at(-2)},[],receivedAt*1000);
   const cutoff=selected.at(-1).time+60,closed=fiveMinutes(selected).filter(b=>b.time+300<=cutoff);
   if(!REFERENCES.has(symbol)&&closed.length>=2)five.observe(symbol,[...closed].reverse(),infos,{bar:closed.at(-1),bar_c:closed.at(-2)},[],receivedAt*1000);
  },
  reset(symbol){local.reset(symbol);five.reset(symbol);},close:()=>Promise.all([local.close(),five.close()]),
 };
}
module.exports={createRankingObservers};
