# lava89lib

A browser-only Nostr client library using the Rust/WebAssembly engine from
[lava89](https://github.com/lkjsxc/lava89). Each client owns a dedicated module
Worker, relay connections and a bounded, verified event cache. No backend,
default relay list, account system or private-key vault is required.

In a controlled Chromium run against a local relay in
[Nostr Benchmarks](https://github.com/lkjsxc/nostr-benchmarks/tree/main/results/2026-12-04/expanded-npm-0.1.0),
the published lava89lib 0.1.0 had the lowest median time among ten
configurations for receiving and verifying 2,000 events in bulk. Across
seven passing samples per configuration, it took 425.3 ms (4,703 events/s),
compared with 641.0 ms for nostr-tools with Wasm and 654.1 ms for Snort with
Wasm.

- [npm package](https://www.npmjs.com/package/lava89lib)
- [Releases](https://github.com/lkjsxc/lava89lib/releases)
- [v0.6.0 release](https://github.com/lkjsxc/lava89lib/releases/tag/v0.6.0)
- [Nostr library benchmarks](https://github.com/lkjsxc/nostr-benchmarks)
- [Changelog](https://github.com/lkjsxc/lava89/blob/lava89lib-v0.6.0/lib/CHANGELOG.md)
- [Full API documentation](https://github.com/lkjsxc/lava89/blob/lava89lib-v0.6.0/lib/README.md)
- [TypeScript declarations](https://github.com/lkjsxc/lava89/blob/lava89lib-v0.6.0/lib/index.d.ts)

## Install

```sh
npm install lava89lib
```

Modern browsers with WebAssembly and dedicated module Workers are supported.
Named persistent storage additionally requires IndexedDB and Web Locks.
This is a browser library, not a Node.js or SSR client. With Vite 7 or
earlier, exclude `lava89lib` from `optimizeDeps` so Worker assets resolve
correctly.

## Examples

Three small pages, each with one script you can copy:

| Page | Script | Shows |
| --- | --- | --- |
| Profile | [profile.js](example/profile.js) | Name, picture and latest notes for an npub |
| Live feed | [feed.js](example/feed.js) | A hashtag, sorted and updated as notes arrive |
| Post | [post.js](example/post.js) | Signing with a NIP-07 extension and each relay's answer |

With Node.js 24 and npm installed, run from the repository root:

```sh
./scripts/example.sh
```

Open the URL printed by Vite. The pages use public relays. Add
`?relay=ws://localhost:7000` to use your own. The Post page publishes a real
note when you approve it in your extension.

CI runs all three in Chromium against disposable local relays, including one
that refuses writes and one that never answers. To do the same:

```sh
cd example
npm ci
npx playwright install chromium
npm run smoke
```

On Linux, use `npx playwright install --with-deps chromium` if browser
system libraries are missing.

## Usage

```js
import { createClient } from 'lava89lib';

const client = createClient({
  relays: ['wss://relay.damus.io'],
  storage: 'memory',
});
await client.ready;
try {
  const recent = await client.query({ kinds: [1], limit: 10 },
    { timeout: 5000 });
  console.log(recent);
  const sub = client.subscribe({ kinds: [1], limit: 0 }, {
    onEvent: event => console.log(event.content),
    onEose: () => console.log('Caught up'),
    onError: console.error,
  });
  await sub.ready;
  await new Promise(resolve => setTimeout(resolve, 10000));
  sub.close();
} finally { await client.close(); }
```

## API

| Member | Description |
| --- | --- |
| `createClient({ relays, storage?, signer?, auth?, budgets?, onStorageError? })` | Create an isolated client; await its `ready` promise. |
| `client.query(filters, { timeout?, maxEvents? })` | Collect unique verified events until EOSE, a limit or the deadline (milliseconds). |
| `client.queryDetailed(filters, { timeout?, maxEvents? })` | Return verified events and a status for each normalized relay. |
| `client.subscribe(filters, { onEvent, onEose?, onError?, eoseTimeout? })` | Subscribe to verified events; returns a subscription with `ready` and `close()`. |
| `client.publish(event, { timeout?, onResult? })` | Send a signed event or sign an event template using the supplied signer; reports each relay's answer to `onResult` and returns the ID and all results. |
| `client.setRelays(relays)` | Change the configured relay set. |
| `client.close()` | Release all client resources; returns a promise. |

Filters accept a NIP-01 filter or array of filters. Storage defaults to
`'memory'`; use `{ namespace: 'my-reader' }` for persistent storage.
A signer implements asynchronous `getPublicKey()` and `signEvent(event)`,
for example a NIP-07 browser extension. The library verifies the returned
signature and payload. Already signed events require no signer.
A query timeout returns collected results, not proof that no other matches
exist.

For optional NIP-42 relay authentication, supply `auth.pubkey` and
`auth.signEvent`. The [signer consent example](https://github.com/lkjsxc/lava89/tree/lava89lib-v0.6.0/lib/example)
shows how to ask before signing in and display the outcome for each relay.

`lava89lib/nip19` converts npub, note, nprofile, nevent and naddr identifiers
without loading the engine.

`lava89lib/read` is a smaller entry for pages that only show profiles or notes.
It has `ready`, `subscribe`, `query`, `setRelays` and `close`, and cannot
publish or sign in to relays. Import only one of the two entries on a page. See
[Read only, with a smaller download](https://github.com/lkjsxc/lava89/blob/lava89lib-v0.6.0/lib/README.md#read-only-with-a-smaller-download).

### How many authors can a client verify?

The client can verify events from any author. The `verificationBytes`
budget (512 KiB by default) limits the space for reusable verification
tables and identifiers. See the [release limits](https://github.com/lkjsxc/lava89/blob/lava89lib-v0.6.0/lib/README.md#limits)
for the other per-client budgets.

## Tiles

Use the layout helpers on their own with a separate import. This path loads
only the tiles modules and includes TypeScript declarations.

```js
import { pane, split } from 'lava89lib/tiles';

const layout = split('row', [pane(['home']), pane(['inbox'])]);
```

The ESM files and declarations come from the
[lava89-tiles 0.1.0 archive](https://github.com/lkjsxc/lava89/releases/tag/lava89-tiles-v0.1.0).
Importing this subpath does not load the Nostr client, Worker or WebAssembly.

## Build from source

Requires Git, Node.js 24, npm, Rustup and wasm-bindgen-cli 0.2.122.
Install the Rust toolchain specified by the submodule, including its
WebAssembly target, and the matching wasm-bindgen CLI:

```sh
git clone --recursive https://github.com/lkjsxc/lava89lib.git
cd lava89lib
(cd source && rustup toolchain install --profile minimal --no-self-update)
(cd source && cargo install --locked wasm-bindgen-cli --version 0.2.122)
./scripts/build.sh
```

The tarball appears in `dist/`. If wasm-bindgen is installed outside PATH,
set `LKJSTR_WASM_BINDGEN` to its executable path. The build uses the upstream
library build script and npm pack. The builder downloads the pinned tiles
archive and checks its SHA-256 before extracting it. To reuse a local copy,
set `LAVA89_TILES_TARBALL` to its absolute path. The same digest check applies.

See [reproduction and benchmark commands](releases/evidence.md) and the
[test-linked NIP matrix](releases/nips.md).

## Source and contributions

The [lava89 repository](https://github.com/lkjsxc/lava89) is the single source
of truth. The `source/` Git submodule pins the upstream commit recorded in the
[0.6.0 release descriptor](releases/0.6.0.json).

| Upstream path | Responsibility |
| --- | --- |
| [`lib/`](https://github.com/lkjsxc/lava89/tree/lava89lib-v0.6.0/lib) | JavaScript API, types and package metadata |
| [`engine/library-worker.js`](https://github.com/lkjsxc/lava89/blob/lava89lib-v0.6.0/engine/library-worker.js) | Dedicated Worker transport |
| [`crates/lava89-engine-worker/`](https://github.com/lkjsxc/lava89/tree/lava89lib-v0.6.0/crates/lava89-engine-worker) | Rust/Wasm Worker |
| [`crates/lava89-core/`](https://github.com/lkjsxc/lava89/tree/lava89lib-v0.6.0/crates/lava89-core) | Engine policy and storage |
| [`crates/lava89-protocol/`](https://github.com/lkjsxc/lava89/tree/lava89lib-v0.6.0/crates/lava89-protocol), [`crates/lava89-nips/`](https://github.com/lkjsxc/lava89/tree/lava89lib-v0.6.0/crates/lava89-nips) | Protocol codecs and cryptography |
| [`scripts/build-lava89lib.sh`](https://github.com/lkjsxc/lava89/blob/lava89lib-v0.6.0/scripts/build-lava89lib.sh) | Upstream package builder |

File library issues [here](https://github.com/lkjsxc/lava89lib/issues).
Changes to the library API or engine implementation belong upstream in
lava89; changes to this repository should concern its documentation,
examples, build entry point or release pin. No engine code is duplicated.

## License

Apache-2.0. Copyright 2026 lkjsxc. See [LICENSE](LICENSE), [NOTICE](NOTICE),
and the third-party notices included in the built npm package.
