/* VHModel: single resolver for champion vs v7 shadow. Fail-closed. */
(function(){'use strict';
var KEY='vh.model';
function mode(){try{var q=new URLSearchParams(location.search).get('model');
 if(q==='v7shadow'){localStorage.setItem(KEY,'v7shadow');return 'v7shadow';}
 if(q==='champion'){localStorage.removeItem(KEY);return 'champion';}
 return localStorage.getItem(KEY)==='v7shadow'?'v7shadow':'champion';}catch(e){return 'champion';}}
function manifest(){if(mode()!=='v7shadow')return Promise.resolve(null);
 return fetch('/assets/emb_v7_manifest.json?v=e08abe05').then(function(r){if(!r.ok)throw 0;return r.json();})
 .then(function(m){if(!m||m.rows!==12966||m.dim!==64)throw 0;return m;})
 .catch(function(){console.warn('[vh] shadow unavailable, champion serving');return null;});}
function panel(){if(mode()!=='v7shadow')return;
 manifest().then(function(m){var d=document.createElement('section');
  d.setAttribute('aria-label','Shadow model preview');d.className='vh-shadow-panel';
  d.style.cssText='margin:16px auto;max-width:960px;padding:16px;border:1px dashed currentColor;border-radius:12px;min-height:44px';
  var avail=m&&m.artifact&&m.artifact.retrieved;
  d.innerHTML='<strong>New model preview (shadow — doesn\u2019t change your score)</strong><p>'+
   (m?('emb_v7 val top1 '+m.eval.val.top1+' \u00b7 test top1 '+m.eval.test.top1+' \u00b7 promotion not proven. '+
   (avail?'Map uncertainty / post-grade / twins compare active.':'Bundle artifact pending retrieval from nugatron (sha 243590ee\u2026); champion serving, compare panels fail closed.'))
   :'Shadow unavailable; champion serving.')+
   ' <a href="/models/emb-v7">Model card</a> \u00b7 <a href="?model=champion">Exit preview</a></p>';
  document.body.appendChild(d);});}
window.VHModel={mode:mode,manifest:manifest};
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',panel);else panel();
})();
