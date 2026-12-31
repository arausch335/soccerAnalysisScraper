'use strict';
(() => {
  const get = id => document.getElementById('update-' + id);
  const tabButton = document.querySelector('[data-tab="updates"]');
  let token = '', busy = false, pending = false;
  function enable() {
    for (const key of ['run', 'maps', 'preview']) {
      get(key).disabled = !token || busy || pending || (key === 'maps' && get('mode').value === 'fast');
    }
  }
  async function poll() {
    if (document.getElementById('updates').hidden) return;
    try {
      const resp = await fetch('/api/updates');
      if (!resp.ok) throw Error('Unable to load local update status.');
      const data = await resp.json();
      if (!token) {
        data.competitions.forEach(name => get('competition').add(new Option(name, name)));
        get('mode').value = data.default;
      }
      token = data.review_token;
      busy = data.running;
      const run = data.latest;
      get('host').textContent = 'Runs locally on ' + data.machine + '. Use the MSI dashboard to update the main raw archive.';
      get('stage').textContent = [run.season, run.spatial, run.stage || 'No runs yet', run.current, run.provider].filter(Boolean).join(' · ');
      get('last').textContent = data.last_success ? 'Last successful run · ' + new Date(data.last_success).toLocaleString() : 'No completed update recorded';
      get('counts').replaceChildren(...(run.competitions || []).map(row => {
        const tr = document.createElement('tr');
        for (const value of [row.competition,row.scheduled,row.finished,Object.keys(row.pending).length,row.saved.length,row.unresolved || run.finished_at ? row.remaining : 'Checking',row.fotmob_pending ?? '—']) {
          const cell = document.createElement('td');
          cell.textContent = value;
          tr.appendChild(cell);
        }
        return tr;
      }));
      get('gaps').textContent = [run.error, run.fotmob_pause, ...(run.schedule_gaps || []), data.exit_code ? 'Review the update log in data/_system/updates.' : ''].filter(Boolean).join(' · ');
      enable();
    } catch (err) { get('feedback').textContent = err.message; }
  }
  async function launch(action) {
    pending = true;
    enable();
    get('feedback').textContent = '';
    try {
      const resp = await fetch('/api/updates', {method:'POST',headers:{'Content-Type':'application/json','X-Review-Token':token},
        body:JSON.stringify({action,fotmob:get('fotmob').value,competition:get('competition').value,spatial:get('mode').value})});
      if (!resp.ok) throw Error(resp.status === 409 ? (await resp.json()).error : 'Update could not start. Refresh the dashboard.');
      await poll();
    } catch (err) { get('feedback').textContent = err.message; }
    finally { pending = false; enable(); }
  }
  get('mode').onchange = enable;
  get('preview').onclick = () => launch('preview');
  get('run').onclick = () => launch('collect');
  get('maps').onclick = () => launch('maps');
  tabButton.addEventListener('click',poll);
  document.getElementById('refresh').addEventListener('click',poll);
  enable();
  if (location.hash === '#updates') tabButton.click();
  setInterval(poll,4000);
})();
