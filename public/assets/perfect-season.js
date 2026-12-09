/* Perfect Season + Build-a-Baller — one game, two modes.
 * Data: real rows only, full scale, never synthetic.
 *  - vectors.json: 12,966 player-seasons, v[14] era-z, p 0-4 -> PG/SG/SF/PF/C.
 *  - player_team_season.json: "Name|season" -> team abbrev (name-normalized join).
 *  - skills.json: grades 12,966 x 12, percentile 0-99, index-aligned with vectors.
 *  - mtnn_embeddings.f32: 12,966 x 64 v5 champion embedding, lazy at chemistry time.
 * Chemistry is a stated heuristic (equal-weight percentile blend of era-z
 * complementarity + twin distance), shown in plain words, never as a number.
 * Sim: stochastic game-by-game, seeded RNG (D1). Daily board shares one seed.
 * The embedding source is one swap point (VHPS.loadEmbedding) for Lane A.
 */
(function (root) {
  'use strict';

  var POSITIONS = ['PG', 'SG', 'SF', 'PF', 'C'];
  var FEATURES = ['PTS', 'AST', 'OREB', 'DREB', 'STL', 'BLK', 'TOV', 'FG3A', 'FGA', 'FTA', 'FG3_PCT', 'FG_PCT', 'FT_PCT', 'PLUS_MINUS'];
  // Rating weights on the 14 era-z features (sum 1.00; TOV is negative).
  var RW = [0.28, 0.12, 0.06, 0.08, 0.08, 0.08, -0.08, 0.04, 0.04, 0.04, 0.06, 0.08, 0.04, 0.08];
  // Opponent labels only (no rosters): the 30 abbreviations in team-rosters.json 2026-27.
  var OPP_TEAMS = ['ATL', 'BOS', 'BKN', 'CHA', 'CHI', 'CLE', 'DAL', 'DEN', 'DET', 'GSW', 'HOU', 'IND', 'LAC', 'LAL', 'MEM', 'MIA', 'MIL', 'MIN', 'NOP', 'NYK', 'OKC', 'ORL', 'PHI', 'PHX', 'POR', 'SAC', 'SAS', 'TOR', 'UTA', 'WAS'];
  var SKILL_ORDER = ['shooting', 'finishing', 'playmaking', 'rim', 'impact'];
  var SKILL_LABEL = { shooting: 'Shooting', finishing: 'Finishing', playmaking: 'Playmaking', rim: 'Rim protection', impact: 'Impact' };

  var $ = function (id) { return document.getElementById(id); };
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function mulberry32(a) {
    return function () {
      a |= 0; a = (a + 0x6D2B79F5) | 0;
      var t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  function hashSeed(str) {
    var h = 2166136261;
    for (var i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
    return h >>> 0;
  }
  function dayKey(d) {
    d = d || new Date();
    var m = d.getMonth() + 1, day = d.getDate();
    return d.getFullYear() + '-' + (m < 10 ? '0' + m : m) + '-' + (day < 10 ? '0' + day : day);
  }
  function normalizeName(n) {
    return String(n || '').toLowerCase().replace(/[.']/g, '').replace(/\s+/g, ' ').trim();
  }
  function clamp(x, lo, hi) { return Math.max(lo, Math.min(hi, x)); }

  /* ---------- ratings (era-z only, no raw stats exist in vectors.json) ---------- */
  function playerRating(row) {
    var v = row.v || [], s = 0;
    for (var k = 0; k < 14; k++) s += RW[k] * (typeof v[k] === 'number' ? v[k] : 0);
    return clamp(Math.round(55 + 22 * s), 1, 99);
  }
  function skillWords(grade) {
    if (grade >= 90) return 'elite for his era';
    if (grade >= 75) return 'strong for his era';
    if (grade >= 60) return 'solid for his era';
    if (grade >= 40) return 'average for his era';
    return 'quiet for his era';
  }
  function cosine(a, b) {
    var dot = 0, na = 0, nb = 0;
    for (var k = 0; k < a.length; k++) { dot += a[k] * b[k]; na += a[k] * a[k]; nb += b[k] * b[k]; }
    if (!na || !nb) return 0;
    return dot / (Math.sqrt(na) * Math.sqrt(nb));
  }
  function complementarity(va, vb) { return 1 - Math.abs(cosine(va, vb)); }
  function percentileOf(x, sample) {
    if (!sample.length) return 50;
    var below = 0;
    for (var i = 0; i < sample.length; i++) if (sample[i] <= x) below++;
    return Math.round((below / sample.length) * 100);
  }

  /* ---------- data ---------- */
  var S = {
    players: null, teams: null, skills: null, skillMeta: null,
    rosters: null, // "TEAM|season" -> [rowIdx]
    dealKeys: [],  // roster keys with at least one charted row
    embedding: null, embeddingFailed: false,
    mode: 'season', daily: true, blind: false,
    seed: 0, rng: null, round: 0,
    picks: [null, null, null, null, null], // rowIdx per position slot
    skips: { team: 0, era: 0 },
    deal: null, // {key, team, season, candidates:[rowIdx]}
    baller: null, // {skill, grade, donor} per SKILL_ORDER slot
    ballerRound: 0, ballerPicks: [],
    sim: null, hintUsed: false
  };
  var EMBEDDING_URL = '/assets/mtnn_embeddings.f32';
  var EMBEDDING_ROWS = 12966, EMBEDDING_DIM = 64;

  function loadJSON(url) {
    return fetch(url).then(function (r) { if (!r.ok) throw new Error(url + ' HTTP ' + r.status); return r.json(); });
  }
  function setEmbeddingStatus(text) {
    if (typeof document === 'undefined') return;
    var el = document.getElementById('ps-embedding-pill');
    if (el) el.textContent = text;
  }
  // The one swap point for Lane A: a future embedding plugs in here.
  function loadEmbedding() {
    if (S.embedding || S.embeddingFailed) return Promise.resolve(S.embedding);
    return fetch(EMBEDDING_URL).then(function (r) {
      if (!r.ok) throw new Error('embedding HTTP ' + r.status);
      return r.arrayBuffer();
    }).then(function (buf) {
      if (buf.byteLength < EMBEDDING_ROWS * EMBEDDING_DIM * 4) throw new Error('embedding short');
      S.embedding = new Float32Array(buf, 0, EMBEDDING_ROWS * EMBEDDING_DIM);
      setEmbeddingStatus('Twin distance: on');
      return S.embedding;
    }).catch(function (e) {
      S.embeddingFailed = true;
      console.error('Perfect Season: twin-distance embedding failed to load; chemistry is degraded to playing-style only.', e);
      setEmbeddingStatus('Twin distance unavailable \u2014 style-only chemistry');
      return null;
    });
  }
  function embeddingRow(idx) {
    if (!S.embedding) return null;
    return S.embedding.subarray(idx * EMBEDDING_DIM, (idx + 1) * EMBEDDING_DIM);
  }
  function setEmbeddingSource(url) { EMBEDDING_URL = url; S.embedding = null; S.embeddingFailed = false; }

  function buildRosters(players, teamMap) {
    var rosters = {}, i, row, key, team;
    for (i = 0; i < players.length; i++) {
      row = players[i];
      team = teamMap[normalizeName(row.name) + '|' + row.season];
      if (!team) continue; // 504 rows have no team key (spelling gap); never dealt
      key = team + '|' + row.season;
      (rosters[key] || (rosters[key] = [])).push(i);
    }
    var keys = Object.keys(rosters);
    return { rosters: rosters, keys: keys };
  }

  /* ---------- chemistry (plain words only) ---------- */
  function pairChemistry(aIdx, bIdx, refSample) {
    var va = S.players[aIdx].v, vb = S.players[bIdx].v;
    var comp = complementarity(va, vb);
    var compPct = percentileOf(comp, refSample.comp);
    var out = { comp: comp, compPct: compPct, twinPct: null, blend: compPct, twinSim: null };
    var ea = embeddingRow(aIdx), eb = embeddingRow(bIdx);
    if (ea && eb) {
      var sim = cosine(ea, eb);
      out.twinSim = sim;
      out.twinPct = percentileOf(sim, refSample.twin);
      out.blend = Math.round((compPct + out.twinPct) / 2);
    }
    return out;
  }
  function chemistryLine(pc) {
    // Never a number, never a cosine. Two plain-words lines at most.
    if (pc.twinPct != null) {
      if (pc.twinPct >= 75 && pc.compPct >= 60) return 'These two play the same way — good. They cover the same ground together.';
      if (pc.compPct >= 75) return 'These two cover each other\u2019s gaps — different strengths, one fit.';
      if (pc.blend >= 60) return 'These two fit fine — no clash, no magic.';
      return 'These two overlap a lot — the fit is ordinary.';
    }
    if (pc.compPct >= 75) return 'These two cover each other\u2019s gaps — different strengths, one fit.';
    if (pc.compPct >= 60) return 'These two fit fine — no clash, no magic.';
    return 'These two overlap a lot — the fit is ordinary.';
  }
  function teamChemistry(picks, refSample) {
    var pairs = [], i, j, pc, sum = 0;
    for (i = 0; i < picks.length; i++) for (j = i + 1; j < picks.length; j++) {
      if (picks[i] == null || picks[j] == null) continue;
      pc = pairChemistry(picks[i], picks[j], refSample);
      pairs.push({ a: picks[i], b: picks[j], pc: pc });
      sum += pc.blend;
    }
    var mean = pairs.length ? Math.round(sum / pairs.length) : 50;
    return { pairs: pairs, mean: mean, bonus: Math.round(((mean - 50) / 50) * 3) };
  }
  // Reference sample: 200 random pairs, seeded, so percentiles are stable per draft.
  function referenceSample(seed) {
    var rng = mulberry32(seed), comp = [], twin = [], n = S.players.length, i, a, b;
    for (i = 0; i < 200; i++) {
      a = Math.floor(rng() * n); b = Math.floor(rng() * n);
      if (a === b) continue;
      comp.push(complementarity(S.players[a].v, S.players[b].v));
      if (S.embedding) twin.push(cosine(embeddingRow(a), embeddingRow(b)));
    }
    return { comp: comp, twin: twin };
  }

  /* ---------- slot machine ---------- */
  function dealRound() {
    var pos = S.round, tries = 0, key, roster, cands;
    while (tries < 60) {
      tries++;
      key = S.dealKeys[Math.floor(S.rng() * S.dealKeys.length)];
      roster = S.rosters[key] || [];
      cands = roster.filter(function (idx) { return S.players[idx].p === pos; });
      if (cands.length) break;
    }
    if (!cands || !cands.length) {
      // Fallback: any roster with this position (thin team-seasons exist).
      var all = [];
      S.dealKeys.forEach(function (k) {
        (S.rosters[k] || []).forEach(function (idx) { if (S.players[idx].p === pos) all.push(idx); });
      });
      cands = all;
      key = 'ANY|' + S.players[all[0]].season;
    }
    cands = cands.slice().sort(function (a, b) { return playerRating(S.players[b]) - playerRating(S.players[a]); }).slice(0, 6);
    var parts = key.split('|');
    S.deal = { key: key, team: parts[0], season: parts[1] === 'ANY' ? S.players[cands[0]].season : parts[1], candidates: cands };
    return S.deal;
  }
  function skipTeam() {
    if (S.skips.team >= 1) return null;
    S.skips.team++;
    var era = S.deal ? S.deal.season : null, tries = 0, key, roster, cands;
    while (tries < 60) {
      tries++;
      key = S.dealKeys[Math.floor(S.rng() * S.dealKeys.length)];
      if (era && key.split('|')[1] !== era) continue;
      roster = S.rosters[key] || [];
      cands = roster.filter(function (idx) { return S.players[idx].p === S.round; });
      if (cands.length) break;
    }
    if (!cands || !cands.length) return dealRound();
    cands = cands.slice().sort(function (a, b) { return playerRating(S.players[b]) - playerRating(S.players[a]); }).slice(0, 6);
    S.deal = { key: key, team: key.split('|')[0], season: era, candidates: cands };
    return S.deal;
  }
  function skipEra() {
    if (S.skips.era >= 1) return null;
    S.skips.era++;
    return dealRound();
  }
  function pickCandidate(idx) {
    if (S.players[idx].p !== S.round) return false; // wrong slot: refused
    S.picks[S.round] = idx;
    S.round++;
    if (S.round < 5) dealRound();
    return true;
  }

  /* ---------- sim (D1: stochastic game-by-game, seeded) ---------- */
  function teamRating(picks, chemBonus) {
    var sum = 0, n = 0;
    picks.forEach(function (idx) { if (idx != null) { sum += playerRating(S.players[idx]); n++; } });
    return n ? (sum / n) + (chemBonus || 0) : 62;
  }
  function simSeason(teamR, seed) {
    var rng = mulberry32(seed), games = [], wins = 0, i, oppR, p, win, margin, us, them, opp;
    for (i = 0; i < 82; i++) {
      oppR = 62 + (rng() + rng() + rng() - 1.5) * 6; // ~N(62, 6) by Irwin-Hall
      p = 1 / (1 + Math.exp(-(teamR - oppR) / 8));
      win = rng() < p;
      margin = Math.round(2 + Math.abs((rng() + rng() - 1) * 9));
      us = Math.round(112 + (teamR - 62) * 0.9 + (rng() - 0.5) * 10);
      them = us + (win ? -margin : margin);
      opp = OPP_TEAMS[Math.floor(rng() * OPP_TEAMS.length)];
      if (win) wins++;
      games.push({ g: i + 1, opp: opp, oppR: Math.round(oppR * 10) / 10, win: win, us: us, them: them });
    }
    return { games: games, wins: wins, losses: 82 - wins, teamR: Math.round(teamR * 10) / 10 };
  }

  /* ---------- why line (plain words, one sentence) ---------- */
  function whyLine(picks, chem, sim) {
    var best = null, bestGrade = -1, covered = 0, weakest = null, weakestGrade = 101, k;
    var teamGrades = [];
    for (k = 0; k < 12; k++) {
      var g = 0;
      picks.forEach(function (idx) { if (idx != null) g = Math.max(g, S.skills.grades[idx][k]); });
      teamGrades.push(g);
      if (g >= 75) covered++;
      if (g < weakestGrade) { weakestGrade = g; weakest = S.skillMeta.skills[k].label; }
      if (g > bestGrade) { bestGrade = g; best = S.skillMeta.skills[k]; }
    }
    var names = picks.map(function (idx) { return idx == null ? '—' : S.players[idx].name; });
    var star = picks.map(function (idx) { return idx == null ? 0 : playerRating(S.players[idx]); });
    var starIdx = star.indexOf(Math.max.apply(null, star));
    var starName = names[starIdx] || 'your five';
    var w = sim.wins + '–' + sim.losses + ' — your five cover ' + covered + ' of 12 skills, ' +
      starName + ' leads the way, and the group ' +
      (chem.mean >= 60 ? 'covers each other\u2019s gaps.' : chem.mean >= 45 ? 'fits fine, no magic.' : 'overlaps more than it covers.');
    if (weakestGrade < 60) w += ' Weakest spot: ' + weakest.toLowerCase() + '.';
    return w;
  }
  function gradeToPercentile(grade) { return grade; } // grades already are 0-99 percentiles
  function projectionLine(skillKey, grade) {
    var top = 100 - grade;
    return 'A ' + grade + ' ' + SKILL_LABEL[skillKey].toLowerCase() + ' grade scores like the top ' + Math.max(top, 1) + '% of the league.';
  }

  /* ---------- share card (one format across games: 1080x1350 canvas) ---------- */
  function shareTextSeason() {
    var lines = S.picks.map(function (idx, i) {
      var r = idx == null ? null : S.players[idx];
      var team = r ? (S.teams[normalizeName(r.name) + '|' + r.season] || '') : '';
      return POSITIONS[i] + ' ' + (r ? r.name + ' ' + r.season + (team ? ' (' + team + ')' : '') : '—');
    });
    return '🏀 Perfect Season — Vector Hoops\n' + lines.join('\n') +
      '\nRecord: ' + S.sim.wins + '–' + S.sim.losses +
      '\n' + whyLine(S.picks, S.chem, S.sim) +
      '\nPlay: https://hoops.dumbmodel.com/perfect-season';
  }

  /* ---------- node QA hook (browser-ignored) ---------- */
  var api = {
    mulberry32: mulberry32, hashSeed: hashSeed, dayKey: dayKey, normalizeName: normalizeName,
    playerRating: playerRating, cosine: cosine, complementarity: complementarity,
    percentileOf: percentileOf, buildRosters: buildRosters, teamRating: teamRating,
    simSeason: simSeason, projectionLine: projectionLine, POSITIONS: POSITIONS,
    _state: S, _loadEmbedding: loadEmbedding, _setEmbeddingSource: setEmbeddingSource,
    _pairChemistry: pairChemistry, _teamChemistry: teamChemistry, _referenceSample: referenceSample,
    _whyLine: whyLine, _dealRound: dealRound, _pickCandidate: pickCandidate,
    _skipTeam: skipTeam, _skipEra: skipEra
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.VHPS = api;

  /* ---------- browser mount (guarded; node never runs this) ---------- */
  if (typeof document === 'undefined') return;

  var bootError = null;
  function fail(msg) {
    var el = $('ps-error');
    if (el) { el.hidden = false; el.innerHTML = '<h2 class="state__title">The game data didn\u2019t load</h2><p>' + esc(msg) + ' Nothing was invented in the meantime.</p>'; }
  }
  function toast(msg) { try { if (window.VHToast) window.VHToast.show(msg); } catch (e) {} }

  function badgeHTML(idx) {
    var grades = S.skills.grades[idx], out = [], k;
    for (k = 0; k < 12; k++) {
      if (grades[k] >= 90) out.push('<span class="pill pill-yellow">' + esc(S.skillMeta.skills[k].badge) + '</span>');
    }
    return out.join('');
  }
  function skillLine(idx) {
    var grades = S.skills.grades[idx], best = -1, bi = 0, k;
    for (k = 0; k < 12; k++) if (grades[k] > best) { best = grades[k]; bi = k; }
    return esc(S.skillMeta.skills[bi].label) + ' — ' + skillWords(best);
  }

  function renderSlots() {
    var el = $('ps-slots'); if (!el) return;
    el.innerHTML = S.picks.map(function (idx, i) {
      var r = idx == null ? null : S.players[idx];
      return '<div class="ps-slot' + (idx != null ? ' is-filled' : '') + '">' +
        '<span class="ps-slot__pos">' + POSITIONS[i] + '</span>' +
        '<span class="ps-slot__name">' + (r ? esc(r.name) + ' <span class="small-mono">' + esc(r.season) + '</span>' : 'Empty') + '</span>' +
        '</div>';
    }).join('');
  }
  function renderDeal() {
    var d = S.deal, el = $('ps-deal'); if (!el || !d) return;
    $('ps-round-label').textContent = 'Round ' + (S.round + 1) + ' of 5 — pick your ' + POSITIONS[S.round];
    $('ps-deal-meta').textContent = d.team + ' · ' + d.season;
    $('btn-skip-team').disabled = S.skips.team >= 1;
    $('btn-skip-era').disabled = S.skips.era >= 1;
    el.innerHTML = d.candidates.map(function (idx) {
      var r = S.players[idx];
      var body = S.blind
        ? '<b>' + esc(r.name) + '</b><span class="small-mono">' + esc(r.season) + ' · ' + esc(d.team) + '</span>'
        : '<b>' + esc(r.name) + '</b><span class="small-mono">' + esc(r.season) + ' · ' + esc(d.team) + ' · ' + esc(POSITIONS[r.p]) + '</span>' +
          '<span class="caption">' + skillLine(idx) + '</span><span class="badge-row">' + badgeHTML(idx) + '</span>';
      return '<button type="button" class="card ps-pick" data-idx="' + idx + '">' + body + '</button>';
    }).join('');
    el.querySelectorAll('.ps-pick').forEach(function (btn) {
      btn.addEventListener('click', function () { onPick(parseInt(btn.getAttribute('data-idx'), 10)); });
    });
  }
  function renderChemistry() {
    var el = $('ps-chemistry'); if (!el) return;
    var filled = S.picks.filter(function (x) { return x != null; });
    if (filled.length < 2) { el.innerHTML = '<p class="caption">Chemistry shows after your second pick.</p>'; return; }
    var ref = S._ref || (S._ref = referenceSample(S.seed));
    var chem = teamChemistry(S.picks, ref);
    S.chem = chem;
    var lines = chem.pairs.map(function (pr) {
      return '<p>· <b>' + esc(S.players[pr.a].name) + ' + ' + esc(S.players[pr.b].name) + '</b> — ' + esc(chemistryLine(pr.pc)) + '</p>';
    }).join('');
    var embNote = S.embeddingFailed
      ? '<p class="caption">Twin distance is unavailable right now — chemistry here comes from playing style only.</p>'
      : (S.embedding ? '' : '<p class="caption">Twin distance loads with the draft — chemistry starts from playing style.</p>');
    el.innerHTML = '<h3 class="hd">How your five fit</h3>' + lines + embNote +
      '<p class="caption">Chemistry is a stated heuristic — era-adjusted style fit plus twin distance — not a measured fact.</p>';
  }
  function onPick(idx) {
    if (!pickCandidate(idx)) { toast('That player does not play this position.'); return; }
    renderSlots();
    renderChemistry();
    if (S.round < 5) { renderDeal(); }
    else { $('ps-draft').hidden = true; $('ps-sim').hidden = false; runSim(); }
  }
  function runSim() {
    var ref = S._ref || (S._ref = referenceSample(S.seed));
    var chem = teamChemistry(S.picks, ref);
    S.chem = chem;
    var teamR = teamRating(S.picks, chem.bonus);
    var draftHash = S.picks.join('.');
    var seed = S.daily ? hashSeed(dayKey() + ':' + draftHash) : (S.seed ^ hashSeed(draftHash));
    S.sim = simSeason(teamR, seed);
    renderSim();
  }
  function renderSim() {
    var sim = S.sim, el = $('ps-jumbotron');
    $('ps-record').textContent = sim.wins + '–' + sim.losses;
    $('ps-why').textContent = whyLine(S.picks, S.chem, sim);
    $('ps-sim-sub').textContent = S.daily
      ? 'Daily board · ' + dayKey() + ' · same seed for everyone today'
      : 'Practice · random seed';
    el.innerHTML = sim.games.map(function (g) {
      return '<li class="' + (g.win ? 'is-win' : 'is-loss') + '"><span>G' + g.g + '</span><span>vs ' + esc(g.opp) + '</span><span>' +
        (g.win ? 'W' : 'L') + ' ' + g.us + '–' + g.them + '</span></li>';
    }).join('');
    $('ps-result').hidden = false;
  }

  /* ---------- Build-a-Baller ---------- */
  function ballerDeal() {
    var skill = SKILL_ORDER[S.ballerRound];
    var key = S.skillMeta.skills.map(function (s) { return s.key; }).indexOf(skill);
    var donors = [], seen = {}, tries = 0;
    while (donors.length < 5 && tries < 200) {
      tries++;
      var idx = Math.floor(S.rng() * S.players.length);
      if (seen[idx]) continue;
      seen[idx] = 1;
      donors.push({ idx: idx, grade: S.skills.grades[idx][key] });
    }
    donors.sort(function (a, b) { return b.grade - a.grade; });
    S.ballerDeal = { skill: skill, key: key, donors: donors };
    return S.ballerDeal;
  }
  function renderBaller() {
    var d = S.ballerDeal, el = $('ps-baller-deal'); if (!el || !d) return;
    $('ps-baller-label').textContent = 'Part ' + (S.ballerRound + 1) + ' of 5 — pick your ' + SKILL_LABEL[d.skill];
    el.innerHTML = d.donors.map(function (o) {
      var r = S.players[o.idx];
      return '<button type="button" class="card ps-pick" data-idx="' + o.idx + '" data-grade="' + o.grade + '">' +
        '<b>' + esc(r.name) + '</b><span class="small-mono">' + esc(r.season) + ' · ' + esc(POSITIONS[r.p] == null ? '' : POSITIONS[r.p]) + '</span>' +
        '<span class="caption">' + esc(SKILL_LABEL[d.skill]) + ' grade ' + o.grade + ' — ' + skillWords(o.grade) + '</span></button>';
    }).join('');
    el.querySelectorAll('.ps-pick').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var idx = parseInt(btn.getAttribute('data-idx'), 10);
        var grade = parseInt(btn.getAttribute('data-grade'), 10);
        S.ballerPicks.push({ skill: d.skill, grade: grade, donor: idx });
        S.ballerRound++;
        if (S.ballerRound < 5) { ballerDeal(); renderBaller(); renderBallerSlots(); }
        else { renderBallerResult(); }
      });
    });
  }
  function renderBallerSlots() {
    var el = $('ps-baller-slots'); if (!el) return;
    el.innerHTML = SKILL_ORDER.map(function (skill, i) {
      var p = S.ballerPicks[i];
      return '<div class="ps-slot' + (p ? ' is-filled' : '') + '"><span class="ps-slot__pos">' + esc(SKILL_LABEL[skill]) + '</span>' +
        '<span class="ps-slot__name">' + (p ? esc(S.players[p.donor].name) + ' · ' + p.grade : 'Empty') + '</span></div>';
    }).join('');
  }
  function renderBallerResult() {
    $('ps-baller-draft').hidden = true;
    var el = $('ps-baller-result'); el.hidden = false;
    var badges = S.ballerPicks.filter(function (p) { return p.grade >= 90; })
      .map(function (p) { return esc(S.skillMeta.skills.filter(function (s) { return s.key === p.skill; })[0].badge); });
    el.innerHTML = '<h3 class="hd">Your baller is built</h3>' +
      S.ballerPicks.map(function (p) {
        return '<p>· <b>' + esc(SKILL_LABEL[p.skill]) + ' ' + p.grade + '</b> — ' + esc(S.players[p.donor].name) + ' ' + esc(S.players[p.donor].season) + '. ' + esc(projectionLine(p.skill, p.grade)) + '</p>';
      }).join('') +
      (badges.length ? '<div class="badge-row">' + badges.map(function (b) { return '<span class="pill pill-yellow">' + b + '</span>'; }).join('') + '</div>' : '') +
      '<p class="caption">Projection: each grade is a percentile against the league. A grade of 92 scores like the top 8% — a projection, not a model claim.</p>' +
      '<div class="share-bar"><button class="btn btn-primary" id="btn-baller-share" type="button">Share baller</button>' +
      '<button class="btn" id="btn-baller-copy" type="button">Copy text</button></div>';
    $('btn-baller-share').addEventListener('click', function () { downloadBallerCard(); });
    $('btn-baller-copy').addEventListener('click', function () {
      var t = '🏀 Build-a-Baller — Vector Hoops\n' + S.ballerPicks.map(function (p) {
        return SKILL_LABEL[p.skill] + ' ' + p.grade + ' — ' + S.players[p.donor].name + ' ' + S.players[p.donor].season;
      }).join('\n') + '\nPlay: https://hoops.dumbmodel.com/perfect-season';
      copyText(t);
    });
  }
  function copyText(t) {
    function done() { toast('Copied — paste it anywhere'); }
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(t).then(done, function () { toast('Copy failed — sorry'); });
    else toast('Copy is blocked in this browser.');
  }

  /* ---------- share card (canvas, same 1080x1350 format as Twenty Questions) ---------- */
  function tok(n, fb) { var v = ''; try { v = getComputedStyle(document.documentElement).getPropertyValue(n).trim(); } catch (e) {} return v || fb; }
  function drawCard(lines, title, sub, why) {
    var W = 1080, H = 1350, c = document.createElement('canvas');
    c.width = W; c.height = H;
    var x = c.getContext('2d');
    var bg = tok('--bg', 'white'), fg = tok('--fg', 'black'), fg2 = tok('--fg-2', 'dimgray'), fg3 = tok('--fg-3', 'gray');
    var accent = tok('--accent', 'firebrick'), line = tok('--line', 'lightgray');
    var face = getComputedStyle(document.body).fontFamily, mono = tok('--font-code', face), disp = tok('--font-display', face);
    x.fillStyle = bg; x.fillRect(0, 0, W, H);
    x.strokeStyle = fg; x.lineWidth = 18; x.strokeRect(10, 10, W - 20, H - 20);
    x.fillStyle = fg; x.fillRect(0, 0, W, 110);
    x.fillStyle = bg; x.font = '700 30px ' + mono;
    x.fillText('VECTOR HOOPS · ' + title, 36, 48);
    x.font = '700 22px ' + mono; x.globalAlpha = 0.75;
    x.fillText(sub, 36, 84); x.globalAlpha = 1;
    x.fillStyle = accent; x.font = '800 44px ' + disp;
    x.fillText(lines[0], 48, 220);
    x.fillStyle = fg; x.font = '700 30px ' + mono;
    lines.slice(1).forEach(function (ln, i) { x.fillText(ln, 48, 290 + i * 52); });
    x.fillStyle = fg2; x.font = '700 26px ' + mono;
    if (why) { x.fillText('Why: ' + why.slice(0, 90), 48, 290 + (lines.length - 1) * 52 + 70); }
    x.fillStyle = fg; x.font = '700 30px ' + mono;
    x.fillText('hoops.dumbmodel.com/perfect-season', 48, H - 90);
    x.font = '700 22px ' + mono; x.fillStyle = fg3;
    x.fillText('Free · No account · No ads · Real data only', 48, H - 52);
    return c;
  }
  function downloadSeasonCard() {
    try {
      var lines = [S.sim.wins + '–' + S.sim.losses + ' — Perfect Season'];
      S.picks.forEach(function (idx, i) {
        var r = S.players[idx];
        lines.push(POSITIONS[i] + ' ' + r.name + ' ' + r.season);
      });
      var c = drawCard(lines, 'PERFECT SEASON', (S.daily ? 'Daily board · ' : 'Practice · ') + dayKey(), $('ps-why') ? $('ps-why').textContent : '');
      var a = document.createElement('a');
      a.download = 'perfect-season-result.png'; a.href = c.toDataURL('image/png'); a.click();
      toast('Share card downloaded');
    } catch (e) { toast('Could not make the card — use Copy text'); }
  }
  function downloadBallerCard() {
    try {
      var lines = ['Build-a-Baller'];
      S.ballerPicks.forEach(function (p) { lines.push(SKILL_LABEL[p.skill] + ' ' + p.grade + ' — ' + S.players[p.donor].name); });
      var c = drawCard(lines, 'BUILD-A-BALLER', 'Five skills, five real players');
      var a = document.createElement('a');
      a.download = 'build-a-baller-result.png'; a.href = c.toDataURL('image/png'); a.click();
      toast('Share card downloaded');
    } catch (e) { toast('Could not make the card — use Copy text'); }
  }

  /* ---------- boot ---------- */
  function boot() {
    var params = new URLSearchParams(location.search);
    S.daily = params.get('mode') !== 'practice';
    S.mode = params.get('tab') === 'baller' ? 'baller' : 'season';
    S.seed = S.daily ? hashSeed(dayKey()) : (Date.now() ^ Math.floor(Math.random() * 1e9));
    var datePill = $('ps-date-pill'); if (datePill) datePill.textContent = dayKey();
    S.rng = mulberry32(S.seed);
    Promise.all([
      loadJSON('assets/vectors.json?v=5e7141ff'),
      loadJSON('assets/player_team_season.json?v=0c472066'),
      loadJSON('assets/skills.json?v=e7655730')
    ]).then(function (res) {
      var vec = res[0], teamMap = res[1], skills = res[2];
      if (!vec.players || vec.players.length !== 12966) throw new Error('vectors.json did not hold 12,966 rows');
      var normMap = {};
      Object.keys(teamMap).forEach(function (k) {
        var parts = k.split('|');
        normMap[normalizeName(parts[0]) + '|' + parts[1]] = teamMap[k];
      });
      S.players = vec.players; S.teams = normMap; S.skills = skills; S.skillMeta = skills;
      var built = buildRosters(vec.players, normMap);
      S.rosters = built.rosters; S.dealKeys = built.keys;
      if (!S.dealKeys.length) throw new Error('no team-season rosters joined');
      wireUI();
      loadEmbedding().then(function () { renderChemistry(); });
    }).catch(function (e) { bootError = e; fail('The game data didn\u2019t load (' + (e && e.message ? e.message : 'unknown') + '). Check your connection and try again.'); });
  }
  function wireUI() {
    // Tabs: Perfect Season is the front door (D8); Build-a-Baller is the second tab.
    var tabSeason = $('tab-season'), tabBaller = $('tab-baller');
    function show(mode) {
      S.mode = mode;
      tabSeason.classList.toggle('is-active', mode === 'season');
      tabBaller.classList.toggle('is-active', mode === 'baller');
      $('ps-season').hidden = mode !== 'season';
      $('ps-baller').hidden = mode !== 'baller';
      if (mode === 'baller' && !S.ballerDeal) { ballerDeal(); renderBaller(); renderBallerSlots(); }
    }
    tabSeason.addEventListener('click', function () { show('season'); });
    tabBaller.addEventListener('click', function () { show('baller'); });
    $('btn-skip-team').addEventListener('click', function () { if (skipTeam()) renderDeal(); });
    $('btn-skip-era').addEventListener('click', function () { if (skipEra()) renderDeal(); });
    $('btn-blind').addEventListener('click', function () {
      S.blind = !S.blind;
      $('btn-blind').textContent = S.blind ? 'Blind Draft: on' : 'Blind Draft: off';
      renderDeal();
    });
    $('btn-mode-daily').addEventListener('click', function () { location.href = '/perfect-season'; });
    $('btn-mode-practice').addEventListener('click', function () { location.href = '/perfect-season?mode=practice'; });
    $('btn-share').addEventListener('click', downloadSeasonCard);
    $('btn-copy').addEventListener('click', function () { copyText(shareTextSeason()); });
    $('btn-again').addEventListener('click', function () { location.reload(); });
    show(S.mode);
    renderSlots();
    dealRound();
    renderDeal();
    renderChemistry();
  }
  boot();
})(typeof window !== 'undefined' ? window : this);
