'use strict';
const {randomUUID}=require('node:crypto');
// The SDK merges field patches; a bid-only update cannot renew last trade.
function createDemandQuotes(client,{symbols,sessionFor,emit,clock=()=>Date.now()/1000,
  onError=()=>{},onState=()=>{},maxAge=15}={}){
  const allowed=new Set(symbols),slots=new Map(),lastTrades=new Map(),groups=new Set(),source=randomUUID();
  let nextGroup=0;
  function groupFor(symbol){
    // Upstream Market.close() leaves its symbol-listener array behind. Reusing
    // that symbol in the same Quote session skips quote_add_symbols forever.
    // Reuse a session only for symbols it has never served; leave other active
    // symbols and their sessions untouched when a retired symbol returns.
    let group=[...groups].find(g=>!g.used.has(symbol));
    if(!group){group={id:++nextGroup,session:new client.Session.Quote({customFields:['lp','lp_time','rtc','rtc_time','bid','ask','update_mode','current_session','pro_name']}),used:new Set(),active:new Set()};groups.add(group);}
    group.used.add(symbol);group.active.add(symbol);return group;
  }
  function remove(symbol){const slot=slots.get(symbol);if(!slot)return;
    slot.market.close();slots.delete(symbol);emit({type:'quote_reset',contract:1,symbol,source});
    slot.group.active.delete(symbol);
    if(!slot.group.active.size){slot.group.session.delete();groups.delete(slot.group);}
    onState(symbol,'unsubscribed',{session:slot.group.id});}
  function accept(symbol,slot,row){
    if(slots.get(symbol)!==slot)return;
    const now=clock(),extended=sessionFor(symbol)==='extended';
    const candidates=[...(extended?[['rtc','rtc_time']]:[]),['lp','lp_time']];
    const candidate=candidates.map(([p,t])=>({price:row[p],time:row[t],field:p,
        changed:row[p]!==slot.fields?.[p]||row[t]!==slot.fields?.[t]}))
      .filter(x=>Number.isFinite(x.price)&&x.price>0&&Number.isFinite(x.time)&&x.time>0&&x.time<=now)
      .sort((a,b)=>b.time-a.time||Number(b.changed)-Number(a.changed))[0];
    slot.fields={...row};
    const previous=lastTrades.get(symbol);
    // A regular-session last price may still be yesterday's close while RTC
    // temporarily disappears. Preserve the newest source trade, never receipt time.
    if(candidate&&(!previous||candidate.time>previous.time||candidate.time===previous.time&&candidate.changed))
      lastTrades.set(symbol,candidate);
    const last=lastTrades.get(symbol);
    const trade=!String(row.update_mode||'').startsWith('delayed')&&last&&now-last.time<=maxAge?last:null;
    const bid=Number.isFinite(row.bid)&&row.bid>0?row.bid:null;
    const ask=Number.isFinite(row.ask)&&row.ask>0?row.ask:null;
    if(slot.receivedAt==null){slot.receivedAt=now;onState(symbol,'first_data',{
      session:slot.group.id,elapsed_ms:Math.round((now-slot.createdAt)*1000),
      price_field:last?.field??null,has_bid:bid!==null,has_ask:ask!==null});}
    const signature=JSON.stringify([trade?.price,trade?.time,last?.price,last?.time,last?.field,bid,ask,row.update_mode]);
    if(signature===slot.signature)return;slot.signature=signature;
    if(slot.bid!==bid){slot.bid=bid;slot.bidAt=now;}
    if(slot.ask!==ask){slot.ask=ask;slot.askAt=now;}
    // Keep source trade time; receipt time is evidence, never a replacement.
    emit({type:'quote',contract:1,symbol,source,sequence:++slot.sequence,observed_at:now,
      price:trade?.price??null,price_time:trade?.time??null,price_field:trade?.field??null,
      last_price:last?.price??null,last_price_time:last?.time??null,last_price_field:last?.field??null,
      bid,ask,bid_observed_at:slot.bidAt??null,ask_observed_at:slot.askAt??null,
      update_mode:row.update_mode??null,resolved_symbol:row.pro_name??symbol,session:sessionFor(symbol)});
  }
  function request({symbol,owner,ttl=30}){
    if(!allowed.has(symbol)||typeof owner!=='string'||!owner||owner.length>160)return false;
    if(ttl<=0){const slot=slots.get(symbol);slot?.owners.delete(owner);
      if(slot&&!slot.owners.size)remove(symbol);return true;}
    let slot=slots.get(symbol),created=false;
    if(!slot){
      const group=groupFor(symbol);
      slot={owners:new Map(),sequence:0,group,createdAt:clock(),market:new group.session.Market(symbol,sessionFor(symbol)),signature:null};
      slots.set(symbol,slot);
      created=true;
      slot.market.onData(row=>accept(symbol,slot,row));
      slot.market.onError(error=>{if(slots.get(symbol)!==slot)return;onError(symbol,error);remove(symbol);});
    }
    slot.owners.set(owner,clock()+Math.min(120,Math.max(1,ttl)));
    if(created)onState(symbol,'subscribed',{session:slot.group.id,owners:slot.owners.size});return true;
  }
  function sweep(){const now=clock();for(const [symbol,slot]of slots){
    for(const [owner,until]of slot.owners)if(until<=now)slot.owners.delete(owner);
    if(!slot.owners.size)remove(symbol);}}
  return {request,sweep,status:()=>({symbols:[...slots.keys()],count:slots.size,session_count:groups.size}),
    close(){for(const symbol of [...slots.keys()])remove(symbol);lastTrades.clear();}};
}
module.exports={createDemandQuotes};
