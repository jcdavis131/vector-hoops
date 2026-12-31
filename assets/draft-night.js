/* draft-night.js — the flagship cabinet.
 * Slot-draft a five: 3 choices per position, one reroll token, graded on
 * cosine cohesion + skill coverage + a toy projected-wins line.
 * Pools: assets/arcade_pool.json (see scripts/build_arcade_pool.py for
 * provenance). Current NBA is the default; All-Time and a Daily seed
 * (same deal for everyone, America/New_York day) are one tap away. */
(function () {
  'use strict';
  var A = window.VHArcade;
  if (!A) return;
  var store = A.scoreStore('vh.draftNight');
  var state = { pool: null, mode: 'current', seed: '', rounds: [], round: 0,
                picks: [], rerolls: 1, done: false };

  function $(id) { return document.getElementById(id); }
  function etDay() {
    try {
      return new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York',
        year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date());
    } catch (e) { return new Date().toISOString().slice(0, 10); }
  }
  function topSkills(p) {
    var labels = [['Scoring', p.v[0]], ['Playmaking', p.v[1]],
      ['Rebounding', (p.v[2] + p.v[3]) / 2], ['Defense', (p.v[4] + p.v[5]) / 2],
      ['Shooting', (p.v[7] + p.v[10]) / 2], ['Impact', p.v[13]]];
    return labels.sort(function (a, b) { return b[1] - a[1]; }).slice(0, 2)
      .map(function (s) { return '<b>' + s[0] + '</b> ' + (s[1] >= 0 ? '+' : '') + s[1].toFixed(1); })
      .join(' · ');
  }
  function card(p, extra) {
    return '<span class="player-card__pos">' + A.esc(p.p) +
      (p.t ? ' · ' + A.esc(p.t) : '') + '</span>' +
      '<span class="player-card__name">' + A.esc(p.n) + '</span>' +
      '<span class="player-card__meta">' + A.esc(p.s) + ' season' + (extra || '') + '</span>' +
      '<span class="player-card__skills">' + topSkills(p) + ' <span>(era-z)</span></span>';
  }

  function poolPlayers() { return state.pool[state.mode === 'alltime' ? 'alltime' : 'current'].players; }

  function start(mode, seed) {
    state.mode = mode;
    state.seed = seed || (mode === 'daily' ? 'daily-' + etDay()
      : mode + '-' + Math.random().toString(36).slice(2, 9));
    var players = state.pool[mode === 'alltime' ? 'alltime' : 'current'].players;
    state.rounds = A.deal(players, state.seed);
    state.round = 0; state.picks = []; state.rerolls = 1; state.done = false;
    document.querySelectorAll('[data-mode]').forEach(function (b) {
      b.setAttribute('aria-pressed', b.getAttribute('data-mode') === mode ? 'true' : 'false');
    });
    $('grade-slot').innerHTML = '';
    render();
  }

  function render() {
    var s = store.get();
    $('draft-status').innerHTML =
      '<span>Seed <b>' + A.esc(state.seed) + '</b></span>' +
      '<span>Reroll token <b>' + state.rerolls + '</b></span>' +
      (s.best != null ? '<span>Best grade <b>' + s.best + '</b></span>' : '') +
      (s.streak ? '<span>Daily streak <b>' + s.streak + '</b></span>' : '');
    $('drafted-five').innerHTML = A.POSITIONS.map(function (pos, i) {
      var p = state.picks[i];
      return '<div class="drafted-five__slot' + (p ? ' is-filled' : '') + '">' +
        pos + (p ? '<b>' + A.esc(p.n) + '</b>' + A.esc(p.s) : '<b>—</b>waiting') + '</div>';
    }).join('');
    var slot = $('slot-slot');
    if (state.done) { slot.innerHTML = ''; return; }
    var round = state.rounds[state.round];
    slot.innerHTML =
      '<section class="slot-round" aria-label="Draft round">' +
      '<div class="slot-round__head"><span class="slot-round__pos">Round ' +
      (state.round + 1) + ' of 5 · ' + round.position + '</span>' +
      '<span class="slot-round__hint">The slot dealt three. Pick one' +
      (state.rerolls ? ', or spend your reroll token for three new names.' : '.') + '</span></div>' +
      '<div class="slot-choices">' + round.choices.map(function (p, i) {
        return '<button type="button" class="player-card" data-pick="' + i + '">' + card(p) + '</button>';
      }).join('') + '</div>' +
      '<div class="share-row"><button type="button" class="arcade-btn" id="reroll"' +
      (state.rerolls ? '' : ' disabled') + '>Reroll this round (' + state.rerolls + ' left)</button></div>' +
      '</section>';
    slot.querySelectorAll('[data-pick]').forEach(function (b) {
      b.addEventListener('click', function () { pick(Number(b.getAttribute('data-pick'))); });
    });
    var rr = $('reroll');
    if (rr) rr.addEventListener('click', reroll);
  }

  function reroll() {
    if (!state.rerolls || state.done) return;
    state.rerolls -= 1;
    var players = poolPlayers();
    var used = {};
    state.picks.forEach(function (p) { used[p.n] = 1; });
    state.rounds.slice(state.round + 1).forEach(function (r) {
      r.choices.forEach(function (p) { used[p.n] = 1; });
    });
    var rand = A.rng(state.seed + '-reroll-' + state.round);
    var pool = A.byPosition(players)[state.rounds[state.round].position];
    state.rounds[state.round].choices = A.pickN(rand, pool, 3, used);
    render();
  }

  function pick(i) {
    state.picks.push(state.rounds[state.round].choices[i]);
    state.round += 1;
    if (state.round >= 5) { state.done = true; finish(); }
    render();
  }

  function constellation(team) {
    // x/y are the atlas PCA sketch coordinates: the five as a constellation,
    // lines weighted by pairwise cosine. A sketch, labeled as one.
    var W = 520, H = 300, pad = 64;
    // Rescale to the five's own bounding box: atlas coordinates cluster, and
    // a constellation nobody can read is decoration, not a viz.
    var xs = team.map(function (p) { return p.x; }), ys = team.map(function (p) { return p.y; });
    var x0 = Math.min.apply(null, xs), x1 = Math.max.apply(null, xs);
    var y0 = Math.min.apply(null, ys), y1 = Math.max.apply(null, ys);
    var pts = team.map(function (p) {
      return { p: p,
        x: pad + (x1 > x0 ? (p.x - x0) / (x1 - x0) : 0.5) * (W - 2 * pad),
        y: pad + (y1 > y0 ? (p.y - y0) / (y1 - y0) : 0.5) * (H - 2 * pad) };
    });
    var lines = '', dots = '';
    for (var i = 0; i < pts.length; i++) {
      for (var j = i + 1; j < pts.length; j++) {
        var c = A.cosine(pts[i].p.v, pts[j].p.v);
        lines += '<line x1="' + pts[i].x.toFixed(1) + '" y1="' + pts[i].y.toFixed(1) +
          '" x2="' + pts[j].x.toFixed(1) + '" y2="' + pts[j].y.toFixed(1) +
          '" stroke="#232323" stroke-opacity="' + Math.max(0.06, Math.abs(c)).toFixed(2) +
          '" stroke-width="' + (1 + Math.max(0, c) * 4).toFixed(1) + '"/>';
      }
    }
    pts.forEach(function (pt) {
      dots += '<circle cx="' + pt.x.toFixed(1) + '" cy="' + pt.y.toFixed(1) +
        '" r="9" fill="#C1272D" stroke="#232323" stroke-width="2"/>' +
        '<text x="' + pt.x.toFixed(1) + '" y="' + (pt.y - 14).toFixed(1) +
        '" text-anchor="middle" font-size="12" font-weight="700" fill="#232323">' +
        A.esc(pt.p.n.replace(/ (Jr\.|III|II|IV)$/, '').split(' ').slice(-1)[0]) + ' · ' + pt.p.p + '</text>';
    });
    return '<svg class="constellation" viewBox="0 0 ' + W + ' ' + H + '" role="img" ' +
      'aria-label="Team constellation on the atlas sketch; thicker lines mean more alike styles">' +
      lines + dots + '</svg>';
  }

  function finish() {
    var g = A.grade(state.picks);
    var day = state.mode === 'daily' ? etDay() : null;
    store.record(g.score, day);
    var names = state.picks.map(function (p) { return p.p + ' ' + p.n; }).join(', ');
    var shareText = 'Draft Night ' + g.letter + ' (' + g.score + '/100, ~' + g.wins +
      ' wins): ' + names + '. Seed ' + state.seed;
    var shareUrl = location.origin + '/draft-night?mode=' + state.mode +
      '&seed=' + encodeURIComponent(state.seed);
    $('grade-slot').innerHTML =
      '<section class="grade-card" aria-label="Your grade">' +
      '<div class="grade-card__top"><span class="grade-card__letter">' + g.letter + '</span>' +
      '<div><span class="grade-card__score">' + g.score + '/100 · ~' + g.wins + ' projected wins</span>' +
      '<p class="grade-card__words">Cohesion ' + g.cohesionScore + '/100 (mean style similarity ' +
      g.cohesion.toFixed(2) + ') · Coverage ' + g.coverage + '/100. ' +
      'Strongest: <b>' + g.strongest.label + '</b>. Weakest: <b>' + g.weakest.label +
      '</b> — that is the job nobody on this five really does.</p></div></div>' +
      '<div class="skill-bars">' + g.skills.map(function (s) {
        return '<div class="skill-bar' + (s.key === g.weakest.key ? ' is-weak' : '') + '">' +
          '<div class="skill-bar__row"><span>' + s.label + '</span><b>' + s.score + '</b></div>' +
          '<div class="skill-bar__track"><div class="skill-bar__fill" style="width:' + s.score + '%"></div></div></div>';
      }).join('') + '</div>' + constellation(state.picks) +
      '<p class="game-note">Constellation: your five on the atlas sketch (PCA of the 14 era-z stats); ' +
      'thicker lines = more alike styles. Projected wins is a toy line from the grade, not a forecast. ' +
      'The grade uses the transparent 14-stat vectors, not the twin model.</p>' +
      '<div class="share-row">' +
      '<button type="button" class="arcade-btn arcade-btn--primary" id="share-btn">Copy share text + link</button>' +
      '<button type="button" class="arcade-btn" id="again-btn">Draft again</button>' +
      '<a class="arcade-btn" href="/play">Next game: Daily Court</a><a class="arcade-btn" href="/#atlas">See why on The Map</a>' +
      '<span class="share-row__status" id="share-status" role="status"></span></div></section>';
    $('share-btn').addEventListener('click', function () {
      var text = shareText + ' ' + shareUrl;
      function done() { $('share-status').textContent = 'Copied — send it to someone and make them beat it.'; }
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, function () {
          $('share-status').textContent = text;
        });
      } else { $('share-status').textContent = text; }
    });
    $('again-btn').addEventListener('click', function () { start(state.mode); });
    try { history.replaceState(null, '', shareUrl); } catch (e) {}
  }

  var coachNotes={fan:'Fan view: pick five, see the grade.',youth:'Youth coach: does every job have an owner — scorer, passer, rebounder, defender, shooter? Praise the job, not just the name.',hs:'HS coach: check spacing (shooting), help defense, and a second ball-handler against pressure.',pro:'College/Pro: coverage schemes, switchability and impact — weakest job is where opponents hunt you.'};
  function wireCoach(){document.querySelectorAll('[data-coach]').forEach(function(b){b.addEventListener('click',function(){document.querySelectorAll('[data-coach]').forEach(function(x){x.setAttribute('aria-pressed',x===b?'true':'false')});$('coach-note').textContent=coachNotes[b.getAttribute('data-coach')];try{localStorage.setItem('vh.coachLevel',b.getAttribute('data-coach'))}catch(e){}})});var ew=$('easy-words');if(ew)ew.addEventListener('click',function(){var on=ew.getAttribute('aria-pressed')!=='true';ew.setAttribute('aria-pressed',on?'true':'false');document.body.classList.toggle('easy-words',on);try{localStorage.setItem('vh.easyWords',on?'1':'0')}catch(e){}});var pr=$('print-lineup');if(pr)pr.addEventListener('click',function(){window.print()});}
  function boot() { wireCoach();
    var params = new URLSearchParams(location.search);
    fetch('/assets/arcade_pool.json?v=0959ad37')
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (pool) {
        state.pool = pool;
        $('pool-note').textContent = 'Current pool: ' + pool.current.label + ' (' +
          pool.current.players.length + ' players; ' + pool.current.excluded_no_charted_season +
          ' roster names have no charted season yet and sit out). All-Time: ' + pool.alltime.label +
          ' (' + pool.alltime.players.length + ' players).';
        var mode = params.get('mode');
        start(['current', 'alltime', 'daily'].indexOf(mode) >= 0 ? mode : 'current',
              params.get('seed') || undefined);
      })
      .catch(function () {
        $('slot-slot').innerHTML = '<p class="game-note" role="alert">The player pool did not load. ' +
          'Check your connection and reload — no fake draft will be dealt.</p>';
      });
    document.querySelectorAll('[data-mode]').forEach(function (b) {
      b.addEventListener('click', function () {
        if (state.pool) start(b.getAttribute('data-mode'));
      });
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
