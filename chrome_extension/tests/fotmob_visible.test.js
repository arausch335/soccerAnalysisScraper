import test from 'node:test';
import assert from 'node:assert/strict';
import {fotmobVisiblePage as run} from '../fotmob_page.js';

const host = 'https://www.fotmob.com';
const league = '/leagues/47/overview/premier-league';
const fixtures = league.replace('overview','fixtures');
const game = '/matches/leeds-united-vs-everton/2fdf72#5795600';
function node(innerText,route) {
  return {innerText,href:route && new URL(route,host).href,
    getClientRects:()=>[1],closest:()=>null,querySelector:()=>null,
    getAttribute:()=>null,click(){this.clicked=true;}};
}
function setup(route,links,stats=[]) {
  globalThis.location = new URL(route,host);
  globalThis.getComputedStyle = ()=>({visibility:'visible'});
  globalThis.document = {title:'FotMob',body:{innerText:''},querySelectorAll:selector=>
    selector.startsWith('select') ? [{...node('season'),selectedOptions:[{textContent:'2026/2027'}]}] :
    selector.startsWith('li,') ? stats : links};
}

test('clicks visible league then same league fixtures only',()=>{
  const target=node('Premier League',league);
  setup('/',[node('external','https://example.org'+league),target]);
  const first=run('list');
  assert.equal(first.choices.length,1);
  run('click',{page:first.page,key:first.choices[0].key});
  assert.ok(target.clicked);
  const next=node('Fixtures',fixtures);
  setup(league,[node('Fixtures',fixtures.replace('47','42')),next]);
  run('click',{page:run('list').page,key:'fixtures'});
  assert.ok(next.clicked);
});

test('keeps public match IDs and season, excludes queries and unverified IDs',()=>{
  const target=node('Leeds 3:00 PM Everton',game.replace('#','?private=value#'));
  setup(fixtures,[target,target,node('Other','/matches/a/b#unknown')]);
  const {page,choices}=run('list');
  const {data}=run('export',{page});
  assert.equal(data.partial,true);
  assert.equal(data.season,'2026/2027');
  assert.deepEqual(data.fixtures.map(m=>m.matchId),['5795600',null]);
  assert.ok(!JSON.stringify(data).includes('private'));
  run('click',{page,key:choices[0].key});
  assert.ok(target.clicked);
});

test('stale choices, hidden links and verification stop navigation',()=>{
  const target=node('Fixtures',fixtures);
  setup(league,[target]);
  const {page}=run('list');
  target.getClientRects=()=>[];
  assert.ok(run('click',{page,key:'fixtures'}).error);
  setup('/',[target]);
  assert.ok(run('click',{page,key:'fixtures'}).error);
  document.title='Access Denied';
  assert.ok(run('list').error);
  assert.ok(!target.clicked);
});

test('clicks a match tab and returns scoped IDs and stat rows',()=>{
  const tab=node('Lineup');
  setup(game,[tab,node('Leeds','/teams/8463/overview/leeds'),node('Player','/players/123/test')],
    [node('1.2\nExpected goals (xG)\n0.8'),node('irrelevant')]);
  const {page}=run('list');
  run('click',{page,key:'tab:Lineup'});
  assert.ok(tab.clicked);
  const {data}=run('export',{page});
  assert.equal(data.matchId,'5795600');
  assert.deepEqual(data.links.map(l=>l.id),['8463','123']);
  assert.deepEqual(data.stats,[{label:'Expected goals (xG)',left:'1.2',right:'0.8'}]);
});
