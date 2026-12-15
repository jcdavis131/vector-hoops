/* arcade-core.js — shared pure logic for the arcade cabinets.
 * Draft Night grading, seeded RNG, ESPN standings/leaders parsers.
 * No DOM here except the optional score shelf; node tests import this file.
 * Vectors are the 14 era-z per-100 stats (assets/arcade_pool.json), not the
 * 64-d MTNN embedding — the grade says so wherever it is shown. */
(function (global) {
  'use strict';

  var POSITIONS = ['PG', 'SG', 'SF', 'PF', 'C'];
  // Feature order in arcade_pool.json (vectors.json contract).
  var F = { PTS: 0, AST: 1, OREB: 2, DREB: 3, STL: 4, BLK: 5, TOV: 6,
            FG3A: 7, FGA: 8, FTA: 9, FG3_PCT: 10, FG_PCT: 11, FT_PCT: 12,
            PLUS_MINUS: 13 };

  function hashSeed(str) {
    var h = 2166136261;
    str = String(str == null ? '' : str);
    for (var i = 0; i < str.length; i++) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  }

  // mulberry32: tiny deterministic RNG so a seed deals the same draft anywhere.
  function rng(seed) {
    var a = hashSeed(seed);
    return function () {
      a |= 0; a = (a + 0x6D2B79F5) | 0;
      var t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function pickN(rand, arr, n, exclude) {
    var pool = arr.filter(function (p) { return !exclude || !exclude[p.n]; });
    var out = [];
    while (out.length < n && pool.length) {
      out.push(pool.splice(Math.floor(rand() * pool.length), 1)[0]);
    }
    return out;
  }

  function cosine(a, b) {
    var dot = 0, na = 0, nb = 0;
    for (var i = 0; i < a.length; i++) {
      dot += a[i] * b[i]; na += a[i] * a[i]; nb += b[i] * b[i];
    }
    if (!na || !nb) return 0;
    return dot / (Math.sqrt(na) * Math.sqrt(nb));
  }

  function sigmoid(x) { return 1 / (1 + Math.exp(-x)); }
  function clamp(x, lo, hi) { return Math.max(lo, Math.min(hi, x)); }

  function top2(vals) {
    var s = vals.slice().sort(function (a, b) { return b - a; });
    return (s[0] + (s[1] == null ? s[0] : s[1])) / 2;
  }

  // Six plain-words skills from era-z vectors. Coverage asks: does somebody
  // on this five actually do each job, at an above-average level for their era?
  function skills(team) {
    function col(fn) { return team.map(function (p) { return fn(p.v); }); }
    return [
      { key: 'scoring', label: 'Scoring', z: top2(col(function (v) { return v[F.PTS]; })) },
      { key: 'playmaking', label: 'Playmaking', z: Math.max.apply(null, col(function (v) { return v[F.AST]; })) },
      { key: 'glass', label: 'Rebounding', z: top2(col(function (v) { return (v[F.OREB] + v[F.DREB]) / 2; })) },
      { key: 'defense', label: 'Defense', z: top2(col(function (v) { return (v[F.STL] + v[F.BLK]) / 2; })) },
      { key: 'shooting', label: 'Outside shooting', z: top2(col(function (v) { return (v[F.FG3A] + v[F.FG3_PCT]) / 2; })) },
      { key: 'impact', label: 'Impact', z: col(function (v) { return v[F.PLUS_MINUS]; })
          .reduce(function (a, b) { return a + b; }, 0) / team.length }
    ];
  }

  /* Grade a drafted five.
   * cohesion: mean pairwise cosine of the 14-d style vectors — do these five
   *   play alike? (Complementary positions pull it toward zero; that is the
   *   honest geometry, and coverage is what rewards complementarity.)
   * coverage: sigmoid of each skill z, averaged — every job covered?
   * wins: a toy projection from the blended score, labeled as such in the UI.
   * Calibrated by simulation (1000 drafts/mode): random picks land ~47
   * (current) / ~53 (all-time), greedy best-of-3 ~57 / ~69, S (>=80) is rare
   * outside all-time greedy play. Evidence: simulation.txt in the brief folder. */
  function grade(team) {
    var pairs = [];
    for (var i = 0; i < team.length; i++) {
      for (var j = i + 1; j < team.length; j++) pairs.push(cosine(team[i].v, team[j].v));
    }
    var cohesion = pairs.reduce(function (a, b) { return a + b; }, 0) / pairs.length;
    var cohesionScore = clamp((cohesion + 0.25) / 0.75 * 100, 0, 100);
    var sk = skills(team);
    sk.forEach(function (s) { s.score = Math.round(sigmoid((s.z - 0.5) / 0.75) * 100); });
    var coverage = sk.reduce(function (a, s) { return a + s.score; }, 0) / sk.length;
    var score = Math.round(0.35 * cohesionScore + 0.65 * coverage);
    var wins = Math.round(clamp(15 + score * 0.62, 12, 72));
    var letter = score >= 80 ? 'S' : score >= 70 ? 'A' : score >= 60 ? 'B'
      : score >= 50 ? 'C' : score >= 40 ? 'D' : 'F';
    var weakest = sk.slice().sort(function (a, b) { return a.score - b.score; })[0];
    var strongest = sk.slice().sort(function (a, b) { return b.score - a.score; })[0];
    return {
      score: score, letter: letter, wins: wins,
      cohesion: cohesion, cohesionScore: Math.round(cohesionScore),
      coverage: Math.round(coverage), skills: sk,
      strongest: strongest, weakest: weakest
    };
  }

  function byPosition(players) {
    var out = {};
    POSITIONS.forEach(function (pos) {
      out[pos] = players.filter(function (p) { return p.p === pos; });
    });
    return out;
  }

  // Deal one Draft Night: 3 choices per position, seeded, no name twice.
  function deal(players, seed) {
    var rand = rng(seed);
    var pools = byPosition(players);
    var used = {};
    return POSITIONS.map(function (pos) {
      var choices = pickN(rand, pools[pos], 3, used);
      choices.forEach(function (p) { used[p.n] = 1; });
      return { position: pos, choices: choices };
    });
  }

  /* ESPN parsers — defensive by design. Any shape we do not recognize parses
   * to an empty list and the UI keeps its honest fallback copy. */
  function parseStandings(d) {
    var out = [];
    var children = (d && Array.isArray(d.children)) ? d.children : [];
    children.forEach(function (conf) {
      var entries = (conf.standings && conf.standings.entries) || [];
      entries.forEach(function (e) {
        if (!e.team) return;
        var stats = {};
        (e.stats || []).forEach(function (s) { stats[s.name] = s; });
        var wins = stats.wins && stats.wins.value;
        var losses = stats.losses && stats.losses.value;
        if (wins == null || losses == null) return;
        out.push({
          conf: conf.name || conf.abbreviation || '',
          abbr: e.team.abbreviation || '', name: e.team.displayName || e.team.name || '',
          wins: wins, losses: losses,
          pct: stats.winPercent ? stats.winPercent.value : wins / Math.max(1, wins + losses)
        });
      });
    });
    return out.sort(function (a, b) { return b.pct - a.pct || b.wins - a.wins; });
  }

  /* One byathlete payload, sorted desc by cat.stat, so athletes[0] leads.
   * The value sits at categories[i].totals[j]; i and j resolve by the
   * schema's category/stat names, never hardcoded indexes. */
  function parseLeaders(d, cat, stat, label) {
    var a = d && d.athletes && d.athletes[0];
    var name = a && a.athlete && a.athlete.displayName;
    if (!name) return [];
    var cats = d.categories || [];
    for (var i = 0; i < cats.length; i++) {
      if (cats[i].name !== cat) continue;
      var j = (cats[i].names || []).indexOf(stat);
      var totals = a.categories && a.categories[i] && a.categories[i].totals;
      if (j < 0 || !totals || totals[j] == null) return [];
      return [{ category: label || stat, name: name, value: String(totals[j]) }];
    }
    return [];
  }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }

  // Persistent best/streak per cabinet, localStorage only, fail-quiet.
  function scoreStore(key) {
    function read() {
      try { return JSON.parse(localStorage.getItem(key)) || {}; } catch (e) { return {}; }
    }
    function write(v) { try { localStorage.setItem(key, JSON.stringify(v)); } catch (e) {} }
    return {
      get: read,
      record: function (score, day) {
        var s = read();
        s.plays = (s.plays || 0) + 1;
        if (s.best == null || score > s.best) s.best = score;
        if (day) {
          if (s.lastDay !== day) {
            var yesterday = new Date(Date.parse(day) - 86400000).toISOString().slice(0, 10);
            s.streak = s.lastDay === yesterday ? (s.streak || 0) + 1 : 1;
            s.lastDay = day;
          }
        }
        write(s);
        return s;
      }
    };
  }

  var api = {
    POSITIONS: POSITIONS, F: F, hashSeed: hashSeed, rng: rng, pickN: pickN,
    cosine: cosine, skills: skills, grade: grade, byPosition: byPosition,
    deal: deal, parseStandings: parseStandings, parseLeaders: parseLeaders,
    esc: esc, scoreStore: scoreStore
  };
  global.VHArcade = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
