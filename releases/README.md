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
publish job requires the GitHub environment `npm-publish` and the matching npm
trusted publisher. Stable versions use `latest`. If the npm version already
exists, the workflow succeeds only when the registry's version, SHA-512
integrity and SHA-1 all match.

Run the offline release checks with `python3 tests/test-release-workflow.py`.
The tests use Python 3.11 or later with PyYAML, plus Bash, Git, Node.js, jq,
OpenSSL and GNU coreutils. Registry requests and the publish command are mocked.
