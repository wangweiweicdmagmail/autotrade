'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {createTickTransport}=require('../service/tick_transport');

test('slow receiver bounds display samples; after ACK the next sample is built from current state',()=>{
  const writes=[],output={writableLength:0,write(line,done){writes.push(JSON.parse(line));done();}};
  const t=createTickTransport({output,acknowledged:true});
  let time=100;
  const sample=()=>{if(t.available())t.publish({type:'tick',ts:time,symbols:{TEST:{bar:{close:time}}}});};
  sample();
  for(time=101;time<=140;time++)sample();
  assert.equal(writes.length,1);
  for(const sequence of [0,2,1.1,'1'])assert.equal(t.acknowledge({type:'tick_ack',sequence}),false);
  assert.equal(t.acknowledge({type:'tick_ack',sequence:1}),true);
  sample();
  assert.equal(writes.length,2);
  assert.equal(writes[1].ts,141);
  assert.equal(writes[1].symbols.TEST.bar.close,141);
  assert.equal(writes[1].transport.blocked_samples,40);
  assert.equal(t.acknowledge({type:'tick_ack',sequence:1}),false);
  assert.equal(t.available(),false);
});

test('Pine execution events remain lossless while a display sample is awaiting acceptance',()=>{
  const writes=[],output={writableLength:0,write(line,done){writes.push(JSON.parse(line));done?.();}};
  const t=createTickTransport({output,acknowledged:true});
  t.publish({type:'tick',ts:100});
  for(let sequence=1;sequence<=100;sequence++){
    output.write(JSON.stringify({type:'pine_price_event',sequence})+'\n');
    assert.equal(t.available(),false);
  }
  assert.deepEqual(writes.slice(1).map(row=>row.sequence),Array.from({length:100},(_,i)=>i+1));
  assert.equal(writes.filter(row=>row.type==='tick').length,1);
});

test('standalone mode waits for completion and never writes through existing stream backpressure',()=>{
  let done;const output={writableLength:10,write(line,callback){done=callback;}};
  const t=createTickTransport({output});
  assert.equal(t.available(),false);output.writableLength=0;
  assert.equal(t.available(),true);t.publish({type:'tick'});
  assert.equal(t.available(),false);done();assert.equal(t.available(),true);
});

test('publication errors are visible and do not silently hold the standalone publisher',()=>{
  const errors=[];const t=createTickTransport({output:{write(line,done){done(Error('closed'));}},onError:e=>errors.push(e.message)});
  t.publish({type:'tick'});assert.deepEqual(errors,['closed']);assert.equal(t.available(),true);
});
