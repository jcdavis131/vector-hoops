/* Court Replay tactical layer (reel-inspired: Pitch Replay -> hoops).
   Real: shot spots, scores, possession, assists from play-by-play up to the
   scrubbed event. Not claimed: pass counts / tracked speeds — no public
   feed has them; the other nine players stay modeled (see provenance). */
(function () {
  'use strict';
  var cv = document.getElementById('rpHeat'), statsEl = document.getElementById('rpTacStats');
  if (!cv || !statsEl) return;
  var ctx = cv.getContext('2d'), teamFilter = -1, last = null;
  function elapsed(e) { var s = 0; for (var q = 1; q < e[0]; q++) s += q <= 4 ? 720 : 300; return s + (e[0] <= 4 ? 720 : 300) - e[1]; }
  function compute(G, upto) {
    var ev = G.events, possT = [0, 0], ast = [0, 0], fgm = [0, 0], fga = [0, 0], shots = [];
    for (var i = 0; i <= upto && i < ev.length; i++) {
      var e = ev[i], ty = G.types[e[2]];
      if (i > 0 && ev[i - 1][12] >= 0) possT[ev[i - 1][12]] += Math.max(0, elapsed(e) - elapsed(ev[i - 1]));
      if ((ty === '2pt' || ty === '3pt') && e[4] >= 0) {
        fga[e[4]]++; if (e[10] === 1) { fgm[e[4]]++; if (/ AST\)/.test(e[11] || '')) ast[e[4]]++; }
        if (e[6] != null) shots.push(e);
      }
    }
    return { possT: possT, ast: ast, fgm: fgm, fga: fga, shots: shots };
  }
  function drawHeat(G, shots) {
    var W = cv.width, H = cv.height, sx = W / 94, sy = H / 50;
    ctx.fillStyle = '#c89b62'; ctx.fillRect(0, 0, W, H);
    ctx.strokeStyle = 'rgba(60,35,15,.65)'; ctx.lineWidth = 2;
    ctx.strokeRect(4, 4, W - 8, H - 8);
    ctx.beginPath(); ctx.moveTo(W / 2, 4); ctx.lineTo(W / 2, H - 4); ctx.stroke();
    ctx.beginPath(); ctx.arc(W / 2, H / 2, 6 * sx, 0, 7); ctx.stroke();
    [5.25, 88.75].forEach(function (hx) {
      ctx.beginPath(); ctx.arc(hx * sx, H / 2, 1.2 * sx, 0, 7); ctx.stroke();
      ctx.strokeRect(hx < 47 ? 4 : W - 19 * sx, H / 2 - 8 * sy, 19 * sx, 16 * sy);
      ctx.beginPath(); ctx.arc(hx * sx, H / 2, 23.75 * sx, hx < 47 ? -1.25 : Math.PI - 1.25, hx < 47 ? 1.25 : Math.PI + 1.25); ctx.stroke();
    });
    shots.forEach(function (e) {
      if (teamFilter >= 0 && e[4] !== teamFilter) return;
      var g = ctx.createRadialGradient(e[6] * sx, e[7] * sy, 0, e[6] * sx, e[7] * sy, 16);
      var col = e[10] === 1 ? '255,190,60' : '90,160,255';
      g.addColorStop(0, 'rgba(' + col + ',.55)'); g.addColorStop(1, 'rgba(' + col + ',0)');
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(e[6] * sx, e[7] * sy, 16, 0, 7); ctx.fill();
    });
  }
  function render(G, upto) {
    if (!G || !G.teams) return;
    var c = compute(G, upto), tot = c.possT[0] + c.possT[1] || 1;
    drawHeat(G, c.shots);
    statsEl.innerHTML = G.teams.map(function (t, k) {
      var pct = Math.round(c.possT[k] / tot * 100);
      var astPct = c.fgm[k] ? Math.round(c.ast[k] / c.fgm[k] * 100) : 0;
      return '<div class="rp-tac-team"><b><span class="sw" style="background:' + t.c + '"></span>' + t.tri + '</b>' +
        '<span>Possession ' + pct + '%</span><span>Assisted baskets ' + c.ast[k] + '/' + c.fgm[k] + ' (' + astPct + '%)</span>' +
        '<span>Shots ' + c.fgm[k] + '/' + c.fga[k] + '</span></div>';
    }).join('');
    var note = document.getElementById('rpTacNote');
    if (note) note.textContent = 'Through this play · ' + c.shots.length + ' real shot spots (gold = made, blue = missed). Pass counts and tracked speeds need tracking data no public feed provides — not faked here.';
  }
  document.querySelectorAll('[data-tac-team]').forEach(function (b) {
    b.addEventListener('click', function () {
      teamFilter = +b.dataset.tacTeam;
      document.querySelectorAll('[data-tac-team]').forEach(function (x) { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); });
      if (last) render(last[0], last[1]);
    });
  });
  var tries = 0;
  function hook() {
    if (!window.PixelReplay) { if (++tries < 25) setTimeout(hook, 200); return; }
    window.PixelReplay.onEvent = function (i, G) { last = [G, i]; render(G, i); };
    if (window.PixelReplay.game && window.PixelReplay.game()) render(window.PixelReplay.game(), 0);
  }
  hook();
  window.CourtReplayTactical = { compute: compute };
})();
