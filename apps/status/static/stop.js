/*
 * The Stop button. It calls the control page's own API with this tab's Identity sign-in,
 * which API Gateway checks, so a page cannot stop the hosts for someone signed out.
 */
(function () {
  const button = document.getElementById('stop');
  const token = () => { try { return sessionStorage.getItem('id_token'); } catch (_) { return null; } };
  const signIn = () => location.assign('./?signin=1');
  const done = (text) => { button.textContent = text; };

  button.onclick = async () => {
    if (!token()) return signIn();
    if (!confirm('Stop the demo hosts? The live pages go dark until someone starts them again, and broker sign-ins are cleared. Nothing else is lost.')) return;
    button.disabled = true;
    done('Stopping…');
    try {
      const { api } = await (await fetch('/config.json', { cache: 'no-store' })).json();
      const r = await fetch(`${api}/stop`, { method: 'POST', headers: { Authorization: `Bearer ${token()}`, 'Content-Type': 'application/json' }, body: '{}' });
      if (r.status === 401) return signIn();
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      done('Demo stopped');
    } catch (e) {
      done(`Stop failed: ${e.message}`);
      button.disabled = false;
    }
  };
})();
