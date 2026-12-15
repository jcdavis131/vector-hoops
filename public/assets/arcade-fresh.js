/* arcade-fresh.js — the current-NBA strip: ESPN standings + leaders.
 * Only site.api.espn.com (the host the CSP already allows). Any failure or
 * unrecognized shape leaves the static fallback copy standing — nothing
 * here is ever invented, and the strip labels itself with an as-of time. */
(function () {
  'use strict';
  var A = window.VHArcade;
  if (!A) return;
  var STANDINGS = 'https://site.api.espn.com/apis/v2/sports/basketball/nba/standings';
  var LEADERS = 'https://site.api.espn.com/apis/site/v2/sports/basketball/nba/leaders';

  function get(url) {
    var ctl = null;
    try { ctl = new AbortController(); setTimeout(function () { ctl.abort(); }, 8000); } catch (e) {}
    return fetch(url, ctl ? { signal: ctl.signal } : undefined)
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); });
  }

  function render(standings, leaders) {
    var el = document.getElementById('fresh-strip');
    if (!el || (!standings.length && !leaders.length)) return;
    var parts = ['<span class="fresh-strip__k">Current NBA</span>'];
    if (standings.length) {
      var top = standings.slice(0, 3).map(function (t) {
        return '<span class="fresh-strip__item"><b>' + A.esc(t.abbr) + '</b> ' +
          t.wins + '–' + t.losses + '</span>';
      }).join('');
      parts.push('<span>Best records</span>' + top);
    }
    leaders.slice(0, 3).forEach(function (l) {
      parts.push('<span class="fresh-strip__item">' + A.esc(l.category) + ': <b>' +
        A.esc(l.name) + '</b> ' + A.esc(l.value) + '</span>');
    });
    var when = new Date().toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
    parts.push('<span class="fresh-strip__asof">ESPN, as of ' + when + ' your time</span>');
    el.innerHTML = parts.join('');
    el.hidden = false;
  }

  function boot() {
    if (!document.getElementById('fresh-strip') || !window.fetch) return;
    Promise.allSettled([get(STANDINGS), get(LEADERS)]).then(function (res) {
      var standings = res[0].status === 'fulfilled' ? A.parseStandings(res[0].value) : [];
      var leaders = res[1].status === 'fulfilled' ? A.parseLeaders(res[1].value) : [];
      render(standings, leaders);
    }).catch(function () { /* fallback copy stands */ });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
