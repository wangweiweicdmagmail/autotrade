'use strict';
const {createLocalIndicators}=require('./pinets_live');
const {MINUTE_HISTORY}=require('./market_session');
const {rankingInput}=require('./ranking_session');
const keys=['opening_position','st_consistency','dc_breakout','premarket_position'];
// Isolated calculation view: do not overwrite realtime strategy snapshots/quotes.
function createRankingObservers({rhythm,onError=()=>{},clock=()=>Date.now()/1000,makeLocal=createLocalIndicators}={}){
 const local=makeLocal({intervalSeconds:60,barLimit:MINUTE_HISTORY,minBars:10,workers:2,indicatorKeys:keys,
  onResult(symbol,{outputs}){
   const now=clock();
   const closed=key=>{const value=outputs[key]?.[0];return value&&value.time+60<=now?value:null;};
   rhythm.observeOpeningPosition(symbol,closed('opening_position'),now);
   rhythm.observeStConsistency(symbol,closed('st_consistency'),now);
   rhythm.observeDcBreakout(symbol,closed('dc_breakout'),now);
   rhythm.observePremarketPosition?.(symbol,closed('premarket_position'),now);
  },onError});
 return {
  observe(symbol,rows,infos,receivedAt){
   const selected=rankingInput(rows,clock());if(selected.length<2)return;
   local.observe(symbol,[...selected].reverse(),infos,{bar:selected.at(-1),bar_c:selected.at(-2)},[],receivedAt*1000);
  },
  reset:symbol=>local.reset(symbol),close:()=>local.close(),
 };
}
module.exports={createRankingObservers};
