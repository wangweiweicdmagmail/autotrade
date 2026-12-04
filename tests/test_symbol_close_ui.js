'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');

function setup(){
 let options;const requests=[],messages=[],confirmations=[];
 const response={ok:true,completed:false,results:[]};
 vm.runInNewContext(fs.readFileSync(require.resolve('../console/static/app'),'utf8'),{
  Vue:{createApp(o){options=o;return{use(){return this;},mount(){}};}},ElementPlus:{},
  localStorage:{getItem(){return null;},setItem(){}},
  fetch:async(url,request)=>{requests.push({url,request});return {ok:true,json:async()=>response};}
 });
 const ui={...options.data(),...options.methods,demoMode:false,status:{symbol_close_version:1},
  lots:[{symbol:'NASDAQ:AMD',lot_id:'a',state:'ACTIVE',filled_qty:60},
        {symbol:'BATS:AMD',lot_id:'b',state:'ACTIVE',filled_qty:40},
        {symbol:'NASDAQ:AMD',lot_id:'old',state:'CLOSED',filled_qty:100},
        {symbol:'NASDAQ:NVDA',lot_id:'other',state:'ACTIVE',filled_qty:20},
        {symbol:'NASDAQ:AMD',lot_id:'external',state:'ACTIVE',external_managed:true}],
  tradeHeaders:()=>({'X-Trade':'isolated'}),checkWrite403(){},
  $confirm:async text=>confirmations.push(text),
  $message:{success:m=>messages.push(['success',m]),warning:m=>messages.push(['warning',m]),
    error:m=>messages.push(['error',m]),info:m=>messages.push(['info',m])}};
 return {ui,requests,messages,confirmations,response};
}

test('one visible stock action confirms all current sibling lots and sends one authenticated stock request',async()=>{
 const {ui,requests,confirmations,messages}=setup();
 assert.deepEqual(Array.from(ui.symbolCloseLots('amd'),r=>r.lot_id),['a','b']);
 await ui.closePosition('NASDAQ:AMD');
 assert.equal(confirmations.length,1);assert.match(confirmations[0],/AMD.*全部 2 笔/);
 assert.equal(requests.length,1);assert.equal(requests[0].url,'/api/positions/NASDAQ%3AAMD/close');
 assert.equal(requests[0].request.headers['X-Trade'],'isolated');
 assert.match(messages[0][1],/已提交.*等待券商成交确认/);assert(!ui.symbolClosing('BATS:AMD'));
 const html=fs.readFileSync(require.resolve('../console/static/index.html'),'utf8');
 assert.match(html,/class="order-symbol-close-action"[\s\S]*?@click="closePosition\(row.symbol\)"/);
 assert.match(html,/symbolCloseLots\(row.symbol\).length > 1/);
});

test('double click and alias click while confirmation is open cannot send duplicate batch requests',async()=>{
 const {ui,requests}=setup();let finish;
 ui.$confirm=()=>new Promise(resolve=>{finish=resolve;});
 const first=ui.closePosition('NASDAQ:AMD');
 assert(ui.symbolClosing('BATS:AMD'));
 await ui.closePosition('BATS:AMD');assert.equal(requests.length,0);
 finish();await first;assert.equal(requests.length,1);assert(!ui.symbolClosing('AMD'));
});

test('cancel, demo, unsupported backend and no live lots never submit',async()=>{
 for(const fault of ['cancel','demo','version','empty']){
  const {ui,requests}=setup();
  if(fault==='cancel')ui.$confirm=async()=>{throw 'cancel';};
  if(fault==='demo')ui.demoMode=true;
  if(fault==='version')delete ui.status.symbol_close_version;
  if(fault==='empty')ui.lots=ui.lots.filter(r=>r.state==='CLOSED');
  await ui.closePosition('AMD');assert.equal(requests.length,0,fault);assert(!ui.symbolClosing('AMD'));
 }
});

test('partial failure is shown as not fully submitted and never as a completed exit',async()=>{
 const {ui,response,messages}=setup();response.ok=false;response.errors=['a: 保护撤单未确认'];
 await ui.closePosition('AMD');
 assert.equal(messages[0][0],'warning');assert.match(messages[0][1],/未全部提交.*保护撤单未确认/);
 response.ok=true;response.completed=true;await ui.closePosition('AMD');
 assert.match(messages.at(-1)[1],/当前批次已全部结束/);
});
