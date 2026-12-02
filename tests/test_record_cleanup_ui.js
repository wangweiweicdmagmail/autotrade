'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
function setup(){
 let options;const requests=[];
 const candidate={lot_id:'fixture',plan_id:'a'.repeat(64),symbol:'NYSE:TEST',target_state:'CLOSED',qty:10};
 vm.runInNewContext(fs.readFileSync(require.resolve('../console/static/app.js'),'utf8'),{
  Vue:{createApp(o){options=o;return{use(){return this},mount(){}}}},ElementPlus:{},localStorage:{getItem(){return null},setItem(){}},
  fetch:async(url,request)=>{requests.push({url,request});return{ok:true,json:async()=>url.endsWith('preview')?{version:1,candidates:[candidate],blocked:[]}:{cleaned:[candidate],lots:[{lot_id:'fixture',state:'CLOSED'}]}}},
 });
 const ui={...options.data(),...options.methods,tradeHeaders:()=>({'X-Trader-Token':'fixture'}),checkWrite403(){},
  $message:{success(){},error(message){throw Error(message)}},$confirm:async()=>true,lots:[{lot_id:'fixture',state:'ACTIVE'}]};
 return{ui,requests};
}
test('cleanup previews separately, requires selection and confirmation, and only repairs local records',async()=>{
 const {ui,requests}=setup();
 await ui.previewRecordCleanup();assert.equal(requests.length,1);assert.equal(ui.lots[0].state,'ACTIVE');
 await ui.applyRecordCleanup();assert.equal(requests.length,1);
 ui.recordCleanup.selected=ui.recordCleanup.candidates;
 ui.$confirm=async()=>{throw Error('cancel')};await ui.applyRecordCleanup();assert.equal(requests.length,1);
 ui.$confirm=async()=>true;await ui.applyRecordCleanup();
 assert.equal(requests[1].url,'/api/lots/cleanup');assert.equal(ui.lots[0].state,'CLOSED');
 assert(requests.every(r=>!/(close|cancel|limit-stop)/.test(r.url)));
 assert.equal(JSON.parse(requests[1].request.body).items[0].lot_id,'fixture');
});
test('demo cleanup never requests broker or ledger actions',async()=>{
 const {ui,requests}=setup();ui.demoMode=true;
 await ui.previewRecordCleanup();await ui.applyRecordCleanup();assert.equal(requests.length,0);
 const html=fs.readFileSync(require.resolve('../console/static/index.html'),'utf8');
 assert.match(html,/清理无仓记录/);assert.match(html,/status\.record_cleanup_version !== 1/);
});
