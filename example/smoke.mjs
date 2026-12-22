// Runs the three built pages against disposable local relays with throwaway keys.
// One relay stores notes, one refuses writes and one never answers.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { schnorr } from '@noble/curves/secp256k1.js';
import { chromium } from 'playwright';
import { preview } from 'vite';
import { WebSocketServer } from 'ws';

const now = Math.floor(Date.now() / 1000);
function actor() {
  const key = schnorr.keygen(), pubkey = Buffer.from(key.publicKey).toString('hex');
  return { pubkey, sign({ kind, created_at, tags, content }) {
    const id = createHash('sha256').update(JSON.stringify([0, pubkey, created_at, kind, tags, content])).digest('hex');
    return { id, pubkey, kind, created_at, tags, content,
      sig: Buffer.from(schnorr.sign(Buffer.from(id, 'hex'), key.secretKey)).toString('hex') };
  } };
}
const author = actor(), visitor = actor();
const profile = (created_at, display_name) => author.sign({ kind: 0, created_at, tags: [], content: JSON.stringify({ display_name, about: 'About text' }) });
const notes = Array.from({ length: 25 }, (_, i) => author.sign({ kind: 1, created_at: now - 100 + i, tags: [['t', 'smoke']], content: `note ${i}` }));
const forged = { ...author.sign({ kind: 1, created_at: now, tags: [['t', 'smoke']], content: 'original' }), content: 'forged' };

const servers = [];
async function relay(rows, { accept = true, silent = false } = {}) {
  const server = new WebSocketServer({ host: '127.0.0.1', port: 0 }), live = new Set();
  servers.push(server);
  await new Promise(yes => server.once('listening', yes));
  server.on('connection', socket => socket.on('message', raw => {
    if (silent) return;
    const [type, first, ...filters] = JSON.parse(raw), send = frame => socket.send(JSON.stringify(frame));
    if (type === 'EVENT') send(['OK', first.id, accept, accept ? '' : 'blocked: read only']);
    if (type !== 'REQ') return;
    if (filters.some(f => f['#t'])) live.add(event => send(['EVENT', first, event]));
    for (const f of filters) {
      const found = rows.filter(e => f.kinds.includes(e.kind) && (!f.authors || f.authors.includes(e.pubkey)));
      for (const e of found.sort((a, b) => b.created_at - a.created_at).slice(0, f.limit)) send(['EVENT', first, e]);
    }
    send(['EOSE', first]);
  }));
  return { url: `ws://127.0.0.1:${server.address().port}/`, live };
}
let served, browser;
try {
  const full = await relay([profile(1, 'Old name'), ...notes, forged]);
  const partial = await relay([profile(2, 'New name'), ...notes.slice(5)], { accept: false });
  const quiet = await relay([], { silent: true });
  const query = [full, partial, quiet].map(r => 'relay=' + encodeURIComponent(r.url)).join('&');
  served = await preview({ preview: { host: '127.0.0.1', port: 0 } });
  browser = await chromium.launch();
  async function check(name, path, run) {
    const page = await browser.newPage(), errors = [], start = performance.now();
    page.on('pageerror', error => errors.push(String(error)));
    await page.exposeFunction('smokeSign', event => {
      if (event.content === 'reject') throw new Error('User rejected');
      return visitor.sign(event);
    });
    await page.exposeFunction('smokeKey', () => visitor.pubkey);
    await page.addInitScript(() => { window.nostr = { getPublicKey: () => window.smokeKey(), signEvent: e => window.smokeSign(e) }; });
    await page.goto(`http://127.0.0.1:${served.httpServer.address().port}${path}${path.includes('?') ? '&' : '?'}${query}`);
    await run(page, start);
    assert.deepEqual(errors, []);
    console.log(`ok ${name} (${Math.round(performance.now() - start)} ms)`);
  }
  const rows = page => page.locator('li').allTextContents();
  const waitRows = (page, test) => page.waitForFunction(test, null, { timeout: 4000 });
  await Promise.all([
    check('profile: newest version and notes beside a silent relay', '/profile.html?who=' + author.pubkey, async page => {
      await page.getByRole('heading', { name: 'New name' }).waitFor({ timeout: 4000 });
      await waitRows(page, () => document.querySelectorAll('li').length === 5);
      assert.deepEqual(await rows(page), [24, 23, 22, 21, 20].map(i => `note ${i}`));
    }),
    check('profile: explains a bad identifier', '/profile.html?who=npub1wrong', async page => {
      await page.getByText(/checksum|not a nip-19/i).waitFor({ timeout: 4000 });
    }),
    check('feed: sorted, verified and live', '/feed.html?tag=smoke', async page => {
      await waitRows(page, () => document.querySelectorAll('li').length === 20);
      full.live.forEach(send => send(author.sign({ kind: 1, created_at: now + 5, tags: [['t', 'smoke']], content: 'live note' })));
      await waitRows(page, () => document.querySelector('li').textContent === 'live note');
      const seen = await rows(page);
      assert.deepEqual(seen.slice(0, 3), ['live note', 'note 24', 'note 23']);
      assert.ok(!seen.includes('forged') && new Set(seen).size === 20);
    }),
    check('post: each answer as it arrives', '/post.html', async page => {
      await page.getByLabel('Your note').fill('hello');
      await page.getByRole('button').click();
      await waitRows(page, () => document.querySelectorAll('li').length === 2);
      assert.deepEqual((await rows(page)).sort(), [`${full.url} accepted`, `${partial.url} blocked: read only`].sort());
      await page.getByText('Done.').waitFor({ timeout: 15000 });
      assert.ok((await rows(page)).includes(`${quiet.url} timeout`));
    }),
    check('post: explains a rejected signature', '/post.html', async page => {
      await page.getByLabel('Your note').fill('reject');
      await page.getByRole('button').click();
      await page.getByText(/Not posted: .*User rejected/).waitFor({ timeout: 4000 });
    }),
  ]);
} finally {
  await browser?.close();
  if (served) await new Promise(yes => served.httpServer.close(yes));
  for (const server of servers) { for (const socket of server.clients) socket.terminate(); server.close(); }
}
