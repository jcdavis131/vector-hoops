/* eigen-clash.js — which candidate plays more like the target?
 * Cosine in the 14 era-z style vectors, current-NBA pool, 10 rounds.
 * The reveal shows both cosines: the geometry is the lesson. */
(function () {
  'use strict';
  var A = window.VHArcade;
  if (!A) return;
  var store = A.scoreStore('vh.eigenClash');
  var ROUNDS = 10;
  var state = { players: [], round: 0, score: 0, streak: 0, locked: false, rand: null };

  function $(id) { return document.getElementById(id); }
  function meta(p) { return A.esc(p.p) + (p.t ? ' · ' + A.esc(p.t) : '') + ' · ' + A.esc(p.s); }

  function next() {
    state.locked = false;
    var trio = A.pickN(state.rand, state.players, 3, null);
    var target = trio[0], cands = [trio[1], trio[2]];
    var cos = cands.map(function (c) { return A.cosine(target.v, c.v); });
    // Skip near-ties: a coin-flip round teaches nothing.
    if (Math.abs(cos[0] - cos[1]) < 0.08) return next();
    state.current = { target: target, cands: cands, cos: cos };
    $('clash-status').innerHTML = '<span>Round <b>' + (state.round + 1) + '/' + ROUNDS +
      '</b></span><span>Score <b>' + state.score + '</b></span><span>Streak <b>' +
      state.streak + '</b></span>' +
      (store.get().best != null ? '<span>Best <b>' + store.get().best + '/' + ROUNDS + '</b></span>' : '');
    $('clash-stage').innerHTML =
      '<div class="target-card"><span class="player-card__pos">Target</span>' +
      '<div class="target-card__name">' + A.esc(target.n) + '</div>' +
      '<span class="player-card__meta">' + meta(target) + ' season</span></div>' +
      '<p class="game-status">Who plays more like ' + A.esc(target.n.split(' ').slice(-1)[0]) + '?</p>' +
      '<div class="duel">' + cands.map(function (c, i) {
        return '<button type="button" class="player-card" data-cand="' + i + '">' +
          '<span class="player-card__pos">' + meta(c) + '</span>' +
          '<span class="player-card__name">' + A.esc(c.n) + '</span>' +
          '<span class="player-card__meta" data-reveal></span></button>' +
          (i === 0 ? '<span class="duel__vs">vs</span>' : '');
      }).join('') + '</div><div class="share-row" id="clash-next"></div>';
    document.querySelectorAll('[data-cand]').forEach(function (b) {
      b.addEventListener('click', function () { answer(Number(b.getAttribute('data-cand'))); });
    });
  }

  function answer(i) {
    if (state.locked) return;
    state.locked = true;
    var cur = state.current;
    var right = cur.cos[i] > cur.cos[1 - i];
    if (right) { state.score += 1; state.streak += 1; } else { state.streak = 0; }
    document.querySelectorAll('[data-cand]').forEach(function (b, j) {
      b.disabled = true;
      b.classList.add(cur.cos[j] > cur.cos[1 - j] ? 'is-right' : 'is-wrong');
      b.querySelector('[data-reveal]').textContent =
        'style similarity ' + cur.cos[j].toFixed(2) + (j === i ? (right ? ' — you called it' : ' — your pick') : '');
    });
    state.round += 1; /* score-refresh: status must show post-answer score, incl. round 10 */
    var st=$('clash-status'); if(st) st.innerHTML=st.innerHTML.replace(/Score <b>\d+<\/b>/,'Score <b>'+state.score+'</b>').replace(/Streak <b>\d+<\/b>/,'Streak <b>'+state.streak+'</b>');
    var last = state.round >= ROUNDS;
    $('clash-next').innerHTML = '<button type="button" class="arcade-btn arcade-btn--primary" id="clash-go">' +
      (last ? 'See final score' : 'Next clash') + '</button>' +
      '<span class="share-row__status">' + (right ? 'Right.' : 'The other one, by the geometry.') + '</span>';
    $('clash-go').addEventListener('click', function () { last ? finish() : next(); });
    $('clash-go').focus();
  }

  function finish() {
    store.record(state.score, null);
    $('clash-stage').innerHTML = '<section class="grade-card"><div class="grade-card__top">' +
      '<span class="grade-card__letter">' + state.score + '</span><div>' +
      '<span class="grade-card__score">of ' + ROUNDS + ' clashes called</span>' +
      '<p class="grade-card__words">Style cosine on the 14 era-z stats — same position is not ' +
      'the same style, which is the whole point of the atlas.</p></div></div>' +
      '<div class="share-row"><button type="button" class="arcade-btn arcade-btn--primary" id="clash-again">Play again</button>' +
      '<a class="arcade-btn" href="/draft-night" style="display:inline-flex;align-items:center;text-decoration:none">Draft Night</a></div></section>';
    $('clash-again').addEventListener('click', function () { start(); });
  }

  function start() {
    state.round = 0; state.score = 0; state.streak = 0;
    state.rand = A.rng('eigen-' + Math.random().toString(36).slice(2, 9));
    next();
  }

  fetch('/assets/arcade_pool.json?v=0959ad37')
    .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
    .then(function (pool) {
      state.players = pool.current.players;
      $('pool-note').textContent = 'Pool: ' + pool.current.label + '.';
      start();
    })
    .catch(function () {
      $('clash-stage').innerHTML = '<p class="game-note" role="alert">The player pool did not load. Reload to try again.</p>';
    });
})();
