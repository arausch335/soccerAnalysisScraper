import {fotmobVisiblePage} from './fotmob_page.js';
const $ = id => document.getElementById(id);
$('version').textContent = 'Version ' + chrome.runtime.getManifest().version;
async function refresh() {
  const s = await chrome.runtime.sendMessage({action: 'status'});
  if (s.error) throw new Error(s.error);
  const countdown = s.verificationNextReloadAt && s.verification && !s.verificationNeedsApproval ?
    ` Next reload in ${Math.max(0, Math.ceil((s.verificationNextReloadAt - Date.now())/1000))} seconds.` : '';
  $('status').textContent = (s.message || 'Not connected.') + countdown;
  $('connect').disabled = !!s.connected;
  $('pause').disabled = !s.connected || s.paused;
  $('resume').disabled = !s.connected || !s.paused;
  // Clearing local state must also work with an incomplete/stale connection.
  $('disconnect').disabled = false;
}
for (const action of ['connect', 'pause', 'resume', 'disconnect']) {
  $(action).addEventListener('click', async () => {
    try {
      const result = await chrome.runtime.sendMessage({action, code: $('code').value});
      if (!result.ok) throw new Error(result.error);
      if (action === 'connect' || action === 'disconnect') $('code').value = '';
      await refresh();
    } catch (error) { $('status').textContent = error.message; }
  });
}
await refresh();
setInterval(() => refresh().catch(error => { $('status').textContent = error.message; }), 1000);

let scan;
async function review(action) {
  const message = $('reviewStatus');
  $('scan').disabled = $('openLink').disabled = $('exportView').disabled = true;
  try {
    const [tab] = await chrome.tabs.query({active:true,currentWindow:true});
    if (!tab?.url?.startsWith('https://www.fotmob.com/')) throw Error('Open www.fotmob.com first.');
    const state = await chrome.runtime.sendMessage({action:'status'});
    if (state.error || (state.connected && state.tabId === tab.id)) throw Error('Use a tab outside the running collector.');
    if (action !== 'list' && scan?.tabId !== tab.id) throw Error('Tab changed. Scan again.');
    const [frame] = await chrome.scripting.executeScript({
      target:{tabId:tab.id},world:'ISOLATED',func:fotmobVisiblePage,
      args:[action,{page:scan?.page ?? null,key:$('links').value}]
    });
    const result = frame?.result;
    if (!result || result.error) throw Error(result?.error || 'Page changed. Scan again.');
    if (result.clicked) {
      message.textContent = 'After the page loads, click Scan page.';
      $('links').replaceChildren();
      scan = null;
      return;
    }
    if (result.data) {
      const data = result.data;
      const link = document.createElement('a');
      link.download = 'fotmob-review-' + data.kind + '-' + (data.matchId || data.leagueId || 'unknown') + '.json';
      link.href = URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
      link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),1000);
      message.textContent = data.fixtures ? data.fixtures.length + ' visible fixtures exported.' :
        data.links.length + ' linked names and ' + data.stats.length + ' stat rows exported.';
    } else {
      scan = {...result,tabId:tab.id};
      $('links').replaceChildren(...scan.choices.map(item=>new Option(item.label,item.key)));
      message.textContent = (scan.season ? scan.season + ' · ' : '') + scan.choices.length +
        ' choices. Expand a country or change the season on FotMob if needed.';
    }
    $('openLink').disabled = !scan.choices.length;
    $('exportView').disabled = !scan.kind;
  } catch (error) {
    message.textContent = error.message;
    scan = null;
    $('links').replaceChildren();
  } finally {
    $('scan').disabled = false;
  }
}
$('scan').onclick = () => review('list');
$('openLink').onclick = () => review('click');
$('exportView').onclick = () => review('export');
$('review').ontoggle = () => { if ($('review').open) review('list'); };
