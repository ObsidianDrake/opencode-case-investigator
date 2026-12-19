import test from 'node:test';
import assert from 'node:assert/strict';
import { calendarDays, flowGroups, historyScope, caseUrl } from '../src/admin/monitorFlow.js';

const model='provider/vendor/shared';
const sites=[{name:'Local',model},{name:'Remote',model}];
const active=sites.map(({name},i)=>({cid:i+1,site:name,model,rate:i+2}));

test('two hosts with a common model share one destination without a model selector',()=>{
  const flow=flowGroups({sites,active},'');
  assert.deepEqual(flow.hosts.map(h=>h.cases.length),[1,1]);
  assert.deepEqual(flow.models,[{name:model, cases:active, rate:5}]);
  assert.equal(caseUrl({sid:'ses_abc'}),'./?case=ses_abc');
});

test('idle, filtered absence and missing output are distinct',()=>{
  const idle=flowGroups({sites,active:[]},'');
  assert.equal(idle.filtered,false);
  assert.equal(idle.models.length,1);
  assert.equal(idle.models[0].rate,0);
  const busy={sites,active:[{...active[0],rate:null}]};
  assert.equal(flowGroups(busy,'Remote').filtered,true);
  assert.equal(flowGroups(busy,'Local').models[0].rate,null);
  assert.equal(flowGroups(busy,'').models.length,1);
});

test('a second provider with the same display name appears only while in use',()=>{
  const other='another/vendor/shared';
  const live={sites,active:[active[0],{...active[1],model:other}]};
  assert.deepEqual(flowGroups(live,'').models.map(m=>m.name),[model,other]);
  const rows=[{site:'Local',model:''},{site:'Remote',model:other},{site:'Local',model}];
  assert.deepEqual(historyScope(rows,'',null,live).rows,[rows[2]]);
  assert.deepEqual(historyScope(rows,'','',live).rows,[rows[0]]);
  assert.deepEqual(historyScope(rows,'Remote',model,live).rows,[rows[1]]);
  assert.deepEqual(flowGroups(live,'Local').models.map(m=>m.name),[model]);
});

test('annual series spans leap day and retains unknown counts without inventing usage',()=>{
  const days=calendarDays('2024-02-29',[
    {day:'2024-02-29',cases:1,tokens:null},
    {day:'2024-03-01',cases:3,tokens:125},{day:'2024-03-01',cases:2,tokens:100},
    {day:'2025-02-28',cases:1,tokens:200}
  ]);
  assert.equal(days.length,365);
  assert.deepEqual(days[0],{day:'2024-02-29',cases:1,known:false,tokens:0});
  assert.deepEqual(days[1],{day:'2024-03-01',cases:5,known:true,tokens:225});
  assert.equal(days.at(-1).day,'2025-02-27');
});
