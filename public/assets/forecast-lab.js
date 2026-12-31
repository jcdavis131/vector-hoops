/* forecast-lab.js — call the model's 2026-27 projection.
 * Two current players, one stat: who does arc-ridge-v1 project higher
 * per game? The reveal shows both projections. A prior, not a promise —
 * the page says so, and the forecaster's calibration ships in the pool file. */
(function () {
  'use strict';
  var A = window.VHArcade;
  if (!A) {
    var stage0 = document.getElementById('lab-stage');
    if (stage0) stage0.innerHTML = '<p class="game-note" role="alert">The lab did not start — its game engine failed to load. Reload to try again.</p>';
    return;
  }
  var store = A.scoreStore('vh.forecastLab');
  var ROUNDS = 10;
  var STATS = [
    { key: 'pts', label: 'points per game' },
    { key: 'trb', label: 'rebounds per game' },
    { key: 'ast', label: 'assists per game' },
    { key: 'stl', label: 'steals per game' },
    { key: 'blk', label: 'blocks per game' },
    { key: 'tp', label: 'made threes per game' }
  ];
  var state = { players: [], round: 0, score: 0, streak: 0, locked: false, rand: null };

  function $(id) { return document.getElementById(id); }

  function next() {
    state.locked = false;
    var stat = STATS[Math.floor(state.rand() * STATS.length)];
    // Bias toward recognizable names: sample from the top 160 by projected pts.
    var pair = A.pickN(state.rand, state.players.slice(0, 160), 2, null);
    if (Math.abs(pair[0][stat.key] - pair[1][stat.key]) < 0.15) return next();
    state.current = { stat: stat, pair: pair };
    $('lab-status').innerHTML = '<span>Round <b>' + (state.round + 1) + '/' + ROUNDS +
      '</b></span><span>Score <b>' + state.score + '</b></span><span>Streak <b>' +
      state.streak + '</b></span>' +
      (store.get().best != null ? '<span>Best <b>' + store.get().best + '/' + ROUNDS + '</b></span>' : '');
    $('lab-stage').innerHTML =
      '<p class="game-status">Who does the model project for more <b>' + stat.label +
      '</b> in 2026-27?</p><div class="duel">' + pair.map(function (p, i) {
        return '<button type="button" class="player-card" data-cand="' + i + '">' +
          '<span class="player-card__pos">last charted ' + A.esc(p.last) + '</span>' +
          '<span class="player-card__name">' + A.esc(p.n) + '</span>' +
          '<span class="player-card__meta" data-reveal></span></button>' +
          (i === 0 ? '<span class="duel__vs">vs</span>' : '');
      }).join('') + '</div><div class="share-row" id="lab-next"></div>';
    document.querySelectorAll('[data-cand]').forEach(function (b) {
      b.addEventListener('click', function () { answer(Number(b.getAttribute('data-cand'))); });
    });
  }

  function answer(i) {
    if (state.locked) return;
    state.locked = true;
    var cur = state.current, k = cur.stat.key;
    var right = cur.pair[i][k] > cur.pair[1 - i][k];
    if (right) { state.score += 1; state.streak += 1; } else { state.streak = 0; }
    document.querySelectorAll('[data-cand]').forEach(function (b, j) {
      b.disabled = true;
      b.classList.add(cur.pair[j][k] > cur.pair[1 - j][k] ? 'is-right' : 'is-wrong');
      b.querySelector('[data-reveal]').textContent =
        'projected ' + cur.pair[j][k].toFixed(2) + ' ' + cur.stat.label;
    });
    state.round += 1; /* score-refresh: status must show post-answer score, incl. round 10 */
    var st=$('lab-status'); if(st) st.innerHTML=st.innerHTML.replace(/Score <b>\d+<\/b>/,'Score <b>'+state.score+'</b>').replace(/Streak <b>\d+<\/b>/,'Streak <b>'+state.streak+'</b>');
    var last = state.round >= ROUNDS;
    $('lab-next').innerHTML = '<button type="button" class="arcade-btn arcade-btn--primary" id="lab-go">' +
      (last ? 'See final score' : 'Next call') + '</button>' +
      '<span class="share-row__status">' + (right ? 'Right — you read the prior.' : 'The model leans the other way.') + '</span>';
    $('lab-go').addEventListener('click', function () { last ? finish() : next(); });
    $('lab-go').focus();
  }

  function finish() {
    store.record(state.score, null);
    $('lab-stage').innerHTML = '<section class="grade-card"><div class="grade-card__top">' +
      '<span class="grade-card__letter">' + state.score + '</span><div>' +
      '<span class="grade-card__score">of ' + ROUNDS + ' projections called</span>' +
      '<p class="grade-card__words">These are arc-ridge-v1 priors for 2026-27, calibrated on ' +
      '2025-26 — a starting point the season will argue with, not a promise.</p></div></div>' +
      '<div class="share-row"><button type="button" class="arcade-btn arcade-btn--primary" id="lab-again">Play again</button>' +
      '<a class="arcade-btn" href="/draft-night" style="display:inline-flex;align-items:center;text-decoration:none">Draft Night</a></div></section>';
    $('lab-again').addEventListener('click', function () { start(); });
  }

  function start() {
    state.round = 0; state.score = 0; state.streak = 0;
    state.rand = A.rng('forecast-' + Math.random().toString(36).slice(2, 9));
    next();
  }

  fetch('/assets/arcade_pool.json?v=0959ad37')
    .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
    .then(function (pool) {
      var players = pool && pool.forecast && pool.forecast.players;
      if (!Array.isArray(players) || players.length < 2) throw new Error('forecast pool shape');
      state.players = players;
      $('pool-note').textContent = (pool.forecast.label || 'Forecast pool') + ' (' + players.length + ' current players).';
      start();
    })
    .catch(function () {
      $('lab-stage').innerHTML = '<p class="game-note" role="alert">The forecast pool did not load. Reload to try again.</p>';
    });
})();
