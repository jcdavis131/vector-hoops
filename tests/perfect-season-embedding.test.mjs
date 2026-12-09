// Perfect Season embedding regression (wave 5): the served public/ tree must
// carry the twin-distance embedding byte-identical to root assets/, failure
// must be loud, and the header must not duplicate the Daily board label.
//   node --test tests/perfect-season-embedding.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const sha = (p) => crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex');

test('served embedding exists and is byte-identical to root asset', () => {
  const rootAsset = path.join(ROOT, 'assets', 'mtnn_embeddings.f32');
  const served = path.join(ROOT, 'public', 'assets', 'mtnn_embeddings.f32');
  assert.ok(fs.existsSync(served), 'public/assets/mtnn_embeddings.f32 missing — /assets/mtnn_embeddings.f32 would 404');
  assert.equal(fs.statSync(served).size, 12966 * 64 * 4);
  assert.equal(sha(served), sha(rootAsset));
});

test('embedding failure is loud, not swallowed', () => {
  const js = fs.readFileSync(path.join(ROOT, 'assets', 'perfect-season.js'), 'utf8');
  assert.match(js, /console\.error\('Perfect Season: twin-distance embedding failed/);
  assert.match(js, /Twin distance unavailable/);
  assert.match(js, /ps-embedding-pill/);
});

test('header: no duplicate Daily board, date pill is filled', () => {
  const html = fs.readFileSync(path.join(ROOT, 'perfect-season.html'), 'utf8');
  assert.equal((html.match(/>Daily board</g) || []).length, 1);
  assert.doesNotMatch(html, /ps-board-pill/);
  assert.match(html, /id="ps-date-pill"/);
  const js = fs.readFileSync(path.join(ROOT, 'assets', 'perfect-season.js'), 'utf8');
  assert.match(js, /ps-date-pill'\)[^\n]*dayKey\(\)/);
});

test('root/public mirrors identical for Perfect Season surface', () => {
  for (const [a, b] of [
    ['perfect-season.html', 'public/perfect-season.html'],
    ['assets/perfect-season.js', 'public/assets/perfect-season.js'],
  ]) {
    assert.equal(sha(path.join(ROOT, a)), sha(path.join(ROOT, b)), `${a} != ${b}`);
  }
});
