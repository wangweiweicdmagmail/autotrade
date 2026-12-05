'use strict';
const fs=require('node:fs'),path=require('node:path');
const root=path.resolve(__dirname,'../../../..');
const {fetchDataset}=require(root+'/service/history_bars');
const {createMarketClient}=require(root+'/service/tv_market_proxy');
(async()=>{
 const client=await createMarketClient(require(root+'/node_modules/@mathieuc/tradingview'),JSON.parse(fs.readFileSync(root+'/service/creds.json','utf8')));
 try{
  const data=await fetchDataset(client,'NYSE:ORCL',{range:600,session:'extended',to:Date.parse('2026-12-04T00:55:00Z')/1000});
  fs.writeFileSync(__dirname+'/dataset.json',JSON.stringify(data));
  console.log(JSON.stringify({symbol:data.symbol,session:data.metadata.session,five_minute_bars:data.bars.length,minute_bars:data.minute_bars.length}));
 }finally{await client.end();}
})().catch(error=>{console.error(error.message);process.exitCode=1;});
