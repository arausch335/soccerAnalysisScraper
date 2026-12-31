import test from 'node:test';
import assert from 'node:assert/strict';
import {fotmobRoundStep} from '../fotmob_page.js';

test('round menu starts at 1 and the next button changes the rendered fixtures',async t=>{
  t.mock.method(globalThis,'setTimeout',fn=>fn());
  globalThis.location=new URL('https://www.fotmob.com/leagues/47/fixtures/premier-league?group=by-round');
  globalThis.getComputedStyle=()=>({visibility:'visible'});
  globalThis.MouseEvent=class {};
  const node=props=>({getClientRects:()=>[1],...props});
  let round=2, open=false;
  const container={querySelectorAll:()=>[node({innerText:'Round '+round,dispatchEvent:()=>{open=true;}})]};
  const next=node({parentElement:container,click:()=>round++,get disabled(){return round===2;}});
  Object.defineProperty(next,'disabled',{get:()=>round===2});
  const filter=node({innerText:'By round',getAttribute:()=> 'true'});
  globalThis.document={title:'Fixtures',body:{innerText:''},querySelectorAll:selector=>{
    if(selector.includes('PrevNextButton'))return [node({parentElement:container}),next];
    if(selector.includes('option'))return open ? [1,2].map(n=>node({innerText:'Round '+n,click:()=>{round=n;open=false;}})) : [];
    if(selector.startsWith('select'))return [node({value:'2026/2027'})];
    if(selector.startsWith('button'))return [filter];
    if(selector.includes('/matches/'))return [node({href:'https://www.fotmob.com/matches/a/b#579560'+round,
      getAttribute:()=>'Home v Away',querySelector:()=>null})];
    return [];
  }};
  const run=(step,n)=>fotmobRoundStep({step,round:n,total:2,id:'47',season:'2026/2027'});
  assert.equal((await run('prepare')).payload.total,2);
  assert.equal((await run('read',1)).payload.fixtures[0].matchId,'5795601');
  assert.equal((await run('next',2)).payload.fixtures[0].matchId,'5795602');
  assert.equal((await run('next',3)).ok,false);
  document.title='Access denied';
  assert.equal((await run('prepare')).ok,false);
});
