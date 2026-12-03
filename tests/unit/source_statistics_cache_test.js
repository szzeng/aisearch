const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {webcrypto} = require('node:crypto');
const {TextEncoder} = require('node:util');
let raw = null, disabled = false, quota = false;
const store = {
  getItem() { if (disabled) throw Error('disabled'); return raw; },
  setItem(_key, value) { if (disabled || (quota && value.length > 350)) throw Error('quota'); raw = value; }
};
const context = {window: {localStorage: store, crypto: webcrypto}, TextEncoder, Uint8Array};
vm.createContext(context);
vm.runInContext(fs.readFileSync('src/photo_search/web/source-statistics-cache.js', 'utf8'), context);
const cache = context.window.SourceStatisticsCache;
(async () => {
  const fp = await cache.fingerprint('D:\\photos');
  assert.equal(fp.length, 64);
  assert.equal(await cache.fingerprint('D:\\photos'), fp);
  assert.notEqual(await cache.fingerprint('D:\\other'), fp);
  const item = {source_id: 1, root_fingerprint: fp, fetched_at: '2026-12-03T00:00:00Z',
    counts: {assets: 2, locations_present: 2, locations_missing: 0, private: 7},
    detail_rows: [['扫描', '2']], root_path: 'D:\\photos', token: 'secret', progress: {token: 'secret'}};
  assert.equal(cache.write([item]), true);
  assert.equal(cache.read().length, 1);
  assert.equal(raw.includes('secret'), false);
  assert.equal(raw.includes('D:\\\\photos'), false);
  assert.equal(raw.includes('private'), false);
  raw = '{broken'; assert.equal(cache.read().length, 0); assert.equal(cache.write([item]), true);
  raw = JSON.stringify({cache_version:1,snapshots:[null,{},item]}); assert.equal(cache.read().length,1);
  raw = JSON.stringify({cache_version: 99, snapshots: []});
  assert.equal(cache.write([item]), false); assert.equal(JSON.parse(raw).cache_version, 99);
  disabled = true; assert.equal(cache.read().length, 0); assert.equal(cache.write([item]), false);
  disabled = false; raw = null; quota = true;
  assert.equal(cache.write([item, {...item, source_id: 2, fetched_at: '2026-12-02T00:00:00Z'}]), true);
  assert.equal(cache.read().length, 1); assert.equal(cache.read()[0].source_id, '1');
  context.window.crypto = null; assert.equal(await cache.fingerprint('D:\\photos'), null);
})().catch(error => { console.error(error); process.exitCode = 1; });
