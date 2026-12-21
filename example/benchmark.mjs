// Run against the installed package, never a workspace import or a public relay.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { cpus, platform, arch, release, totalmem } from 'node:os';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';
import { parseArgs } from 'node:util';
import { schnorr } from '@noble/curves/secp256k1.js';
import { chromium } from 'playwright';
import { WebSocketServer } from 'ws';
import { workerHeap } from './worker-heap.mjs';

const warmup = 2, runs = 21, count = 128;
const hash = data => createHash('sha256').update(data).digest();
const hex = bytes => Buffer.from(bytes).toString('hex');
const read = file => readFileSync(new URL(file, import.meta.url));
const git = (...args) => execFileSync('git', args, {
  cwd: fileURLToPath(new URL('..', import.meta.url)), encoding: 'utf8',
}).trim();
const manifest = JSON.parse(read('node_modules/lava89lib/package.json'));
// Unreleased builds must explicitly identify their clean upstream checkout.
const { values } = parseArgs({ options: {
  candidate: { type: 'string' }, deterministic: { type: 'boolean' },
} });
const candidate = values.candidate && resolve(values.candidate);
const source = candidate ? git('-C', candidate, 'rev-parse', 'HEAD') : git('rev-parse', 'HEAD:source');
const descriptor = candidate ? { tarball: 'lava89lib-' + manifest.version + '.tgz' }
  : JSON.parse(read('../releases/' + manifest.version + '.json'));
if (candidate) assert.equal(git('-C', candidate, 'status', '--porcelain'), '');
else assert.equal(source, descriptor.commit);
const assets = new Map(['index.js', 'worker.js', 'lava89_engine.js', 'lava89_engine_bg.wasm']
  .map(name => ['/' + name, read('node_modules/lava89lib/' + name)]));

const archive = fileURLToPath(new URL('../dist/' + descriptor.tarball, import.meta.url));
const archiveSha256 = hex(hash(readFileSync(archive)));
if (!candidate) assert.equal(archiveSha256, descriptor.sha256, 'release archive differs');
for (const [name, asset] of assets) {
  if (candidate) assert.ok(readFileSync(candidate + '/lib/dist' + name).equals(asset), 'candidate differs: ' + name);
  const packed = execFileSync('tar', ['-xOzf', archive, 'package' + name], { maxBuffer: 8 << 20 });
  assert.ok(packed.equals(asset), 'installed asset differs: ' + name);
}

// Deliberately public, deterministic fixture inputs. Never use for an account.
function note(i, disjoint = false) {
  const key = hash(disjoint ? 'disjoint fixture ' + i : 'loopback fixture author ' + (i % 8));
  const pubkey = hex(schnorr.getPublicKey(key));
  const created_at = 1700000000 + i, kind = 1;
  const tags = [['t', i > count ? 'other' : 'bench']], content = 'fixture ' + i;
  const id = hash(JSON.stringify([0, pubkey, created_at, kind, tags, content]));
  const sig = schnorr.sign(id, key, new Uint8Array(32));
  return { id: hex(id), pubkey, created_at, kind, tags, content, sig: hex(sig) };
}
const events = Array.from({ length: count }, (_, i) => note(i));
const rejected = { ...note(count), sig: '0'.repeat(128) };
const frames = [rejected, note(count + 1), ...events, ...events.slice(0, 16)];
const corpus = hex(hash(JSON.stringify(frames)));
assert.equal(corpus, 'c6cf1fbff279de14c60c4bb5eed28257c2d59ce268def0357c6d67d26e853cd3');
const disjoint = Array.from({ length: count }, (_, i) => note(i, true));
const authors = disjoint.map(e => e.pubkey);
assert.equal(new Set([...authors, ...events.map(e => e.pubkey)]).size, count + 8);
const disjointCorpus = hex(hash(JSON.stringify(disjoint)));
assert.equal(disjointCorpus, '78fdc65475b0f1a81f4b54b4e5971477ca93077cbc3165d045dfed5b848bb070');
const expected = events.map(e => e.id).sort();
const server = createServer((req, res) => {
  const asset = assets.get(req.url);
  if (!asset && req.url !== '/') return res.writeHead(404).end();
  const type = req.url === '/' ? 'text/html' :
    req.url.endsWith('.wasm') ? 'application/wasm' : 'text/javascript';
  res.writeHead(200, { 'Content-Type': type, 'Cache-Control': 'no-store' });
  res.end(asset ?? '<!doctype html>');
});
const relay = new WebSocketServer({ server });
let requests = 0;
relay.on('connection', socket => socket.on('message', raw => {
  const [type, sub, filter] = JSON.parse(raw);
  if (type !== 'REQ') return;
  requests++;
  const batch = filter.authors ? disjoint : frames;
  for (const event of batch) socket.send(JSON.stringify(['EVENT', sub, event]));
  socket.send(JSON.stringify(['EOSE', sub]));
}));

async function sample(origin) {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.exposeFunction('sampleHeap', () => workerHeap(browser, origin));
    await page.goto(origin);
    const start = requests;
    const result = await page.evaluate(async ({ count, authors }) => {
      const { createClient } = await import('/index.js');
      const begin = performance.now();
      const relays = ['ws://' + location.host + '/'];
      let client = createClient({ relays });
      const batch = (filter = {}) => new Promise((resolve, reject) => {
        const ids = [];
        const timer = setTimeout(() => reject(Error('missing EOSE')), 10000);
        const start = performance.now();
        const sub = client.subscribe({ kinds: [1], '#t': ['bench'], limit: count + 2, ...filter }, {
          onEvent: event => ids.push(event.id),
          onError: reject,
          onEose() {
            const ms = performance.now() - start;
            clearTimeout(timer);
            sub.close();
            resolve({ ids, ms });
          },
        });
        sub.ready.catch(reject);
      });
      try {
        await Promise.race([client.ready, new Promise((_, reject) =>
          setTimeout(() => reject(Error('client startup timed out')), 10000))]);
        const ready = performance.now() - begin;
        const first = await batch(), repeat = await batch();
        const separate = await batch({ authors });
        const memory = await sampleHeap();
        await client.close();
        const storage = { namespace: 'loopback' };
        client = createClient({ relays, storage });
        const stored = await batch();
        await client.close();
        client = createClient({ relays: [], storage });
        const reopen = await batch();
        return { ready, first, repeat, separate, memory, stored, reopen };
      } finally {
        await client.close();
      }
    }, { count, authors });
    assert.deepEqual(errors, []);
    assert.equal(requests - start, 4);
    assert.deepEqual(result.separate.ids.sort(), disjoint.map(e => e.id).sort());
    for (const { ids, ms } of [result.first, result.repeat, result.stored, result.reopen]) {
      assert.deepEqual(ids.sort(), expected);
      assert.ok(ms > 0);
    }
    return { chromium: browser.version(), readyMs: result.ready, firstMs: result.first.ms,
      verifiedPerSecond: 1000 * count / result.first.ms, repeatMs: result.repeat.ms,
      disjointMs: result.separate.ms, storageMs: result.stored.ms, reopenMs: result.reopen.ms, ...result.memory };
  } finally {
    await browser.close();
  }
}
const samples = [];
let completed = 0;
try {
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  for (; completed < warmup + runs; completed++) {
    const result = await sample('http://127.0.0.1:' + server.address().port);
    if (completed >= warmup) samples.push(result);
  }
  const summary = {};
  for (const key of ['readyMs', 'firstMs', 'verifiedPerSecond', 'repeatMs',
    'disjointMs', 'storageMs', 'reopenMs', 'workerHeapBytes', 'workerBackingBytes']) {
    const sorted = samples.map(s => s[key]).sort((a, b) => a - b);
    summary[key] = { median: sorted[Math.floor(runs / 2)], p95: sorted[Math.ceil(0.95 * runs) - 1] };
  }
  const receipt = {
    commit: git('rev-parse', 'HEAD'), dirty: Boolean(git('status', '--porcelain')),
    source, candidate: Boolean(candidate), version: manifest.version, archiveSha256,
    wasmSha256: hex(hash(assets.get('/lava89_engine_bg.wasm'))),
    checks: { first: count, repeat: count, disjoint: count, stored: count, offlineReopen: count,
      relayRequests: requests, workerMemorySamples: completed },
    disjointSha256: disjointCorpus, disjointAuthors: authors.length,
    corpusSha256: corpus, frames: frames.length, uniqueMatching: count, warmup, runs,
    expected: warmup + runs, completed, results: samples.length, status: 'complete',
  };
  if (!values.deterministic) Object.assign(receipt, {
    node: process.version, chromium: samples[0].chromium, os: [platform(), release(), arch()],
    cpu: cpus()[0].model, logicalCpus: cpus().length, ramBytes: totalmem(), samples, summary,
  });
  console.log(JSON.stringify(receipt, null, 2));
} catch (error) {
  console.error(JSON.stringify({ expected: warmup + runs, completed, results: samples.length,
    status: 'failed', reason: error.message }));
  process.exitCode = 1;
} finally {
  for (const client of relay.clients) client.terminate();
  relay.close();
  server.close();
}
