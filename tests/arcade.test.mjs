// Arcade cabinets: seeded deals are reproducible, grades reward real
// drafting decisions, and ESPN parsers fail honest on unknown shapes.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const here = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const core = require(path.join(here, '..', 'assets', 'arcade-core.js'));
const pool = JSON.parse(readFileSync(path.join(here, '..', 'assets', 'arcade_pool.json'), 'utf8'));

test('pool: current NBA default is real, labeled, every position deep', () => {
  assert.ok(pool.current.players.length > 400);
  assert.match(pool.current.label, /2026-27 rosters/);
  assert.equal(pool.current.roster_as_of, '2026-09-29');
  const by = core.byPosition(pool.current.players);
  for (const pos of core.POSITIONS) assert.ok(by[pos].length >= 50, pos);
  for (const p of pool.current.players) {
    assert.equal(p.v.length, 14);
    assert.ok(p.s >= '2022-23' && p.s <= '2025-26', p.n + ' ' + p.s);
  }
});

test('deal: same seed deals the same draft, 3 choices x 5 positions, no repeats', () => {
  const a = core.deal(pool.current.players, 'daily-2026-12-15');
  const b = core.deal(pool.current.players, 'daily-2026-12-15');
  assert.deepEqual(a, b);
  assert.deepEqual(a.map(r => r.position), core.POSITIONS);
  const names = a.flatMap(r => r.choices.map(p => p.n));
  assert.equal(names.length, 15);
  assert.equal(new Set(names).size, 15);
  const c = core.deal(pool.current.players, 'daily-2026-12-16');
  assert.notDeepEqual(a, c);
});

test('grade: bounded, lettered, and greedy drafting beats random over 1000 drafts', () => {
  const rand = core.rng('test-sim');
  const mean = strategy => {
    let total = 0;
    for (let i = 0; i < 1000; i++) {
      const team = core.deal(pool.current.players, 'sim-' + i).map(r =>
        strategy === 'random'
          ? r.choices[Math.floor(rand() * 3)]
          : r.choices.reduce((x, y) => (y.v[13] + 0.5 * y.v[0] > x.v[13] + 0.5 * x.v[0] ? y : x)));
      const g = core.grade(team);
      assert.ok(g.score >= 0 && g.score <= 100);
      assert.ok(g.wins >= 12 && g.wins <= 72);
      assert.match(g.letter, /^[SABCDF]$/);
      assert.equal(g.skills.length, 6);
      total += g.score;
    }
    return total / 1000;
  };
  const random = mean('random');
  const greedy = mean('greedy');
  assert.ok(greedy > random + 5, `greedy ${greedy} vs random ${random}`);
});

test('cosine: identical styles are 1, opposite are -1', () => {
  assert.ok(Math.abs(core.cosine([1, 2], [1, 2]) - 1) < 1e-9);
  assert.ok(Math.abs(core.cosine([1, 0], [-1, 0]) + 1) < 1e-9);
  assert.equal(core.cosine([0, 0], [1, 1]), 0);
});

test('parseStandings: reads ESPN shape, sorts by win pct, drops junk', () => {
  const payload = { children: [{ name: 'Eastern Conference', standings: { entries: [
    { team: { abbreviation: 'BOS', displayName: 'Boston Celtics' },
      stats: [{ name: 'wins', value: 18 }, { name: 'losses', value: 8 },
              { name: 'winPercent', value: 0.692 }] },
    { team: { abbreviation: 'XXX' }, stats: [] },
  ] } }, { name: 'Western Conference', standings: { entries: [
    { team: { abbreviation: 'SAS', displayName: 'San Antonio Spurs' },
      stats: [{ name: 'wins', value: 21 }, { name: 'losses', value: 5 },
              { name: 'winPercent', value: 0.808 }] },
  ] } }] };
  const rows = core.parseStandings(payload);
  assert.deepEqual(rows.map(r => r.abbr), ['SAS', 'BOS']);
  assert.deepEqual(core.parseStandings(null), []);
  assert.deepEqual(core.parseStandings({ children: 'nope' }), []);
});

test('parseLeaders: reads byathlete shape, indexes resolved by name', () => {
  // ESPN common/v3 statistics/byathlete sorted desc: athletes[0] leads,
  // value at categories[i].totals[j] joined by categories[].names.
  const payload = {
    categories: [
      { name: 'general', names: ['gamesPlayed', 'avgRebounds'] },
      { name: 'offensive', names: ['avgAssists', 'avgPoints'] },
    ],
    athletes: [{ athlete: { displayName: 'A Player' }, categories: [
      { totals: [25, 13.2] }, { totals: [8.9, 35.9] }] }],
  };
  assert.deepEqual(core.parseLeaders(payload, 'offensive', 'avgPoints', 'PPG'),
    [{ category: 'PPG', name: 'A Player', value: '35.9' }]);
  assert.deepEqual(core.parseLeaders(payload, 'general', 'avgRebounds', 'RPG'),
    [{ category: 'RPG', name: 'A Player', value: '13.2' }]);
  assert.deepEqual(core.parseLeaders(payload, 'offensive', 'avgBlocks', 'BPG'), []);
  assert.deepEqual(core.parseLeaders(payload, 'defensive', 'avgPoints', 'PPG'), []);
  assert.deepEqual(core.parseLeaders({}, 'offensive', 'avgPoints', 'PPG'), []);
  assert.deepEqual(core.parseLeaders(null, 'offensive', 'avgPoints', 'PPG'), []);
});
