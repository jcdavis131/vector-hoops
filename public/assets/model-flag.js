/* VHModel: single resolver for champion vs BO challenger shadow.
   Opt-in only (?model=v7shadow), lazy manifest fetch, fail-closed to
   champion. Shadow never changes a grade, answer, streak, or share. */
(function () {
  'use strict';
  var KEY = 'vh.model';
  function mode() {
    try {
      var q = new URLSearchParams(location.search).get('model');
      if (q === 'v7shadow') { localStorage.setItem(KEY, 'v7shadow'); return 'v7shadow'; }
      if (q === 'champion') { localStorage.removeItem(KEY); return 'champion'; }
      return localStorage.getItem(KEY) === 'v7shadow' ? 'v7shadow' : 'champion';
    } catch (e) { return 'champion'; }
  }
  function manifest() {
    if (mode() !== 'v7shadow') return Promise.resolve(null);
    return fetch('/assets/emb_v7_manifest.json?v=2fa954af')
      .then(function (r) { if (!r.ok) throw new Error('manifest http'); return r.json(); })
      .then(function (m) {
        if (!m || m.rows !== 12966 || m.dim !== 64 || m.status !== 'shadow') {
          throw new Error('manifest mismatch');
        }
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
      var avail = !!(m && m.artifact && m.artifact.retrieved);
      var body;
      if (!m) {
        body = 'Shadow unavailable; champion serving.';
      } else {
        body = 'BO challenger (shadow, not scoring) · val top1 ' + m.eval.val.top1 +
          ' · test top1 ' + m.eval.test.top1 +
          ' · promotion not proven — honest v5 bar pending. ' +
          (avail
            ? 'Compare panels active.'
            : 'Bundle artifact pending retrieval from nugatron (sha 6e2ce915…); ' +
              'champion serving, compare panels fail closed.');
      }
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
