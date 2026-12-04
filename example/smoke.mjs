import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { schnorr } from '@noble/curves/secp256k1.js';
import { chromium } from 'playwright';
import { preview } from 'vite';
import { WebSocketServer } from 'ws';

const key = schnorr.keygen();
const pubkey = Buffer.from(key.publicKey).toString('hex');
const created_at = Math.floor(Date.now() / 1000);
const content = 'Hello from the local smoke relay';
const id = createHash('sha256').update(JSON.stringify([0, pubkey, created_at, 1, [], content])).digest('hex');
const event = { id, pubkey, created_at, kind: 1, tags: [], content,
  sig: Buffer.from(schnorr.sign(Buffer.from(id, 'hex'), key.secretKey)).toString('hex') };

const relay = new WebSocketServer({ host: '127.0.0.1', port: 0 });
await new Promise((resolve, reject) => {
  relay.once('listening', resolve);
  relay.once('error', reject);
});
let requests = 0;
relay.on('connection', socket => socket.on('message', raw => {
  const [type, subscription, ...filters] = JSON.parse(raw);
  if (type !== 'REQ') return;
  if (!filters.some(filter => filter.kinds?.includes(1))) return;
  requests++;
  socket.send(JSON.stringify(['EVENT', subscription, { ...event, content: 'Tampered' }]));
  socket.send(JSON.stringify(['EVENT', subscription, event]));
  socket.send(JSON.stringify(['EOSE', subscription]));
}));

let served, browser;
try {
  served = await preview({ preview: { host: '127.0.0.1', port: 0 } });
  browser = await chromium.launch();
  const page = await browser.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(String(error)));
  await page.goto('http://127.0.0.1:' + served.httpServer.address().port);
  await page.getByLabel('Relay URL').fill('ws://127.0.0.1:' + relay.address().port + '/');
  await page.getByRole('button', { name: 'Read' }).click();
  await page.waitForFunction(() => document.querySelector('#reader button').disabled === false);
  assert.deepEqual(await page.locator('#notes li').allTextContents(), [content]);
  assert.match(await page.locator('#status').textContent(), /Received 1 verified notes/);
  assert.ok(requests > 0);
  assert.deepEqual(errors, []);
  console.log('ok example: verified local relay note, rejected tampered event, clean page');
} finally {
  await browser?.close();
  if (served) await new Promise(resolve => served.httpServer.close(resolve));
  for (const socket of relay.clients) socket.terminate();
  await new Promise(resolve => relay.close(resolve));
}
