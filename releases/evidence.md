# Verifying lava89lib 0.3.0

## Artifact identity

| Input | Revision or SHA-256 |
| --- | --- |
| [Signed npm publication](https://github.com/lkjsxc/lava89lib/actions/runs/49970304168) | `refs/heads/main` at `c37920d8dc60db735d7b5bb6d9fda5660a917cca` |
| [Release descriptor](0.3.0.json) and [upstream source](https://github.com/lkjsxc/lava89/tree/e0163b5975d62d1ce9f099d466370174c0b4efb6) | `e0163b5975d62d1ce9f099d466370174c0b4efb6` |
| [npm tarball](https://registry.npmjs.org/lava89lib/-/lava89lib-0.3.0.tgz) | `6c6e2e1ccb1b9d5bc9afa42d6600d475ad37d64fda60f53eb1dcdaf3752370d5` |
| `package/lava89_engine_bg.wasm` | `200f2c8bf61a2d614ca2d04723f1e7888b3b7c9dccffabe992e1c7a4a3188de0` |

Use the signed publication's **original ref and commit** in the read-only
reconciler. The later [v0.3.0 tag](https://github.com/lkjsxc/lava89lib/releases/tag/v0.3.0)
names the same commit. The npm attestation covers the publication workflow.
Rebuilding independently checks the upstream source-to-archive relationship.

From the repository root, follow the [build prerequisites](../README.md#build-from-source).
The comparison below used Linux x86-64, Rust 1.100.0, wasm-bindgen 0.2.122,
Node 24.18.1, npm 11.16.0, Python 3.11+ and GNU tar. The Rust builder uses
the checked-in lockfile and remaps source and Cargo paths. The tiles input
is a separate SHA-256-pinned release. See [the build script](../scripts/build.sh)
and [upstream packaging](https://github.com/lkjsxc/lava89/blob/e0163b5975d62d1ce9f099d466370174c0b4efb6/scripts/build-lava89lib.sh).

```sh
set -eu
git checkout 5cef23f1eb7dcdc244150474131696bb60860227
git submodule update --init --recursive
test "$(git -C source rev-parse HEAD)" = "$(jq -r .commit releases/0.3.0.json)"
./scripts/build.sh
git -C source diff --exit-code HEAD -- Cargo.lock
archive=dist/lava89lib-0.3.0.tgz
digest=$(jq -r .sha256 releases/0.3.0.json)
curl -qfsSL https://registry.npmjs.org/lava89lib/-/lava89lib-0.3.0.tgz -o dist/npm.tgz
cmp "$archive" dist/npm.tgz
tar -xOzf "$archive" package/lava89_engine_bg.wasm | sha256sum
python3 -B scripts/reconcile-release.py "$archive" 0.3.0 "$digest" existing \
  refs/heads/main c37920d8dc60db735d7b5bb6d9fda5660a917cca
```

The [license](../LICENSE), upstream LICENSE and packed LICENSE match
(Apache-2.0). The archive contains the upstream NOTICE, third-party notices,
and separate tiles LICENSE and NOTICE. The [archive verifier](../scripts/verify-release.py)
checks the approved digest and file set.

## Installed browser package

```sh
cd example
npm ci
npx playwright install chromium
npm install --no-save --package-lock=false ../dist/lava89lib-0.3.0.tgz
npm run smoke
node benchmark.mjs > ../dist/benchmark.json
```

The smoke checks the tiles-only import graph before loading the root module
and running a Vite consumer. The benchmark checks the descriptor digest and
compares all served JS and Wasm bytes with the archive. Node serves only
loopback assets and a synthetic relay. Each run starts a fresh Chromium
process and an in-memory client. Two full warmups precede 21 measured runs.
JSON includes every sample, machine and revision metadata, median and
nearest-rank p95. There is no timing threshold.

- `readyMs` spans client construction through Worker readiness, including
  Wasm loading, compilation and configuration. Browser launch and module
  import are outside the timer. OS caches can be warm.
- `firstMs` spans subscribe through EOSE. Each response has 128 matching
  notes from eight fixture authors, 16 repeats, one invalid signature and
  one other tag. Event creation and signing precede timing. Both passes
  must deliver exactly the expected IDs once each.
- `verifiedPerSecond` divides 128 by first-pass seconds, including transport,
  scheduling, verification, indexing and delivery. This measures end-to-end
  throughput. It does not isolate Schnorr arithmetic.
- `repeatMs` repeats that subscription on the same client with the same
  relay frames, including cache lookup and deduplication through EOSE.

## Key, payment and network boundaries

The [library entry](https://github.com/lkjsxc/lava89/blob/e0163b5975d62d1ce9f099d466370174c0b4efb6/lib/index.js)
accepts signed events or an injected signer. It checks the returned payload.
The [Rust network layer](https://github.com/lkjsxc/lava89/blob/e0163b5975d62d1ce9f099d466370174c0b4efb6/crates/lava89-core/src/engine/network_library_io.rs)
checks signatures before sending. The library has no wallet or account
vault. Named browser storage can persist cached events.

The [NIP matrix](nips.md) pins app evidence to **lava89 v0.4.220**.
Paths below are relative to that [app snapshot](https://github.com/lkjsxc/lava89/tree/a5669e5b076103aaf93fef0fc8285dc6f9a5af39/crates).

- `lava89-core/src/engine/accounts_vault.rs` handles local keys. Plaintext
  local accounts are possible. NIP-49 imports retain ciphertext and unlock
  in memory. External signing depends on the selected extension or remote
  signer. See `engine_vault_test.rs` and `engine_key_test.rs` under
  `lava89-core/tests`.
- `lava89-core/src/engine/accounts_wallet.rs` stores a sealed NWC connection.
  The Worker handles Cashu state and journals in `lava89-engine-worker/src/worker_native_wallet*.rs`.
  Wallet providers, remote signers and mints retain their own trust assumptions.
- `lava89-host/src/` implements static hosting and optional preview, push
  and Blossom services. Push stores a public account identifier, subscription
  and preferences. No app-host signer, user signing-key database, fund custody
  service or third-party analytics SDK was identified in these sources.
  Relays, media hosts, preview targets, push providers and payment services
  can observe requests. This source review cannot attest to deployed servers,
  browser extensions, traffic logs or third-party behavior.
