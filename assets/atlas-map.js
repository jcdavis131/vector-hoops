/* atlas-map.js — the home-page instrument.
 *
 * Plots all 12,966 player-seasons from vectors_search_lite.json on a 2-D view
 * (x: paint → perimeter, y: scoring load; PCA of the 14 era-normalized
 * per-100 features, as recorded in vectors.json). Selecting a season asks the
 * 64-d MTNN embedding (VHMtnn, mtnn.js) for its three nearest seasons by
 * cosine similarity. Nothing here is invented: every name, season, archetype
 * and similarity comes from the shipped data files.
 */
(function () {
  'use strict';

  var DATA_URL = '/assets/vectors_search_lite.json';
  /* game14.k8 names (vectors.json clusters / cluster-ids.js). The lite
     file's `c` is a game14 index — see pipeline/build_lite.py. Do not
     label it with mtnn64 or legacy names. */
  var ARCHETYPES = [
    'Rim protection + offensive glass',
    'Three-point volume (low finishing)',
    'Playmaking + steals',
    'Offensive glass + defensive glass',
    'Three-point volume + shot volume',
    'Three-point volume + three-point accuracy',
    'Scoring volume + shot volume',
    'Rim pressure (FTs) + defensive glass'
  ];
  var FEATURED = { n: 'Stephen Curry', s: '2015-16' };
  var reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  var $ = function (id) { return document.getElementById(id); };
  var canvas = $('sky-canvas');
  if (!canvas) return;
  var wrap = $('map-wrap');
  var ctx = canvas.getContext('2d');
  var tip = $('hover-tip');

  // ---------- capability: the atlas must announce its material (panel v4) ----------
  // Live instance: "Interactive model — drag to explore".
  // Fallback:      "Still from the interactive model — tap to explore" + retry.
  var interactiveTimer = null;
  function setCapabilityLabel(text) {
    var el = $('atlas-capability');
    if (!el) {
      el = document.createElement('p');
      el.id = 'atlas-capability';
      el.className = 'atlas-capability';
      if (canvas.parentNode) canvas.parentNode.insertBefore(el, canvas.nextSibling);
    }
    el.textContent = text;
  }
  function showStill(reason) {
    if (interactiveTimer) { clearTimeout(interactiveTimer); interactiveTimer = null; }
    canvas.hidden = true;
    var s = $('atlas-state');
    if (s) {
      s.hidden = false;
      s.innerHTML = '<p><b>Still from the interactive model — tap to explore.</b><br>' +
        esc(reason) + '</p><p><button type="button" class="btn" id="atlas-retry">Try the live map</button></p>';
      var b = $('atlas-retry');
      if (b) b.addEventListener('click', function () { location.reload(); });
    }
    setCapabilityLabel('Still from the interactive model — tap to explore');
  }
  function markInteractive() {
    if (interactiveTimer) { clearTimeout(interactiveTimer); interactiveTimer = null; }
    var s = $('atlas-state'); if (s) s.hidden = true;
    setCapabilityLabel('Interactive model — drag to explore');
  }
  if (!ctx) { showStill('This device could not start the map canvas.'); return; }

  var P = [];            // players
  var W = 0, H = 0, DPR = 1;
  var PAD = 28;
  var grid = null, GX = 64, GY = 40;
  var selected = -1, peers = [], hover = -1, filterArch = -1, twinBands = null;
  var teams = [], hlTeam = -1, hlRoster = [], hlRosterSet = null;
  var cycleTimer = null, cycleOn = false, nameToLatest = {};
  var GOLD = '#e8b500', CYCLE_MS = 6000;
  var revealT = reduceMotion ? 1 : 0;
  var bounds = { x0: 0, x1: 1, y0: 0, y1: 1 };

  // ---------- named concept axes (semanticspace-inspired) ----------
  // Default view is the PCA map; the picker swaps in plain-words concepts
  // derived from the 14 era-normalized features (assets/atlas-concepts.json).
  var PCA_AXES = {
    pca1: { name: 'Paint vs perimeter', lo: 'bigs (boards, blocks)', hi: 'shooters (3PA, 3P%)' },
    pca2: { name: 'Scoring load', lo: 'high-usage scorers', hi: 'low-usage role players' }
  };
  var view = { x: { type: 'pca1' }, y: { type: 'pca2' }, mode: '2d' };
  var concepts = null, conceptsLoading = false, conceptsQueued = null;

  function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
  var COL = {};
  function readColors() {
    COL.accent = '#FF7A33'; // the field is always the dark void, so the bright accent is used in both themes
    COL.dot = 'rgba(214,222,232,';
    COL.axis = 'rgba(255,255,255,0.07)';
    COL.axisStrong = 'rgba(255,255,255,0.14)';
    COL.peer = '#F4F6F8';
  }

  function fmtSeason(s) { return (s || '').replace('-', '–'); }
  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }

  // ---------- geometry ----------
  function sx(x) { return PAD + (x - bounds.x0) / (bounds.x1 - bounds.x0) * (W - PAD * 2); }
  function sy(y) { return PAD + (y - bounds.y0) / (bounds.y1 - bounds.y0) * (H - PAD * 2); }

  function computeBounds() {
    var x0 = 1, x1 = 0, y0 = 1, y1 = 0;
    for (var i = 0; i < P.length; i++) {
      var p = P[i];
      if (p.x < x0) x0 = p.x; if (p.x > x1) x1 = p.x;
      if (p.y < y0) y0 = p.y; if (p.y > y1) y1 = p.y;
    }
    // symmetric margins about the centre so the crosshair sits on the true middle
    var cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
    var hx = (x1 - x0) / 2 * 1.04, hy = (y1 - y0) / 2 * 1.06;
    bounds = { x0: cx - hx, x1: cx + hx, y0: cy - hy, y1: cy + hy };
  }

  function buildGrid() {
    grid = new Array(GX * GY);
    for (var g = 0; g < grid.length; g++) grid[g] = [];
    for (var i = 0; i < P.length; i++) {
      var gx = Math.min(GX - 1, Math.max(0, Math.floor(sx(P[i].x) / W * GX)));
      var gy = Math.min(GY - 1, Math.max(0, Math.floor(sy(P[i].y) / H * GY)));
      grid[gy * GX + gx].push(i);
    }
  }

  function nearestAt(mx, my, radius) {
    if (!grid) return -1;
    var gx = Math.floor(mx / W * GX), gy = Math.floor(my / H * GY), best = -1, bd = radius * radius;
    for (var dy = -1; dy <= 1; dy++) for (var dx = -1; dx <= 1; dx++) {
      var cx = gx + dx, cy = gy + dy;
      if (cx < 0 || cy < 0 || cx >= GX || cy >= GY) continue;
      var cell = grid[cy * GX + cx];
      for (var k = 0; k < cell.length; k++) {
        var i = cell[k];
        if (filterArch >= 0 && P[i].c !== filterArch) continue;
        var ddx = sx(P[i].x) - mx, ddy = sy(P[i].y) - my, d = ddx * ddx + ddy * ddy;
        if (d < bd) { bd = d; best = i; }
      }
    }
    return best;
  }

  // ---------- drawing ----------
  function resize() {
    var r = wrap.getBoundingClientRect();
    DPR = Math.min(2, window.devicePixelRatio || 1);
    W = Math.max(280, Math.round(r.width));
    H = Math.max(260, Math.round(r.height));
    canvas.width = Math.round(W * DPR);
    canvas.height = Math.round(H * DPR);
    canvas.style.width = W + 'px';
    canvas.style.height = H + 'px';
    PAD = W < 520 ? 18 : 36;
    if (P.length) buildGrid();
    draw();
  }

  function draw() {
    if (!ctx) return;
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    ctx.clearRect(0, 0, W, H);

    // one-point frame: centre crosshair + quiet quarter lines
    ctx.lineWidth = 1;
    ctx.strokeStyle = COL.axis;
    ctx.beginPath();
    for (var q = 1; q < 4; q++) {
      if (q === 2) continue;
      var gx = Math.round(PAD + (W - PAD * 2) * q / 4) + 0.5;
      var gy = Math.round(PAD + (H - PAD * 2) * q / 4) + 0.5;
      ctx.moveTo(gx, PAD); ctx.lineTo(gx, H - PAD);
      ctx.moveTo(PAD, gy); ctx.lineTo(W - PAD, gy);
    }
    ctx.stroke();
    ctx.strokeStyle = COL.axisStrong;
    ctx.beginPath();
    var mx = Math.round(W / 2) + 0.5, my = Math.round(H / 2) + 0.5;
    ctx.moveTo(mx, PAD); ctx.lineTo(mx, H - PAD);
    ctx.moveTo(PAD, my); ctx.lineTo(W - PAD, my);
    ctx.stroke();
    // centre circle
    ctx.beginPath(); ctx.arc(mx, my, Math.min(W, H) * 0.09, 0, Math.PI * 2); ctx.stroke();

    // 1-D line mode: a baseline to read the sort against
    if (view.mode === '1d') {
      ctx.strokeStyle = COL.axisStrong;
      ctx.beginPath();
      var by = Math.round(sy(0.5)) + 0.5;
      ctx.moveTo(PAD, by); ctx.lineTo(W - PAD, by);
      ctx.stroke();
    }

    if (!P.length) return;

    // points — revealed from the centre outward during the opening
    var n = P.length, rad = W < 520 ? 1.05 : 1.25;
    // LOD hook (atlas-regions.js): uniform stride subsample with a visible note.
    // Unset (0/undefined) = every point, the historical behavior.
    var cap = window.__vhAtlasCap > 0 ? window.__vhAtlasCap : 0;
    var stride = cap > 0 && n > cap ? Math.ceil(n / cap) : 1;
    var maxR = Math.hypot(W / 2, H / 2) * revealT;
    var dim = selected >= 0 || filterArch >= 0 || hlTeam >= 0;
    var inRoster = hlRosterSet;
    for (var i = 0; i < n; i += stride) {
      var p = P[i], x = sx(p.x), y = sy(p.y);
      if (revealT < 1 && Math.hypot(x - W / 2, y - H / 2) > maxR) continue;
      var a;      if (filterArch >= 0) a = p.c === filterArch ? 0.85 : 0.07;
      else if (inRoster) a = inRoster[i] ? 0.9 : 0.06;
      else a = dim ? 0.26 : 0.5;
      ctx.fillStyle = COL.dot + a + ')';
      ctx.fillRect(x - rad, y - rad, rad * 2, rad * 2);
    }

    // team highlight: the roster's latest seasons glow gold
    if (inRoster) {
      ctx.fillStyle = GOLD;
      var gr = W < 520 ? 2.4 : 3;
      for (var ri = 0; ri < hlRoster.length; ri++) {
        var rp = P[hlRoster[ri]], gx2 = sx(rp.x), gy2 = sy(rp.y);
        if (revealT < 1 && Math.hypot(gx2 - W / 2, gy2 - H / 2) > maxR) continue;
        ctx.beginPath(); ctx.arc(gx2, gy2, gr, 0, Math.PI * 2); ctx.fill();
      }
    }

    // peers: hairlines back to the selected season, then rings
    if (selected >= 0) {
      var s = P[selected], ssx = sx(s.x), ssy = sy(s.y);
      ctx.strokeStyle = 'rgba(244,246,248,0.35)';
      ctx.setLineDash([2, 4]);
      ctx.beginPath();
      peers.forEach(function (pr) { var q = P[pr.id]; if (!q) return; ctx.moveTo(ssx, ssy); ctx.lineTo(sx(q.x), sy(q.y)); });
      ctx.stroke();
      ctx.setLineDash([]);
      peers.forEach(function (pr, k) {
        var q = P[pr.id]; if (!q) return;
        var qx = sx(q.x), qy = sy(q.y);
        ctx.fillStyle = COL.peer;
        ctx.beginPath(); ctx.arc(qx, qy, 3, 0, Math.PI * 2); ctx.fill();
        ctx.strokeStyle = COL.peer; ctx.lineWidth = 1;
        ctx.beginPath(); ctx.arc(qx, qy, 8, 0, Math.PI * 2); ctx.stroke();
        ctx.fillStyle = COL.peer;
        ctx.font = '600 10px ' + (css('--font-display') || 'sans-serif');
        ctx.fillText(String(k + 1), qx + 11, qy - 9);
      });

      // selected: accent crosshair to both edges + ring
      ctx.strokeStyle = COL.accent; ctx.globalAlpha = 0.5; ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(Math.round(ssx) + 0.5, PAD); ctx.lineTo(Math.round(ssx) + 0.5, H - PAD);
      ctx.moveTo(PAD, Math.round(ssy) + 0.5); ctx.lineTo(W - PAD, Math.round(ssy) + 0.5);
      ctx.stroke();
      ctx.globalAlpha = 1;
      ctx.fillStyle = COL.accent;
      ctx.beginPath(); ctx.arc(ssx, ssy, 4.5, 0, Math.PI * 2); ctx.fill();
      ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.arc(ssx, ssy, 11, 0, Math.PI * 2); ctx.stroke();
    }

    if (hover >= 0 && hover !== selected) {
      var h = P[hover];
      ctx.strokeStyle = COL.peer; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.arc(sx(h.x), sy(h.y), 6, 0, Math.PI * 2); ctx.stroke();
    }
  }

  function opening() {
    if (reduceMotion) { revealT = 1; draw(); return; }
    var t0 = performance.now(), dur = 1400;
    function step(t) {
      var k = Math.min(1, (t - t0) / dur);
      revealT = 1 - Math.pow(1 - k, 3);
      draw();
      if (k < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  }

  // ---------- readout ----------
  function renderReadout() {
    var sel = $('atlas-selected'), body = $('atlas-peers-body'), status = $('atlas-peers-status');
    if (!sel || !body) return;
    if (selected < 0) {
      sel.innerHTML = '<p class="readout__empty">Select any point on the atlas, or search a name above.</p>';
      body.innerHTML = '';
      if (status) status.textContent = '';
      return;
    }
    var p = P[selected];
    sel.innerHTML =
      '<div class="readout__label">Selected season</div>' +
      '<div class="readout__name">' + esc(p.n) + '</div>' +
      '<dl class="readout__facts">' +
        '<div><dt>Season</dt><dd>' + esc(fmtSeason(p.s)) + '</dd></div>' +
        '<div><dt>Archetype</dt><dd>' + esc(ARCHETYPES[p.c] || '—') + '</dd></div>' +
        '<div><dt>' + esc(axisName(view.x)) + '</dt><dd>' + p.x.toFixed(3) + '</dd></div>' +
        (view.mode === '1d' ? '' :
          '<div><dt>' + esc(axisName(view.y)) + '</dt><dd>' + p.y.toFixed(3) + '</dd></div>') +
      '</dl>' +
      '<a class="readout__link" href="/players?q=' + encodeURIComponent(p.n) + '">Open ' + esc(p.n) + ' dossier →</a>';

    if (!window.VHPeers || !window.VHPeers.isReady()) {
      body.innerHTML = [0, 1, 2].map(function (k) {
        return '<tr class="is-loading"><td class="r">' + (k + 1) + '</td><td><span class="skeleton"></span></td><td><span class="skeleton skeleton--s"></span></td><td class="hide-s"><span class="skeleton"></span></td><td class="r"><span class="skeleton skeleton--s"></span></td></tr>';
      }).join('');
      if (status) status.textContent = 'Loading nearest-neighbor list…';
      return;
    }
    if (status) status.textContent = '';
    body.innerHTML = peers.map(function (pr, k) {
      var q = P[pr.id];
      return '<tr data-id="' + pr.id + '" tabindex="0" aria-label="Select ' + esc(q.n) + ' ' + esc(q.s) + '">' +
        '<td class="r num">' + (k + 1) + '</td>' +
        '<td class="peer-name">' + esc(q.n) + '</td>' +
        '<td class="num">' + esc(fmtSeason(q.s)) + '</td>' +
        '<td class="hide-s">' + esc(ARCHETYPES[q.c] || '—') + '</td>' +
        '<td class="r num peer-sim">' + (window.VHTwinBands
          ? window.VHTwinBands.inlineHTML(twinBands, pr.sim)
          : pr.sim.toFixed(3)) + '</td></tr>';
    }).join('');
  }

  function computePeers() {
    peers = [];
    if (selected < 0 || !window.VHPeers || !window.VHPeers.isReady()) return;
    var name = P[selected].n;
    // other players only: a player's own adjacent seasons are trivially close
    peers = window.VHPeers.topK(selected, 3, function (i) { return P[i] && P[i].n !== name; });
  }

  function select(i, opts) {
    opts = opts || {};
    selected = (i == null || i < 0 || i >= P.length) ? -1 : i;
    computePeers();
    renderReadout();
    draw();
    try { (window.__vhAtlasSelect || []).forEach(function (cb) { cb(selected >= 0 ? P[selected] : null); }); } catch (e) {}
    var live = $('atlas-live');
    if (live && selected >= 0) live.textContent = P[selected].n + ', ' + fmtSeason(P[selected].s) + ' selected.';
    if (!opts.noUrl) {
      try {
        var u = new URL(location.href);
        if (selected >= 0) u.searchParams.set('id', String(selected)); else u.searchParams.delete('id');
        history.replaceState(null, '', u);
      } catch (e) {}
    }
  }

  function ensurePeers() {
    if (!window.VHPeers) return;
    // Precomputed top-8 peers (~1.2 MB JSON) instead of the 3.3 MB raw
    // embedding matrix: every neighbor list is a build-time constant.
    window.VHPeers.load(function (ok) {
      if (!ok) {
        var status = $('atlas-peers-status');
        if (status) status.textContent = 'The peer list could not be loaded on this connection. The atlas still works; peers will appear when the data arrives.';
        var body = $('atlas-peers-body'); if (body) body.innerHTML = '';
        return;
      }
      computePeers(); renderReadout(); draw();
    });
  }

  // ---------- search ----------
  function initSearch() {
    var input = $('atlas-search'), list = $('atlas-results');
    if (!input || !list) return;
    var results = [], active = -1;
    function close() { list.hidden = true; input.setAttribute('aria-expanded', 'false'); active = -1; input.removeAttribute('aria-activedescendant'); }
    function render() {
      if (!results.length) { list.innerHTML = '<li class="atlas-results__empty" role="presentation">No season matches that name.</li>'; list.hidden = false; return; }
      list.innerHTML = results.map(function (i, k) {
        var p = P[i];
        return '<li role="option" id="atlas-opt-' + k + '" data-id="' + i + '"' + (k === active ? ' aria-selected="true" class="is-active"' : ' aria-selected="false"') + '>' +
          '<span>' + esc(p.n) + '</span><span class="num">' + esc(fmtSeason(p.s)) + '</span></li>';
      }).join('');
      list.hidden = false; input.setAttribute('aria-expanded', 'true');
      if (active >= 0) input.setAttribute('aria-activedescendant', 'atlas-opt-' + active);
    }
    input.addEventListener('input', function () {
      var q = input.value.trim().toLowerCase();
      if (q.length < 2) { close(); return; }
      var starts = [], contains = [];
      for (var i = 0; i < P.length; i++) {
        var n = P[i].n.toLowerCase();
        if (n.indexOf(q) === 0 || n.indexOf(' ' + q) > -1) starts.push(i);
        else if (n.indexOf(q) > -1) contains.push(i);
      }
      // Rank: match tier first (name/word-start before substring), then
      // MOST RECENT season first. The old comparator only ordered identical
      // names and left everything else in file order — and the index is
      // chronological, so a surname query filled the 8 slots with the
      // OLDEST namesakes ("Curry" showed Dell and Michael, never Stephen).
      var tier = {};
      starts.forEach(function (i) { tier[i] = 0; });
      contains.forEach(function (i) { tier[i] = 1; });
      var all = starts.concat(contains);
      all.sort(function (a, b) {
        if (tier[a] !== tier[b]) return tier[a] - tier[b];
        if (P[a].s !== P[b].s) return P[b].s > P[a].s ? 1 : -1;
        return P[a].n < P[b].n ? -1 : P[a].n > P[b].n ? 1 : 0;
      });
      results = all.slice(0, 8); active = results.length ? 0 : -1; render();
    });
    input.addEventListener('keydown', function (e) {
      if (list.hidden) return;
      if (e.key === 'ArrowDown') { active = Math.min(results.length - 1, active + 1); render(); e.preventDefault(); }
      else if (e.key === 'ArrowUp') { active = Math.max(0, active - 1); render(); e.preventDefault(); }
      else if (e.key === 'Enter') { if (active >= 0) { select(results[active]); input.value = P[results[active]].n + ' ' + fmtSeason(P[results[active]].s); close(); } e.preventDefault(); }
      else if (e.key === 'Escape') { close(); }
    });
    list.addEventListener('mousedown', function (e) {
      var li = e.target.closest('li[data-id]'); if (!li) return;
      e.preventDefault();
      var i = +li.getAttribute('data-id'); select(i); input.value = P[i].n + ' ' + fmtSeason(P[i].s); close();
    });
    input.addEventListener('blur', function () { setTimeout(close, 120); });
  }

  // ---------- legend (archetype filter) ----------
  function initLegend() {
    var host = $('atlas-legend'); if (!host) return;
    var counts = new Array(8).fill(0);
    P.forEach(function (p) { if (p.c >= 0 && p.c < 8) counts[p.c]++; });
    host.innerHTML = ARCHETYPES.map(function (a, k) {
      return '<button type="button" class="legend-chip" data-arch="' + k + '" aria-pressed="false"><span>' + esc(a) + '</span><span class="num">' + counts[k].toLocaleString('en-US') + '</span></button>';
    }).join('');
    host.addEventListener('click', function (e) {
      var b = e.target.closest('[data-arch]'); if (!b) return;
      var k = +b.getAttribute('data-arch');
      filterArch = filterArch === k ? -1 : k;
      host.querySelectorAll('[data-arch]').forEach(function (el) { el.setAttribute('aria-pressed', String(+el.getAttribute('data-arch') === filterArch)); });
      draw();
    });
  }

  // ---------- team highlight ----------
  function normName(s) {
    return String(s).toLowerCase()
      .replace(/\s+(jr|sr|ii|iii|iv|v)\.?$/, '')  // lite data strips suffixes
      .replace(/[^a-z0-9]/g, '');
  }
  function buildNameIndex() {
    nameToLatest = {};
    for (var i = 0; i < P.length; i++) {
      var k = normName(P[i].n), cur = nameToLatest[k];
      if (cur == null || P[i].s > P[cur].s) nameToLatest[k] = i;
    }
  }
  function teamRosterIdx(t) {
    var out = [];
    (t.players || []).forEach(function (nm) {
      var i = nameToLatest[normName(nm)];
      if (i != null) out.push(i);
    });
    return out;
  }
  function renderCaption() {
    var cap = $('team-caption');
    if (!cap) return;
    if (hlTeam < 0 || !teams[hlTeam]) { cap.hidden = true; return; }
    var t = teams[hlTeam];
    cap.innerHTML = '<span class="dot"></span><span><b>' + esc(t.name) + '</b>' +
      ' <span class="num">· ' + hlRoster.length + ' players' +
      (cycleOn ? ' · ' + (hlTeam + 1) + '/' + teams.length : '') + '</span></span>';
    cap.hidden = false;
  }
  function setTeam(k) {
    hlTeam = (k == null || k < 0 || k >= teams.length) ? -1 : k;
    hlRoster = hlTeam >= 0 ? teamRosterIdx(teams[hlTeam]) : [];
    hlRosterSet = null;
    if (hlRoster.length) {
      hlRosterSet = {};
      hlRoster.forEach(function (i) { hlRosterSet[i] = true; });
    }
    var sel = $('team-select');
    if (sel) sel.value = hlTeam < 0 ? '' : String(hlTeam);
    renderCaption();
    draw();
    var live = $('atlas-live');
    if (live && hlTeam >= 0) live.textContent = teams[hlTeam].name + ' highlighted, ' + hlRoster.length + ' players.';
  }
  function stopCycle() {
    cycleOn = false;
    if (cycleTimer) { clearInterval(cycleTimer); cycleTimer = null; }
    var btn = $('team-cycle');
    if (btn) btn.setAttribute('aria-pressed', 'false');
    renderCaption();
  }
  function initTeams() {
    var sel = $('team-select'), btn = $('team-cycle');
    if (!sel || !btn) return;
    fetch('/assets/team-rosters.json?v=6bb25898', { cache: 'force-cache' })
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) {
        teams = j.teams || [];
        teams.forEach(function (t, k) {
          var o = document.createElement('option');
          o.value = String(k); o.textContent = t.name;
          sel.appendChild(o);
        });
      })
      .catch(function () { /* select keeps its placeholder; map still works */ });
    sel.addEventListener('change', function () {
      stopCycle();
      setTeam(sel.value === '' ? -1 : +sel.value);
    });
    btn.addEventListener('click', function () {
      if (cycleOn) { stopCycle(); return; }
      if (!teams.length) return;
      cycleOn = true;
      btn.setAttribute('aria-pressed', 'true');
      setTeam(hlTeam >= 0 ? hlTeam : 0);
      cycleTimer = setInterval(function () {
        setTeam((hlTeam + 1) % teams.length);
      }, CYCLE_MS);
    });
  }

  // ---------- pointer ----------
  function pointer(e) {
    var r = canvas.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  }
  function showTip(i, x, y) {
    if (!tip) return;
    if (i < 0) { tip.hidden = true; return; }
    var p = P[i];
    tip.innerHTML = '<b>' + esc(p.n) + '</b><span class="num">' + esc(fmtSeason(p.s)) + '</span>';
    tip.hidden = false;
    var tx = Math.min(W - 12, Math.max(12, x)), ty = Math.max(40, y);
    tip.style.left = tx + 'px'; tip.style.top = ty + 'px';
  }
  canvas.addEventListener('pointermove', function (e) {
    if (!P.length) return;
    var m = pointer(e), i = nearestAt(m.x, m.y, 14);
    if (i !== hover) { hover = i; draw(); }
    canvas.style.cursor = i >= 0 ? 'pointer' : 'crosshair';
    showTip(i, m.x, m.y);
  });
  canvas.addEventListener('pointerleave', function () { hover = -1; showTip(-1); draw(); });
  canvas.addEventListener('click', function (e) {
    var m = pointer(e), i = nearestAt(m.x, m.y, 18);
    if (i >= 0) select(i);
  });

  document.addEventListener('click', function (e) {
    var tr = e.target.closest && e.target.closest('#atlas-peers-body tr[data-id]');
    if (tr) select(+tr.getAttribute('data-id'));
    if (e.target.closest && e.target.closest('[data-map="reset"]')) { filterArch = -1; initLegendReset(); stopCycle(); setTeam(-1); select(-1); }
    if (e.target.closest && e.target.closest('[data-map="share"]')) share(e.target.closest('[data-map="share"]'));
  });
  document.addEventListener('keydown', function (e) {
    var tr = e.target.closest && e.target.closest('#atlas-peers-body tr[data-id]');
    if (tr && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); select(+tr.getAttribute('data-id')); }
  });
  function initLegendReset() {
    document.querySelectorAll('#atlas-legend [data-arch]').forEach(function (el) { el.setAttribute('aria-pressed', 'false'); });
  }
  function share(btn) {
    var url = location.href;
    var done = function () { var t = btn.querySelector('span') || btn; var old = t.textContent; t.textContent = 'Link copied'; setTimeout(function () { t.textContent = old; }, 1800); };
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(url).then(done, function () {});
  }

  // G4/T4.4: the atlas "Copy link" is weak — offer the current view as an
  // image for social. Web Share with a file where allowed, PNG download else.
  function shareImage(btn) {
    var done = function (msg) { var old = btn.textContent; btn.textContent = msg; setTimeout(function () { btn.textContent = old; }, 1800); };
    var A = window.VHAtlas;
    if (!A || !A.exportImage) { done('Map not ready'); return; }
    A.exportImage().then(function (blob) {
      if (!blob) { done('Map not ready'); return; }
      var p = null;
      try { p = A.selectedPlayer ? A.selectedPlayer() : null; } catch (e) {}
      var title = (p ? p.n + ' ' + p.s : 'The atlas') + ' — Vector Hoops';
      var file = null;
      try { file = new File([blob], 'vector-hoops-atlas.png', { type: 'image/png' }); } catch (e) {}
      if (file && navigator.canShare && navigator.canShare({ files: [file] })) {
        try {
          navigator.share({ files: [file], title: title, text: title })
            .then(function () { done('Shared ✓'); }, function () { /* dismissed */ });
          return;
        } catch (e) { /* fall through to download */ }
      }
      try {
        var a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = 'vector-hoops-atlas.png';
        document.body.appendChild(a); a.click();
        setTimeout(function () { try { URL.revokeObjectURL(a.href); } catch (e) {} a.remove(); }, 4000);
        done('Image saved ✓');
      } catch (e) { done('Could not export'); }
    });
  }
  document.addEventListener('click', function (e) {
    var b = e.target && e.target.closest ? e.target.closest('#atlas-export') : null;
    if (b) shareImage(b);
  });

  // ---------- named concept axes ----------
  function axisMeta(ax) {
    if (ax.type === 'pca1' || ax.type === 'pca2') return PCA_AXES[ax.type];
    if (concepts && concepts.list[ax.k]) return concepts.list[ax.k];
    return { name: 'loading…', lo: '', hi: '' };
  }
  function axisName(ax) { return axisMeta(ax).name; }

  function axisValue(i, ax) {
    if (ax.type === 'pca1') return P[i].px;
    if (ax.type === 'pca2') return P[i].py;
    var k = ax.k, q = concepts.data[i * concepts.n + k];
    var s = (q > 127 ? q - 256 : q) / concepts.scale;
    var mm = concepts.minmax[concepts.list[k].id];
    var t = (s - mm[0]) / (mm[1] - mm[0]);
    return t < 0 ? 0 : t > 1 ? 1 : t;
  }

  function jitter(i) { // deterministic spread so the 1-D line stays readable
    return (((i * 2654435761) % 1000) / 1000 - 0.5) * 0.09;
  }

  function updateAxisLabels() {
    var m = axisMeta(view.x), my = axisMeta(view.y);
    var l = document.querySelector('.axis--l'), r = document.querySelector('.axis--r');
    if (l) l.textContent = m.lo || 'low';
    if (r) r.textContent = m.hi || 'high';
    // P1: the picker labels show the semantic axis name, never "X axis"/"Y axis".
    // PCA axes carry their loading direction (lo → hi); anything else shows its
    // concept name. Unlabeled stays unlabeled — no placeholders.
    var xn = document.getElementById('axis-x-name');
    if (xn) xn.textContent = m.name + (m.lo && m.hi ? ' → ' + m.hi : '');
    var yn = document.getElementById('axis-y-name');
    if (yn) yn.textContent = my.name + (my.lo && my.hi ? ' → ' + my.hi : '');
    var c = $('sky-canvas');
    if (c) {
      var ybit = view.mode === '1d'
        ? 'One-dimensional line view.'
        : 'Y axis: ' + axisName(view.y) + '.';
      c.setAttribute('aria-label', 'Scatter of 12,966 NBA player-seasons. ' +
        'X axis: ' + m.name + ', ' + m.lo + ' to ' + m.hi + '. ' + ybit +
        ' Use the search field to select a season.');
    }
  }

  function applyView() {
    for (var i = 0; i < P.length; i++) {
      P[i].x = axisValue(i, view.x);
      P[i].y = view.mode === '1d' ? 0.5 + jitter(i) : axisValue(i, view.y);
    }
    computeBounds(); buildGrid(); draw();
    updateAxisLabels(); renderReadout();
  }

  function decodeConcepts(j) {
    var bin = atob(j.data), n = j.concepts.length, arr = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    concepts = { list: j.concepts, minmax: j.minmax, data: arr, n: n, scale: j.scale || 25 };
  }

  function populateConceptOptions() {
    ['axis-x', 'axis-y'].forEach(function (id) {
      var sel = $(id);
      if (!sel || sel.getAttribute('data-concepts')) return;
      concepts.list.forEach(function (c, k) {
        var o = document.createElement('option');
        o.value = 'c' + k; o.textContent = c.name;
        sel.appendChild(o);
      });
      sel.setAttribute('data-concepts', '1');
    });
    var note = $('axes-note');
    if (note) note.textContent = 'Name both axes — every point re-plots. Concepts are weighted mixes of the 14 era-normalized stats; each formula ships in the data file.';
  }

  function ensureConcepts(cb) {
    if (concepts) { cb(true); return; }
    if (conceptsLoading) { conceptsQueued = cb; return; }
    conceptsLoading = true;
    var note = $('axes-note');
    if (note) note.textContent = 'Loading the concept axes…';
    fetch('/assets/atlas-concepts.json?v=8fe7a882', { cache: 'force-cache' })
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) {
        decodeConcepts(j); conceptsLoading = false; populateConceptOptions();
        cb(true);
        if (conceptsQueued) { var q = conceptsQueued; conceptsQueued = null; q(true); }
      })
      .catch(function () {
        conceptsLoading = false;
        if (note) note.textContent = 'The concept axes did not arrive. The PCA map still works — check your connection and try again.';
        cb(false);
      });
  }

  function onAxisChange(which, val) {
    var go = function () {
      view[which] = val.charAt(0) === 'c' ? { type: 'concept', k: +val.slice(1) } : { type: val };
      applyView();
    };
    if (val.charAt(0) === 'c') ensureConcepts(function (ok) { if (ok) go(); });
    else go();
  }

  function syncViewButtons() {
    var b2 = $('view-2d'), b1 = $('view-1d');
    if (b2) b2.setAttribute('aria-pressed', String(view.mode === '2d'));
    if (b1) b1.setAttribute('aria-pressed', String(view.mode === '1d'));
  }

  function setMode(m) {
    if (m === view.mode) return;
    view.mode = m;
    syncViewButtons();
    var ysel = $('axis-y');
    if (ysel) ysel.disabled = (m === '1d');
    applyView();
    var live = $('atlas-live');
    if (live) live.textContent = m === '1d'
      ? 'One-dimensional line view: every season on one named axis.'
      : 'Two-dimensional map view.';
  }

  function initAxes() {
    var sx = $('axis-x'), sy = $('axis-y');
    if (!sx || !sy) return;
    // Mobile-first: the 1-D line is the default on small screens.
    if (window.matchMedia && window.matchMedia('(max-width: 560px)').matches) view.mode = '1d';
    syncViewButtons();
    sy.disabled = (view.mode === '1d');
    sx.addEventListener('change', function () { onAxisChange('x', sx.value); });
    sy.addEventListener('change', function () { onAxisChange('y', sy.value); });
    var b2 = $('view-2d'), b1 = $('view-1d');
    if (b2) b2.addEventListener('click', function () { setMode('2d'); });
    if (b1) b1.addEventListener('click', function () { setMode('1d'); });
    if (view.mode === '1d') applyView();
    else updateAxisLabels();
  }

  // ---------- boot ----------
  function fail(msg) {
    // Every failure becomes the labeled still, never a silent dead map.
    showStill(msg);
  }

  readColors();
  resize();
  window.addEventListener('resize', function () { clearTimeout(resize._t); resize._t = setTimeout(resize, 120); });
  if (window.matchMedia) {
    var mq = window.matchMedia('(prefers-color-scheme: light)');
    if (mq.addEventListener) mq.addEventListener('change', function () { readColors(); draw(); });
  }

  // Phase 2 (lazy): the canvas, legend, teams, and opening selection boot
  // when the map scrolls near (G2/T2.2) — below the hero, so unscrolled
  // visitors never pay for the canvas.
  var canvasBooted = false;
  function startCanvasWatchdog() {
    // 2s canvas watchdog (panel v4, Tier 2 item 14): if the atlas is not
    // interactive within 2 seconds of its boot, say so with the labeled still.
    interactiveTimer = setTimeout(function () {
      showStill('The live map did not start within 2 seconds on this connection.');
    }, 2000);
  }
  function bootCanvas(id) {
    if (canvasBooted) return;
    canvasBooted = true;
    startCanvasWatchdog();
    // Uncertainty grammar (Part 2 panel: Hullman): load twin bands once; the
    // peers table shows band labels, and re-renders when the bands arrive.
    if (window.VHTwinBands) {
      window.VHTwinBands.load().then(function (b) {
        twinBands = b;
        if (selected >= 0) renderReadout();
      });
    }
    initLegend(); initTeams();
    opening();
    markInteractive();
    select(id, { noUrl: true });
    // Prefetch the peer list on first hover/touch/keyboard intent instead
    // of on idle: visitors who never engage the map never pay for it.
    ['pointerover', 'pointerdown', 'touchstart', 'focusin'].forEach(function (ev) {
      document.addEventListener(ev, function () { ensurePeers(); }, { once: true, passive: true });
    });
    // P0-2: no engagement needed either — fetch the peer list the first time
    // the peer table scrolls into view, so the skeleton state resolves on
    // its own for visitors who only ever scroll. (VHPeers.load is idempotent:
    // the engagement prefetch above cannot double-fetch.)
    try {
      var readoutEl = document.querySelector('#atlas .readout');
      if (readoutEl && 'IntersectionObserver' in window) {
        var peerIO = new IntersectionObserver(function (entries) {
          if (entries.some(function (e) { return e.isIntersecting; })) {
            peerIO.disconnect();
            ensurePeers();
          }
        });
        peerIO.observe(readoutEl);
      }
    } catch (e) { /* IO unsupported: engagement prefetch still applies */ }
  }
  function scheduleCanvasBoot(id) {
    try {
      var wrap = document.getElementById('map-wrap');
      if (wrap && 'IntersectionObserver' in window) {
        var io = new IntersectionObserver(function (entries) {
          if (entries.some(function (e) { return e.isIntersecting; })) {
            io.disconnect();
            bootCanvas(id);
          }
        }, { rootMargin: '600px' });
        io.observe(wrap);
        return;
      }
    } catch (e) { /* fall through to immediate boot */ }
    bootCanvas(id);
  }

  fetch(DATA_URL, { cache: 'force-cache' })
    .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
    .then(function (j) {
      P = j.players || [];
      if (!P.length) throw new Error('no rows');
      for (var pi = 0; pi < P.length; pi++) { P[pi].px = P[pi].x; P[pi].py = P[pi].y; }
      computeBounds(); buildGrid();
      var count = $('atlas-count'); if (count) count.textContent = P.length.toLocaleString('en-US');
      // Phase 1 (eager): the hero search, the name index, and the axis
      // pickers work without scrolling — the data file is needed for all.
      initSearch(); buildNameIndex(); initAxes();
      try {
        (window.__vhAtlasReady || []).forEach(function (cb) { try { cb(); } catch (e) {} });
        window.__vhAtlasReady = [];
      } catch (e) {}
      var id = -1;
      try { var q = new URL(location.href).searchParams.get('id'); if (q != null && /^\d+$/.test(q)) id = +q; } catch (e) {}
      if (id < 0) { for (var i = 0; i < P.length; i++) if (P[i].n === FEATURED.n && P[i].s === FEATURED.s) { id = i; break; } }
      scheduleCanvasBoot(id);
    })
    .catch(function (err) { fail('The season file did not arrive (' + err.message + '). Check your connection and try again.'); });

  // ---- Career Trails integration (additive): selection + projection API ----
  window.VHAtlas = {
    project: function (x, y) { return { x: sx(x), y: sy(y) }; },
    dims: function () { return { W: W, H: H, DPR: DPR }; },
    selectedPlayer: function () { return selected >= 0 ? P[selected] : null; },
    size: function () { return P ? P.length : 0; },
    select: function (i) { select(i); },
    setCap: function (c) { window.__vhAtlasCap = c; draw(); },
    onSelect: function (cb) { (window.__vhAtlasSelect = window.__vhAtlasSelect || []).push(cb); },
    onReady: function (cb) {
      // Fires when the season file lands (phase 1, eager). Late subscribers
      // get an immediate call if data is already in.
      if (P && P.length) { try { cb(); } catch (e) {} return; }
      (window.__vhAtlasReady = window.__vhAtlasReady || []).push(cb);
    },
    exportImage: function () {
      // G4/T4.4: shareable atlas image, twins highlight baked in. Re-draw,
      // then capture: the selected season's rings + peer hairlines.
      return new Promise(function (resolve) {
        if (!P || !P.length) { resolve(null); return; }
        try { draw(); } catch (e) {}
        try {
          canvas.toBlob(function (b) { resolve(b); }, 'image/png');
        } catch (e) { resolve(null); }
      });
    },
    highlightTeam: function (abbr) {
      stopCycle();
      for (var k = 0; k < teams.length; k++) {
        if (teams[k].abbr === abbr) { setTeam(k); return true; }
      }
      setTeam(-1);
      return false;
    }
  };
})();
