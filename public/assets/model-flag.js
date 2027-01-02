/* VHModel: single resolver, champion vs BO challenger shadow.
   Opt-in only (?model=v7shadow), lazy manifest, fail-closed. */
(function () {
  'use strict';
  var KEY = 'vh.model';
  function mode() {
    try {
      var q = new URLSearchParams(location.search).get('model');
      if (q === 'v7shadow') { localStorage.setItem(KEY, q); return q; }
      if (q === 'champion') { localStorage.removeItem(KEY); return q; }
      return localStorage.getItem(KEY) === 'v7shadow' ? 'v7shadow' : 'champion';
    } catch (e) { return 'champion'; }
  }
  function manifest() {
    if (mode() !== 'v7shadow') return Promise.resolve(null);
    return fetch('/assets/emb_v7_manifest.json?v=2fa954af')
      .then(function (r) { if (!r.ok) throw 0; return r.json(); })
      .then(function (m) {
        if (!m || m.rows !== 12966 || m.dim !== 64 || m.status !== 'shadow') throw 0;
        return m;
      })
      .catch(function () {
        console.warn('[vh] shadow unavailable, champion serving');
        return null;
      });
  }
  function panel() {
    if (mode() !== 'v7shadow') return;
    manifest().then(function (m) {
      var d = document.createElement('section');
      d.setAttribute('aria-label', 'Shadow model preview');
      d.className = 'vh-shadow-panel';
      d.style.cssText = 'margin:16px auto;max-width:960px;padding:16px;' +
        'border:1px dashed currentColor;border-radius:12px;min-height:44px';
      var body = !m ? 'Shadow unavailable; champion serving.'
        : 'BO challenger (shadow, not scoring) · val top1 ' + m.eval.val.top1 +
          ' · test top1 ' + m.eval.test.top1 +
          ' · promotion not proven — honest v5 bar pending. ' +
          (m.artifact.retrieved ? 'Compare panels active.'
            : 'Bundle pending retrieval from nugatron (sha 6e2ce915…); ' +
              'champion serving, panels fail closed.');
      d.innerHTML = '<strong>New model preview (shadow — doesn’t change your score)</strong><p>' +
        body + ' <a href="/models/emb-bo">Model card</a>' +
        ' · <a href="?model=champion">Exit preview</a></p>';
      document.body.appendChild(d);
    });
  }
  window.VHModel = { mode: mode, manifest: manifest };
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', panel);
  } else { panel(); }
})();
