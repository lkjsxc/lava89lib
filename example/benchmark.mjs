// Run against the installed package, never a workspace import or a public relay.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { cpus, platform, arch, release, totalmem } from 'node:os';
import { fileURLToPath } from 'node:url';
import { schnorr } from '@noble/curves/secp256k1.js';
import { chromium } from 'playwright';
import { WebSocketServer } from 'ws';

const warmup = 2, runs = 21, count = 128;
const hash = data => createHash('sha256').update(data).digest();
const hex = bytes => Buffer.from(bytes).toString('hex');
const read = file => readFileSync(new URL(file, import.meta.url));
const git = (...args) => execFileSync('git', args, {
  cwd: fileURLToPath(new URL('..', import.meta.url)), encoding: 'utf8',
}).trim();
const manifest = JSON.parse(read('node_modules/lava89lib/package.json'));
const descriptor = JSON.parse(read('../releases/' + manifest.version + '.json'));
const gitlink = git('rev-parse', 'HEAD:source');
assert.equal(gitlink, descriptor.commit);
const assets = new Map(['index.js', 'worker.js', 'lava89_engine.js', 'lava89_engine_bg.wasm']
  .map(name => ['/' + name, read('node_modules/lava89lib/' + name)]));

const archive = fileURLToPath(new URL('../dist/' + descriptor.tarball, import.meta.url));
assert.equal(hex(hash(readFileSync(archive))), descriptor.sha256, 'release archive differs');
for (const [name, asset] of assets) {
  const packed = execFileSync('tar', ['-xOzf', archive, 'package' + name], { maxBuffer: 8 << 20 });
  assert.ok(packed.equals(asset), 'installed asset differs: ' + name);
}

// Deliberately public, deterministic fixture inputs. Never use for an account.
function note(i) {
  const key = hash('loopback fixture author ' + (i % 8));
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
  const [type, sub] = JSON.parse(raw);
  if (type !== 'REQ') return;
  requests++;
  for (const event of frames) socket.send(JSON.stringify(['EVENT', sub, event]));
  socket.send(JSON.stringify(['EOSE', sub]));
}));

async function sample(origin) {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(origin);
    const start = requests;
    const result = await page.evaluate(async count => {
      const { createClient } = await import('/index.js');
      const begin = performance.now();
      const client = createClient({ relays: ['ws://' + location.host + '/'] });
      const batch = () => new Promise((resolve, reject) => {
        const ids = [];
        const timer = setTimeout(() => reject(Error('missing EOSE')), 10000);
        const start = performance.now();
        const sub = client.subscribe({ kinds: [1], '#t': ['bench'], limit: count + 2 }, {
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
        return { ready, first: await batch(), repeat: await batch() };
      } finally {
        await client.close();
      }
    }, count);
    assert.deepEqual(errors, []);
    assert.equal(requests - start, 2);
    for (const { ids, ms } of [result.first, result.repeat]) {
      assert.deepEqual(ids.sort(), expected);
      assert.ok(ms > 0);
    }
    return { chromium: browser.version(), readyMs: result.ready, firstMs: result.first.ms,
      verifiedPerSecond: 1000 * count / result.first.ms, repeatMs: result.repeat.ms };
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
  for (const key of ['readyMs', 'firstMs', 'verifiedPerSecond', 'repeatMs']) {
    const sorted = samples.map(s => s[key]).sort((a, b) => a - b);
    summary[key] = { median: sorted[Math.floor(runs / 2)], p95: sorted[Math.ceil(0.95 * runs) - 1] };
  }
  console.log(JSON.stringify({
    commit: git('rev-parse', 'HEAD'), dirty: Boolean(git('status', '--porcelain')),
    source: gitlink, version: manifest.version, archiveSha256: descriptor.sha256,
    wasmSha256: hex(hash(assets.get('/lava89_engine_bg.wasm'))),
    node: process.version, chromium: samples[0].chromium, os: [platform(), release(), arch()],
    cpu: cpus()[0].model, logicalCpus: cpus().length, ramBytes: totalmem(),
    corpusSha256: corpus, frames: frames.length, uniqueMatching: count, warmup, runs, samples, summary,
    expected: warmup + runs, completed, results: samples.length, status: 'complete',
  }, null, 2));
} catch (error) {
  console.error(JSON.stringify({ expected: warmup + runs, completed, results: samples.length,
    status: 'failed', reason: error.message }));
  process.exitCode = 1;
} finally {
  for (const client of relay.clients) client.terminate();
  relay.close();
  server.close();
}
