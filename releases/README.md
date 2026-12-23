# npm release descriptors

Create `releases/<version>.json` on the facade's protected default branch and
update the `source` gitlink in the same reviewed change. Use the stable npm
version in the filename and in the descriptor. The [0.2.0 descriptor](0.2.0.json)
is an example verified against the public upstream tag, release asset, and npm
distribution hashes.

| Field | Value |
| --- | --- |
| `version` | Canonical stable npm version, such as `0.2.0`. |
| `repository` | `lkjsxc/lava89`, the producer repository. |
| `commit` | Full lowercase upstream commit SHA. It must match both the facade gitlink and the upstream tag target. |
| `tag` | Upstream release tag `lava89lib-v<version>`. |
| `tarball` | Exact upstream asset basename `lava89lib-<version>.tgz`. |
| `sha256` | Lowercase SHA-256 of the tarball approved from the upstream build. |

Review the upstream producer run, exact source and lockfile, and the tarball
before committing its digest. The facade treats that reviewed commit as the
trust anchor and checks the asset against it. Verify any upstream build
attestation during that review. The npm provenance for a new publish records
the facade workflow.

Use the protected facade tag `v<version>` on the reviewed commit or dispatch
the workflow from the protected default branch with the exact version. The
read-only smoke job rechecks the descriptor SHA-256 on the original workflow
artifact, then runs the locked example's browser smoke against that tarball
with npm lifecycle scripts disabled during installation. Publish requires both
verification and smoke to pass. It uses the same artifact and requires the
GitHub environment `npm-publish` and the matching npm trusted publisher.

For 0.4.0 and later, the archive must also include the consent example's
`example/consent.js`, `example/h.js` and `example/ledger.js`. For 0.5.0 and
later, it must also include `nip19.js` and `nip19.d.ts`. For 0.6.0 and later,
it must also include the six files of the read-only entry under `read/`.
Before tagging, run
the same archive check as the workflow on the packed producer build.
Keep the file lists for older versions exact so their receipts remain verifiable.

```sh
python3 scripts/verify-release.py archive "$tarball" "$version" "$sha256"
```

The producer since 0.3.0 packages the existing
[lava89-tiles 0.1.0 release](https://github.com/lkjsxc/lava89/releases/tag/lava89-tiles-v0.1.0).
For a packaging-only release, compare every shipped tile module, declaration,
LICENSE and NOTICE with that archive. Compare the client and engine assets
with the previous npm tarball. The smoke test loads the tiles subpath in
isolation before exercising the client. The 0.2.0 and 0.2.1 descriptors
retain their original archive file list.

The read-only reconciliation job confirms publication when npm's version,
SHA-512 integrity and SHA-1 match, Sigstore verifies the provenance signature
and GitHub certificate, and the signed subject and source match the tarball
and reviewed facade commit. For a new publish, it also requires npm's `latest`
dist-tag to point to the exact version. An existing publication can verify with
the same or a newer `latest`, and the workflow leaves the tag untouched.
Re-run the original tag or dispatch run to recover using its reviewed ref
and commit. For the exact `0.2.0` descriptor digest, existing recovery verifies
the recorded historical `main` publication at `bd3974ec1bb2f64e98d217950b72104193065489`.
Reconciliation retries missing or transient registry data, and an ambiguous
publish response takes the same read-only path. If reconciliation fails, check
the existing registry state before any new release attempt.

The `release-workflow-tests` job runs the offline release checks. Run them
locally with `python3 tests/test-release-workflow.py -v`. The tests use Python
3.11 or later with PyYAML, plus Bash, Git, Node.js, npm, jq, OpenSSL and GNU
coreutils. Registry requests, Sigstore calls and the publish command are
mocked. The smoke fixture uses a real offline npm install of a synthetic tarball.
