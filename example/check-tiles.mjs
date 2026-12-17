import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';
import { readFileSync } from 'node:fs';

const manifest = JSON.parse(readFileSync(new URL('./node_modules/lava89lib/package.json', import.meta.url)));
// The pinned example and historical release checks also run this smoke.
if (['0.2.0', '0.2.1'].includes(manifest.version)) process.exit(0);

const tiles = new URL('./node_modules/lava89lib/tiles/', import.meta.url).href;
const hooks = registerHooks({
  load(url, context, nextLoad) {
    assert.ok(url.startsWith(tiles) && url.endsWith('.js'), 'Unexpected tiles dependency ' + url);
    return nextLoad(url, context);
  },
});
const { pane, split, views } = await import('lava89lib/tiles');
assert.deepEqual(views(split('row', [pane(['home']), pane(['inbox'])])), ['home', 'inbox']);
hooks.deregister();

assert.equal(typeof (await import('lava89lib')).createClient, 'function');
for (const file of ['worker.js', 'lava89_engine.js', 'lava89_engine_bg.wasm']) {
  assert.equal(import.meta.resolve('lava89lib/' + file), new URL('../' + file, tiles).href);
}
console.log('ok isolated tiles import and existing client entry points');
