/** Read only the supported FotMob JSON endpoints in the chosen tab's origin. */
export async function fotmobPageOperation(args) {
  const source_url=location.href;
  if (location.protocol!=='https:' || location.hostname!=='www.fotmob.com') return {ok:false,error:'Open FotMob in the selected tab.'};
  const rules={playerData:{allowed:['id'],required:['id']},leagues:{allowed:['id','ccode3','season'],required:['id']},matchDetails:{allowed:['matchId'],required:['matchId']},matches:{allowed:['date'],required:['date']}};
  const rule=rules[args.endpoint],params=args.params || {};
  if (!rule || Object.keys(params).some(k=>!rule.allowed.includes(k)) || rule.required.some(k=>!(k in params))) return {ok:false,error:'Unsupported FotMob request.'};
  if (('matchId' in params && !/^\d+$/.test(String(params.matchId))) || ('id' in params && !/^\d+$/.test(String(params.id))) || ('date' in params && !/^\d{8}$/.test(params.date))) return {ok:false,error:'Invalid FotMob identifier.'};
  const timer=new AbortController();const timeout=setTimeout(()=>timer.abort(),Math.min(60000,args.timeout_ms || 30000));
  try {
    const headers = {Accept:'*/*', Priority:'u=1, i'};
    if (args.refresh === true) {
      headers['Cache-Control'] = 'no-cache';
      headers.Pragma = 'no-cache';
    }
    const response=await fetch('/api/data/'+args.endpoint+'?'+new URLSearchParams(params),{
      credentials:'same-origin',signal:timer.signal,headers
    });
    const text=await response.text();
    let payload;try {payload=JSON.parse(text);} catch (_) {return {ok:true,status:response.status===200?403:response.status,verification:true,source_url};}
    return {ok:true,status:response.status,payload,source_url,retryAfter:response.headers.get('Retry-After')};
  } catch (error) {return {ok:false,error:error.message,source_url};}
  finally {clearTimeout(timeout);}
}

// Self-contained for chrome.scripting. Each invocation acts on the rendered page only.
export function fotmobVisiblePage(action, selection) {
  const origin = 'https://www.fotmob.com';
  if (location.origin !== origin) return {error:'Open www.fotmob.com first.'};
  if (/access denied|verify you are human|just a moment|too many requests|forbidden|checking your browser/i
      .test(document.title + '\n' + document.body.innerText.slice(0, 1500))) {
    return {error:'FotMob access check. Navigation stopped.'};
  }
  const clean = value => (value || '').replace(/\s+/g,' ').trim().slice(0,150);
  const visible = el => el.getClientRects().length && getComputedStyle(el).visibility === 'visible'
    && !el.closest('[hidden],[inert],[aria-hidden="true"],[aria-disabled="true"],[disabled]');
  const find = selector => [...document.querySelectorAll(selector)].filter(visible);
  const path = url => url.pathname.replace(/^\/[a-z]{2}(-[a-z]{2})?(?=\/)/i,'').replace(/\/$/,'');
  const id = url => {
    const hash = url.hash.match(/^#(\d+)(?:$|[:/?&])/i)?.[1];
    const query = new URL(url.href).searchParams.get('matchId');
    if (hash && query && hash !== query) return 'conflict';
    return hash || (/^\d+$/.test(query) ? query : null);
  };
  if (id(location) === 'conflict') return {error:'Conflicting match IDs. Stopped.'};
  const current = path(location);
  const league = current.match(/^\/leagues\/(\d+)\/([^/]+)/);
  const match = current.startsWith('/matches/');
  const fixtures = league?.[2] === 'fixtures';
  const season = find('select[id^="seasons-dropdown"]')[0]?.selectedOptions[0]?.textContent?.trim();
  const seasonLabel = /^\d{4}(\/\d{4})?$/.test(season) ? season : null;
  const page = [current,id(location),seasonLabel].join('|');
  const choices = new Map(), games = new Map(), entities = new Map();
  function add(key,label,element) {
    if (label && !choices.has(key)) choices.set(key,{label,element});
  }
  for (const el of find('a[href],button,[role="tab"]')) {
    const label = clean(el.getAttribute('aria-label') || el.innerText);
    let url;
    if (el.href) {
      try { url = new URL(el.href); } catch { continue; }
      if (id(url) === 'conflict' || url.origin !== origin || url.username || url.password) continue;
    }
    const route = url && path(url);
    if (match) {
      const entity = route?.match(/^\/(players|teams)\/(\d+)(?:\/|$)/);
      if (entity && label) entities.set(entity[0],{type:entity[1],id:entity[2],label});
      if ((!route || (route === current && (!id(url) || !id(location) || id(url) === id(location)))) &&
          /^(match facts|stats|lineups?|shot ?map|player stats)$/i.test(label)) {
        add('tab:'+label,label,el);
      }
    } else if (fixtures) {
      if (route?.startsWith('/matches/') && label) {
        const matchId = id(url);
        const key = 'game:' + route + '#' + (matchId || '') + ':' + label;
        add(key,label,el);
        const time = el.querySelector('time[datetime]')?.dateTime;
        games.set(key,{matchId,label,time:time && /T.*(Z|[+-]\d\d:\d\d)$/i.test(time) && Number.isFinite(Date.parse(time)) ? new Date(time).toISOString() : null});
      } else if (/^by (date|round|team)$/i.test(label) && (!route || route === current)) {
        add('group:'+label,label,el);
      }
    } else if (league) {
      if (route?.startsWith('/leagues/'+league[1]+'/fixtures/') || (!url && /^fixtures$/i.test(label))) {
        add('fixtures','Fixtures',el);
      }
    } else if (route === '/all-leagues' || (!url && /^all leagues$/i.test(label))) {
      add('all','All leagues',el);
    } else if (/^\/leagues\/\d+\/overview\//.test(route)) {
      add(route,label,el);
    }
  }
  if (action === 'list') {
    return {page,route:current,matchId:match ? id(location) : null,leagueId:league?.[1] || null,season:seasonLabel,choices:Array.from(choices,([key,{label}])=>({key,label})),
      kind:fixtures ? 'fixtures' : match ? 'match' : null};
  }
  if (selection?.page !== page) return {error:'Page changed. Scan again.'};
  if (action === 'click' || action === 'auto') {
    const target = choices.get(selection.key);
    if (!target) return {error:'Selection changed. Scan again.'};
    const game = games.get(selection.key);
    if (game) {
      const route = path(new URL(target.element.href));
      if (action === 'auto' && !game.matchId) return {error:'No numeric ID on this fixture link.'};
      target.element.click();
      return {clicked:true,fixture:{...game,route,leagueId:league[1],season:seasonLabel}};
    }
    target.element.click();
    return {clicked:true};
  }
  if (action !== 'export') return {error:'Unknown action.'};
  const base = {schema:'fotmob-visible-v1',partial:true,capturedAt:new Date().toISOString()};
  if (fixtures && games.size) {
    return {data:{...base,kind:'fixtures',leagueId:league[1],season:seasonLabel,fixtures:[...games.values()]}};
  }
  if (match) {
    const stats = new Map();
    for (const row of find('li,tr,[role="row"],[class*="StatRow"],[class*="StatItem"]')) {
      const parts = row.innerText.split(/[\n\t]+/).map(clean).filter(Boolean);
      const numeric = v => /^[\d.,% +/()-]+$/.test(v);
      if (parts.length === 3 && numeric(parts[0]) && numeric(parts[2]) &&
          /^[a-z][a-z ()\-0-9.]{1,60}$/i.test(parts[1])) {
        stats.set(parts.join('|'),{label:parts[1],left:parts[0],right:parts[2]});
      }
    }
    if (entities.size || stats.size) return {data:{...base,kind:'match',matchId:id(location),
      links:[...entities.values()],stats:[...stats.values()]}};
  }
  return {empty:true,error:'No supported data visible. Wait for the view to load and scan again.'};
}

// Popup orchestration. Poll the rendered DOM only. Never retry a denied request.
export async function collectFotmobSelection(run, start, key, wait = ms => new Promise(r=>setTimeout(r,ms))) {
  async function call(action,view,choice) {
    const result = await run(action,{page:view?.page ?? null,key:choice ?? null});
    if (!result || (result.error && !result.empty)) throw Error(result?.error || 'Navigation interrupted.');
    return result;
  }
  const overview = key.match(/^\/leagues\/(\d+)\/overview\//);
  const leagueId = overview?.[1] || start.leagueId;
  let view = start;
  async function settle(ready) {
    for (let attempt=0;attempt<24;attempt++) {
      await wait(500);
      view = await call('list');
      if (ready(view)) return;
    }
    throw Error('Timed out waiting for FotMob. No export saved.');
  }
  if (overview || key === 'fixtures' || key.startsWith('group:')) {
    await call('auto',view,key);
    if (overview) {
      await settle(v=>v.leagueId === leagueId && v.choices.some(c=>c.key === 'fixtures'));
      await wait(3000);
      await call('auto',view,'fixtures');
    }
    await wait(3000);
    await settle(v=>v.leagueId === leagueId && v.kind === 'fixtures' &&
      v.choices.some(c=>c.key.startsWith('game:')));
    const {data} = await call('export',view);
    if (!data?.fixtures?.length) throw Error('No fixture rows loaded.');
    return {view,data};
  }

  let fixture;
  if (key.startsWith('game:')) {
    ({fixture} = await call('auto',view,key));
    if (!fixture?.matchId) throw Error('Select a fixture with a numeric ID.');
  } else if (start.kind === 'match' && start.matchId) {
    fixture = {route:start.route,matchId:start.matchId};
  } else {
    throw Error('Select a league or a match from Fixtures.');
  }
  const links = new Map(), stats = new Map(), views = [];
  let observedId = false;
  function sameMatch(v) {
    if (v.kind !== 'match') return false;
    if (v.route !== fixture.route || (v.matchId && v.matchId !== fixture.matchId)) {
      throw Error('Different match opened. Nothing saved.');
    }
    if (v.matchId) observedId = true;
    return true;
  }
  async function capture(name) {
    await wait(3000);
    await settle(sameMatch);
    const {data} = await call('export',view);
    if (!data) return;
    if (data.matchId && data.matchId !== fixture.matchId) throw Error('Match ID changed.');
    for (const item of data.links) {
      const k = item.type + '/' + item.id;
      if (!links.has(k)) links.set(k,item);
    }
    for (const row of data.stats) stats.set(JSON.stringify(row),row);
    views.push({name,links:data.links.length,stats:data.stats.length});
  }
  await capture('initial');
  for (const label of [/^stats$/i,/^lineups?$/i,/^player stats$/i]) {
    const tab = view.choices.find(c=>c.key.startsWith('tab:') && label.test(c.label));
    if (!tab) continue;
    await call('click',view,tab.key);
    await capture(tab.label);
  }
  if (!links.size && !stats.size) throw Error('No match data loaded.');
  return {view,data:{schema:'fotmob-visible-v1',kind:'match',partial:true,
    capturedAt:new Date().toISOString(),matchId:fixture.matchId,
    idSource:observedId ? 'match-page' : 'fixture-link',fixture,views,
    links:[...links.values()],stats:[...stats.values()]}};
}
