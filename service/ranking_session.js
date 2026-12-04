'use strict';
// Observation calendar only. No broker actions, entry gates or fabricated bars.
const calendar=require('./cash_session_calendar.json');
const {stockSession}=require('./market_session');
const days=new Map(),early=new Set(calendar.early_closes);
function rankingDay(day){
 if(days.has(day))return days.get(day);
 const year=day.slice(0,4),known=Object.hasOwn(calendar.holidays,year);
 const closed=known&&calendar.holidays[year].split(' ').includes(day.slice(5));
 const result={known,closed,closeMinute:early.has(day)?780:960};
 days.set(day,result);if(days.size>1000)days.delete(days.keys().next().value);return result;
}
function regularRankingScope(scope){
 const d=rankingDay(scope.day);
 return scope.regular&&!d.closed&&scope.minute<d.closeMinute;
}
function rankingSession(time){
 const scope=stockSession(time,'regular'),d=rankingDay(scope.day);
 return {...scope,regular:regularRankingScope(scope),close:scope.opening+(d.closeMinute-570)*60,
  calendar_version:calendar.version,schedule_verified:d.known};
}
function rankingInput(rows,now,{publicationSeconds=60,includePremarket=false}={}){
 const closed=rows.filter(b=>Number.isFinite(b.time)&&b.time+60<=now);
 const allowed=b=>{const s=rankingSession(b.time);return s.regular||includePremarket&&!rankingDay(s.day).closed
   &&stockSession(b.time,'extended').active&&s.minute<570;};
 const last=closed.findLast(allowed);
 if(!last)return [];
 const cutoff=Math.floor((last.time+60)/publicationSeconds)*publicationSeconds;
 const selected=closed.filter(b=>b.time+60<=cutoff),tail=selected.findLast(allowed);
 return tail?selected.filter(b=>b.time<=tail.time):[];
}
module.exports={rankingDay,rankingSession,regularRankingScope,rankingInput};
