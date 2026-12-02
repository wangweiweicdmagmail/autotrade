'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');
const {MarketRhythm}=require('../console/static/market-rhythm');
const at=Date.parse('2026-11-19T15:00:00Z')/1000;
function frame(status='cached'){
 return {status,day:'2026-11-19',as_of:at,selected:'NASDAQ:TEST',revision:'verified-cache',
  ranking_snapshot:{version:1,id:'verified-cache',as_of:at,day:'2026-11-19'},
  scoring:{model:'opening15_midpoint_v7',version:7},
  cache_display:{active:true,display_only:true,reason:'股票池已变更'},batch_progress:{waiting:true}};
}
test('cached payload renders on first page load and retains original time and identifier',async t=>{
 const old=global.fetch;t.after(()=>global.fetch=old);
 global.fetch=async()=>({ok:true,json:async()=>frame()});
 const emitted=[],ui={...MarketRhythm.methods,active:true,loading:false,requestId:0,
  positions:[],displayState:null,frame:null,selected:'',locked:false,
  reconcileDisplay(){},publishGrid(){},$emit:(...e)=>emitted.push(e)};
 await ui.refresh();assert.equal(ui.frame.status,'cached');assert.equal(ui.frame.ranking_snapshot.id,'verified-cache');
 assert.match(MarketRhythm.computed.cacheLabel.call(ui),/缓存 2026-11-19 10:00 ET · 仅供查看/);
 assert.equal(emitted[0][0],'frame');assert.equal(ui.error,'');
});
test('view-only cache cannot drive automatic TV seat changes',()=>{
 const calls=[],ui={active:true,frame:frame(),positionsReady:true,displayState:{},rankingView:'mixed',$emit:(...e)=>calls.push(e)};
 MarketRhythm.methods.publishGrid.call(ui);assert.deepEqual(calls,[]);
});
test('minute repair status shows exhausted symbols and does not hide cached timestamp',()=>{
 const ui={frame:frame(),ticker:s=>s.split(':').pop()};
 ui.frame.batch_progress.minute_repair={active:false,pending:[{symbol:'NASDAQ:APP',missing:2,state:'exhausted'}]};
 assert.match(MarketRhythm.computed.repairLabel.call(ui),/APP 2根（重试已达上限）/);
 assert.match(MarketRhythm.template,/cacheLabel/);assert.match(MarketRhythm.template,/batch_progress\?\.message/);
});
