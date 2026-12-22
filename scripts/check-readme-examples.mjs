// Checks that the npm README shows exactly the example pages that the smoke test runs.
// Usage: node scripts/check-readme-examples.mjs [path to the package README]
import { readFileSync } from 'node:fs';

const root = new URL('../', import.meta.url);
const readme = readFileSync(process.argv[2] ?? new URL('source/lib/README.md', root), 'utf8');
const read = name => readFileSync(new URL(`example/${name}.js`, root), 'utf8');
const publicRelays = read('relays').match(/: (\['wss:.*\]);/)[1];
const blocks = [...readme.matchAll(/^```js\n([\s\S]*?)^```$/gm)].map(match => match[1]);
let failed = false;
for (const name of ['profile', 'feed', 'post']) {
  const line = "import { relays } from './relays.js';";
  const source = read(name);
  if (!source.includes(line)) throw new Error(`example/${name}.js no longer imports relays.js`);
  const ok = blocks.includes(source.replace(line, () => `const relays = ${publicRelays};`));
  console.log(`${ok ? 'ok' : 'FAIL'} README matches example/${name}.js`);
  failed ||= !ok;
}
process.exit(failed ? 1 : 0);
