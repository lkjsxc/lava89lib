#!/usr/bin/env python3
"""Offline release contract tests. Run with Python 3, PyYAML and the runner CLI tools."""

import base64
import gzip
import hashlib
from importlib import import_module
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
VERIFY = ROOT / "scripts/verify-release.py"
VERSION = "0.2.0"
COMMIT = "1" * 40
REPOSITORY = {"type": "git", "url": "git+https://github.com/lkjsxc/lava89lib.git"}
WORKFLOWS = {
    name: yaml.load((ROOT / ".github/workflows" / name).read_text(), Loader=yaml.BaseLoader)
    for name in ("ci.yml", "lava89lib-publish.yml")
}
PUBLISH = WORKFLOWS["lava89lib-publish.yml"]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "scripts"))
reconcile = import_module("reconcile-release")
sys.path.pop(0)


def fresh_package_step():
    steps = WORKFLOWS["ci.yml"]["jobs"]["build-and-smoke"]["steps"]
    return next(step for step in steps if step.get("id") == "fresh-package")


class WorkflowTests(unittest.TestCase):
    def test_pins_and_oidc_isolation(self):
        for name, workflow in WORKFLOWS.items():
            with self.subTest(workflow=name):
                self.assertEqual(workflow["permissions"], {"contents": "read"})
                text = (ROOT / ".github/workflows" / name).read_text()
                self.assertNotIn("npm@latest", text)
                for action_line in (line.strip() for line in text.splitlines() if "uses:" in line):
                    self.assertRegex(action_line, r"uses: actions/[a-z-]+@[a-f0-9]{40} # v[0-9.]+$")
                for job_name, job in workflow["jobs"].items():
                    if job_name != "publish":
                        self.assertEqual(job.get("permissions", {}), {})
        publish = PUBLISH["jobs"]["publish"]
        self.assertEqual(publish["permissions"], {"contents": "read", "id-token": "write"})
        self.assertEqual(publish["needs"], ["verify", "smoke"])
        self.assertEqual(publish["environment"], "npm-publish")
        self.assertNotIn("checkout", str(publish["steps"]))

    def test_release_jobs_require_verify_outputs_and_prior_success(self):
        jobs = PUBLISH["jobs"]
        self.assertEqual(jobs["smoke"]["needs"], "verify")
        self.assertEqual(jobs["reconcile"]["needs"], ["verify", "publish"])
        self.assertNotIn("outputs", jobs["smoke"])
        for name in ("smoke", "publish", "reconcile"):
            with self.subTest(job=name):
                job = jobs[name]
                self.assertNotIn("if", job)
                self.assertFalse(any("if" in step or "continue-on-error" in step for step in job["steps"]))
                download = next(step["with"] for step in job["steps"]
                                if step.get("uses", "").startswith("actions/download-artifact@"))
                self.assertEqual(download["artifact-ids"], "${{ needs.verify.outputs.artifact_id }}")
                self.assertEqual(download["digest-mismatch"], "error")
                env = job["steps"][-1]["env"]
                self.assertEqual(env["SHA256"], "${{ needs.verify.outputs.sha256 }}")
                self.assertNotEqual(env["NPM_CONFIG_USERCONFIG"], env["NPM_CONFIG_GLOBALCONFIG"])
        self.assertEqual(jobs["reconcile"]["steps"][-1]["env"]["DISPOSITION"],
                         "${{ needs.publish.outputs.disposition }}")
        self.assertNotIn("npm publish", str(jobs["reconcile"]))
        checks = WORKFLOWS["ci.yml"]["jobs"]["release-workflow-tests"]["steps"]
        self.assertIn("python3 tests/test-release-workflow.py -v", checks[-1]["run"])

    def test_ci_pins_wasm_and_smokes_the_build_version(self):
        steps = WORKFLOWS["ci.yml"]["jobs"]["build-and-smoke"]["steps"]
        wasm = next(step["run"] for step in steps if "wasm-bindgen" in step.get("name", ""))
        self.assertRegex(wasm, r"sha256=[a-f0-9]{64}")
        self.assertIn('sha256sum --check --strict', wasm)
        self.assertNotIn(".sha256sum", wasm)
        self.assertIn("--locked", next(step["run"] for step in steps if "Cargo lockfile" in step.get("name", "")))
        fresh = fresh_package_step()
        benchmark = next(step for step in steps if step.get("id") == "benchmark")
        self.assertLess(steps.index(fresh), steps.index(benchmark))
        self.assertEqual(benchmark["working-directory"], "example")
        smoke = fresh["run"]
        self.assertIn("source/lib/dist/package.json", smoke)
        self.assertIn("lava89lib-$version.tgz", smoke)


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.bin = self.work / "mock-bin"
        self.bin.mkdir()
        self.env = os.environ | {"PATH": f"{self.bin}:{os.environ['PATH']}"}

    def mock(self, name, script):
        path = self.bin / name
        path.write_text(script)
        path.chmod(0o755)

    def test_ci_passes_the_fresh_pack_to_npm(self):
        manifest = self.work / "source/lib/dist/package.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text('{"version":"12.34.56"}')
        example = self.work / "example"
        example.mkdir()
        self.mock("npm", "#!/bin/sh\nprintf '%s\\n' \"$@\"\n")
        script = fresh_package_step()["run"]
        result = subprocess.run(["bash", "-c", script], cwd=example, env=self.env,
                                capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.splitlines(), ["install", "--no-save", "--package-lock=false",
                                                       "../dist/lava89lib-12.34.56.tgz", "run", "smoke"])

    def test_candidate_smoke_and_benchmark_keep_stable_archive_checks(self):
        manifest = self.work / "source/lib/dist/package.json"
        manifest.parent.mkdir(parents=True)
        example = self.work / "example"
        example.mkdir()
        self.mock("npm", "#!/bin/sh\nprintf '%s\\n' \"$@\"\n")
        steps = WORKFLOWS["ci.yml"]["jobs"]["build-and-smoke"]["steps"]
        benchmark = next(step["run"] for step in steps if step.get("id") == "benchmark")
        (example / "benchmark.mjs").write_text("console.log(JSON.stringify(process.argv.slice(2)))")
        for version, args in (("0.4.0-dev.0", ["--candidate", "../source"]), ("0.4.0", [])):
            manifest.write_text(json.dumps({"version": version}))
            result = subprocess.run(["bash", "-c", fresh_package_step()["run"]], cwd=example,
                                    env=self.env, capture_output=True, text=True, check=True)
            self.assertIn(f"../dist/lava89lib-{version}.tgz", result.stdout.splitlines())
            result = subprocess.run(["bash", "-c", benchmark], cwd=example, env=self.env,
                                    capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(result.stdout), args)
        for version in ("0.4.0-dev.01", "0.4.0-rc.0", "0.4.0-dev.0/../bad"):
            manifest.write_text(json.dumps({"version": version}))
            result = subprocess.run(["bash", "-c", fresh_package_step()["run"]], cwd=example,
                                    env=self.env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(result.stdout)

    def resolve(self, ref="refs/tags/v0.2.0", event="push", protected="true", deleted="false",
                version="", tag_sha=COMMIT, changes=None):
        repo = self.work / "repository"
        if not repo.exists():
            subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
            (repo / "releases").mkdir()
            (repo / ".gitmodules").write_text(
                '[submodule "source"]\npath = source\nurl = https://github.com/lkjsxc/lava89.git\n'
            )
            subprocess.run(["git", "add", ".gitmodules"], cwd=repo, check=True)
            subprocess.run(["git", "update-index", "--add", "--cacheinfo", f"160000,{COMMIT},source"],
                           cwd=repo, check=True)
            self.mock("git", """#!/bin/bash
if [[ "$1" == ls-remote ]]; then
    printf '%s\t%s\n' "$TAG_SHA" "$4"
else
    exec "$REAL_GIT" "$@"
fi
""")
        descriptor = {
            "version": VERSION, "repository": "lkjsxc/lava89", "tag": f"lava89lib-v{VERSION}",
            "tarball": f"lava89lib-{VERSION}.tgz", "commit": COMMIT, "sha256": "0" * 64,
        } | (changes or {})
        (repo / "releases/0.2.0.json").write_text(json.dumps(descriptor))
        subprocess.run([shutil.which("git"), "add", "releases"], cwd=repo, check=True)
        subprocess.run([shutil.which("git"), "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false",
                        "commit", "-q", "--allow-empty", "-m", "fixture"], cwd=repo, check=True)
        subprocess.run([shutil.which("git"), "update-ref", "refs/remotes/origin/main", "HEAD"],
                       cwd=repo, check=True)
        output = self.work / "output"
        output.write_text("")
        return subprocess.run(
            ["python3", VERIFY, "resolve", event, ref, protected, deleted, "main", version],
            env=self.env | {"TAG_SHA": tag_sha, "REAL_GIT": shutil.which("git"), "GITHUB_OUTPUT": str(output)},
            cwd=repo, capture_output=True, text=True,
        )

    def test_valid_ref_and_dispatch(self):
        self.assertEqual(self.resolve().returncode, 0)
        result = self.resolve(event="workflow_dispatch", ref="refs/heads/main", version=VERSION)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("sha256=" + "0" * 64, (self.work / "output").read_text())

    def test_rejects_noncanonical_or_unapproved_refs(self):
        for ref in ("refs/heads/main", "refs/tags/v0.02.0", "refs/tags/v0.2", "refs/tags/v0.2.0-rc.1",
                    "refs/tags/v0.2.0+build", "refs/tags/0.2.0", "refs/tags/v0.2.0/"):
            with self.subTest(ref=ref):
                self.assertIn("stable SemVer", self.resolve(ref=ref).stderr)
        self.assertIn("protected and present", self.resolve(protected="false").stderr)
        self.assertIn("protected and present", self.resolve(deleted="true").stderr)
        self.assertIn("protected default branch", self.resolve(event="workflow_dispatch", version=VERSION).stderr)
        self.assertIn("canonical stable SemVer", self.resolve(event="workflow_dispatch",
                      ref="refs/heads/main", version=VERSION + "\n").stderr)

    def test_rejects_descriptor_and_remote_tag_mismatches(self):
        for field, value in (
            ("version", "0.2.1"), ("tag", "other"), ("repository", "other/lava89"),
            ("tarball", "other.tgz"), ("commit", "2" * 40), ("sha256", "not-a-hash"),
        ):
            with self.subTest(field=field):
                result = self.resolve(changes={field: value})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn({"commit": "gitlink", "sha256": "SHA-256"}.get(field, field), result.stderr)
        self.assertIn("Upstream release tag", self.resolve(tag_sha="3" * 40).stderr)

    def verify_tarball(self, *, extra=None, link_type=None, metadata=None, omit=None, expected=None, index=None, version=VERSION):
        path = self.work / f"lava89lib-{version}.tgz"
        files = (
            "CHANGELOG.md", "LICENSE", "NOTICE", "README.md", "THIRD_PARTY_NOTICES.txt",
            "example/index.html", "example/main.js", "index.d.ts", "index.js",
            "lava89_engine.js", "lava89_engine_bg.wasm", "package.json", "worker.js",
        )
        manifest = {"name": "lava89lib", "version": version, "repository": REPOSITORY}
        if version in ("0.4.0", "0.5.0", "0.6.0"):
            files += ("example/consent.js", "example/h.js", "example/ledger.js")
        if version in ("0.5.0", "0.6.0"):
            files += ("nip19.js", "nip19.d.ts")
        if version == "0.6.0":
            files += tuple("read/" + name for name in (
                "client.js", "index.d.ts", "index.js", "lava89_engine.js", "lava89_engine_bg.wasm", "worker.js"))
        if version in ("0.3.0", "0.4.0", "0.5.0", "0.6.0"):
            files += ("tiles/LICENSE", "tiles/NOTICE") + tuple(
                f"tiles/{name}.{ext}" for name in
                ("index", "layout", "geometry", "layout-parse", "layout-presentation", "layout-edge", "resize")
                for ext in ("js", "d.ts")
            )
            manifest["exports"] = {
                ".": {"types": "./index.d.ts", "import": "./index.js"},
                "./tiles": {"types": "./tiles/index.d.ts", "import": "./tiles/index.js"},
                **{"./" + name: "./" + name for name in ("worker.js", "lava89_engine.js", "lava89_engine_bg.wasm")},
            }
        if version in ("0.5.0", "0.6.0"):
            manifest["exports"]["./nip19"] = {"types": "./nip19.d.ts", "import": "./nip19.js"}
        if version == "0.6.0":
            manifest["exports"]["./read"] = {"types": "./read/index.d.ts", "import": "./read/index.js"}
        manifest.update(metadata or {})
        with (gzip.GzipFile(path, "wb", mtime=0) as compressed,
              tarfile.open(fileobj=compressed, mode="w", format=tarfile.USTAR_FORMAT) as archive):
            for name in files:
                if name == omit:
                    continue
                if name == "package.json":
                    data = json.dumps(manifest).encode()
                elif name == "index.js" and index is not None:
                    data = index
                else:
                    data = b"fixture"
                member = tarfile.TarInfo(f"package/{name}")
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
            if extra:
                member = tarfile.TarInfo(extra)
                if link_type:
                    member.type = link_type
                    member.linkname = "package/index.js"
                else:
                    member.size = 7
                archive.addfile(member, io.BytesIO(b"fixture"))
        return subprocess.run(
            ["python3", VERIFY, "archive", path, version, expected or hashlib.sha256(path.read_bytes()).hexdigest()],
            capture_output=True, text=True,
        )

    def test_archive_accepts_only_exact_bytes_and_allowed_files(self):
        self.assertEqual(self.verify_tarball().returncode, 0)
        self.assertIn("SHA-256", self.verify_tarball(expected="0" * 64).stderr)
        self.assertIn("Missing tarball entries", self.verify_tarball(omit="worker.js").stderr)
        self.assertIn("Duplicate tarball entry", self.verify_tarball(extra="package/package.json").stderr)
        for path in ("package/../fixture.txt", "/fixture.txt", "package/.npmrc"):
            self.assertIn("Unexpected tarball entry", self.verify_tarball(extra=path).stderr)
        for link_type in (tarfile.SYMTYPE, tarfile.LNKTYPE):
            self.assertIn("regular file", self.verify_tarball(extra="package/index.js", link_type=link_type).stderr)

    def test_tiles_package_contract(self):
        self.assertEqual(self.verify_tarball(version="0.2.1").returncode, 0)
        self.assertEqual(self.verify_tarball(version="0.3.0").returncode, 0)
        for member in ("tiles/LICENSE", "tiles/NOTICE", "tiles/index.d.ts", "tiles/geometry.js"):
            self.assertIn("Missing tarball entries", self.verify_tarball(version="0.3.0", omit=member).stderr)
        self.assertIn("package exports", self.verify_tarball(version="0.3.0", metadata={"exports": {}}).stderr)
        self.assertIn("Unexpected tarball entry", self.verify_tarball(extra="package/tiles/index.js").stderr)

    def test_consent_example_package_contract(self):
        self.assertEqual(self.verify_tarball(version="0.4.0").returncode, 0)
        for member in ("example/consent.js", "example/h.js", "example/ledger.js"):
            self.assertIn("Missing tarball entries", self.verify_tarball(version="0.4.0", omit=member).stderr)
            self.assertIn("Unexpected tarball entry", self.verify_tarball(
                version="0.3.0", extra=f"package/{member}").stderr)
        self.assertIn("Unexpected tarball entry", self.verify_tarball(
            version="0.4.0", extra="package/example/other.js").stderr)

    def test_nip19_package_contract(self):
        self.assertEqual(self.verify_tarball(version="0.5.0").returncode, 0)
        for member in ("nip19.js", "nip19.d.ts"):
            self.assertIn("Missing tarball entries", self.verify_tarball(version="0.5.0", omit=member).stderr)
            self.assertIn("Unexpected tarball entry", self.verify_tarball(
                version="0.4.0", extra=f"package/{member}").stderr)

    def test_read_package_contract(self):
        self.assertEqual(self.verify_tarball(version="0.6.0").returncode, 0)
        for member in ("read/index.js", "read/index.d.ts", "read/client.js", "read/worker.js",
                       "read/lava89_engine.js", "read/lava89_engine_bg.wasm"):
            self.assertIn("Missing tarball entries", self.verify_tarball(version="0.6.0", omit=member).stderr)
            self.assertIn("Unexpected tarball entry", self.verify_tarball(
                version="0.5.0", extra=f"package/{member}").stderr)
        self.assertIn("package exports", self.verify_tarball(version="0.6.0", metadata={"exports": {}}).stderr)

    def test_rejects_lifecycle_and_manifest_mismatches(self):
        for field, value in (
            ("name", "other"), ("version", "0.2.1"), ("repository", {}),
            ("publishConfig", {"registry": "https://example.invalid"}), ("dependencies", {"other": "*"}),
            ("scripts", {"preinstall": "fixture"}), ("scripts", {"postinstall": "fixture"}),
            ("scripts", {"prepublishOnly": "fixture"}),
        ):
            with self.subTest(field=field, value=value):
                self.assertNotEqual(self.verify_tarball(metadata={field: value}).returncode, 0)

    def test_smoke_installs_the_candidate_and_failed_contract_fails_the_step(self):
        real_node = shutil.which("node")
        example = self.work / "example"
        example.mkdir()
        manifest = {"name": "example", "dependencies": {"lava89lib": "https://example.invalid/old.tgz"},
                    "scripts": {"smoke": "node -e 'if (require(\"lava89lib\") !== 42) process.exit(7)'"}}
        (example / "package.json").write_text(json.dumps(manifest))
        (example / "package-lock.json").write_text(json.dumps({
            "name": "example", "lockfileVersion": 3, "packages": {
                "": {"name": "example", "dependencies": manifest["dependencies"]},
                "node_modules/lava89lib": {"version": "0.1.0", "resolved": "https://example.invalid/old.tgz"},
            },
        }))
        staged = self.work / "verified-release"
        staged.mkdir()
        (self.work / "scripts").symlink_to(ROOT / "scripts", target_is_directory=True)
        self.mock("node", '#!/bin/sh\n[ "$1" != node_modules/playwright/cli.js ] || exit 0\nexec "$REAL_NODE" "$@"\n')
        script = PUBLISH["jobs"]["smoke"]["steps"][-1]["run"]
        for index, expected in ((b"module.exports = 42", 0), (b"module.exports = 0", 7)):
            with self.subTest(index=index):
                self.assertEqual(self.verify_tarball(index=index).returncode, 0)
                archive = staged / f"lava89lib-{VERSION}.tgz"
                (self.work / archive.name).replace(archive)
                result = subprocess.run(["bash", "-c", script], cwd=self.work, capture_output=True, text=True,
                                        env=self.env | {
                                            "RUNNER_TEMP": str(self.work), "REAL_NODE": real_node,
                                            "VERSION": VERSION, "SHA256": hashlib.sha256(archive.read_bytes()).hexdigest(),
                                            "NPM_CONFIG_OFFLINE": "true", "NPM_CONFIG_IGNORE_SCRIPTS": "true",
                                            "NPM_CONFIG_USERCONFIG": "/dev/null",
                                            "NPM_CONFIG_GLOBALCONFIG": str(self.work / "empty-global.npmrc"),
                                            "NPM_CONFIG_CACHE": str(self.work / "npm-cache"),
                                        }, timeout=15)
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)

    def publish(self, responses, *, publish_code=0, sha256=None, npm_version="11.21.3"):
        # The shell step is run with a synthetic payload, no real registry or npm calls.
        payload = b"verified tarball fixture"
        (self.work / "lava89lib-0.2.0.tgz").write_bytes(payload)
        calls = self.work / "publish-args"
        calls.unlink(missing_ok=True)
        output = self.work / "github-output"
        output.unlink(missing_ok=True)
        registry = self.work / "responses.json"
        registry.write_text(json.dumps(responses))
        self.mock("node", "#!/bin/sh\nprintf 'v24.24.0\\n'\n")
        self.mock("npm", """#!/bin/sh
case "$1" in
    --version) printf '%s\\n' "$MOCK_NPM_VERSION" ;;
    publish) printf '%s\\n' "$@" > "$PUBLISH_ARGS"; exit "$PUBLISH_CODE" ;;
    *) exit 99 ;;
esac
""")
        self.mock("curl", """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
queue = Path(os.environ["RESPONSES"])
responses = json.loads(queue.read_text())
if not responses:
    sys.exit(7)
selector, status, body = responses.pop(0)
queue.write_text(json.dumps(responses))
args = sys.argv[1:]
if args[-1] != f"https://registry.npmjs.org/lava89lib/{selector}":
    sys.exit(99)
if status is None:
    sys.exit(28)
Path(args[args.index("--output") + 1]).write_text(json.dumps(body))
print(status, end="")
""")
        script = PUBLISH["jobs"]["publish"]["steps"][-1]["run"]
        result = subprocess.run(["bash", "-c", script], cwd=self.work, capture_output=True, text=True,
                                env=self.env | {
                                    "VERSION": VERSION, "SHA256": sha256 or hashlib.sha256(payload).hexdigest(),
                                    "RESPONSES": str(registry), "PUBLISH_ARGS": str(calls),
                                    "PUBLISH_CODE": str(publish_code), "MOCK_NPM_VERSION": npm_version,
                                    "GITHUB_OUTPUT": str(output),
                                }, timeout=10)
        return result, calls.read_text().splitlines() if calls.exists() else []

    @staticmethod
    def matched():
        payload = b"verified tarball fixture"
        return {"version": VERSION, "dist": {
            "integrity": "sha512-" + base64.b64encode(hashlib.sha512(payload).digest()).decode(),
            "shasum": hashlib.sha1(payload).hexdigest(),
        }}

    def test_published_matching_is_idempotent_and_mismatch_fails(self):
        result, calls = self.publish([[VERSION, 200, self.matched()]])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, [])
        self.assertEqual((self.work / "github-output").read_text(), "disposition=existing\n")
        for field, value in (("version", "0.2.1"), ("shasum", "0" * 40),
                             ("integrity", "sha512-" + "A" * 86 + "==")):
            with self.subTest(field=field):
                mismatch = self.matched()
                if field == "version":
                    mismatch[field] = value
                else:
                    mismatch["dist"][field] = value
                result, calls = self.publish([[VERSION, 200, mismatch]])
                self.assertIn("Registry version or bytes differ", result.stderr)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(calls, [])

    def test_preflight_fails_closed_on_network_auth_service_and_incomplete(self):
        for status in (None, 401, 403, 500, 200):
            with self.subTest(status=status):
                result, calls = self.publish([[VERSION, status, {}]])
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(calls, [])
        for latest in ("0.2.0", "0.10.0"):
            result, calls = self.publish([[VERSION, 404, {}], ["latest", 200, {"version": latest}]])
            self.assertIn("Cannot advance npm latest", result.stderr)
            self.assertEqual(calls, [])

    def test_confirmed_404_and_lost_publish_response_require_reconciliation(self):
        result, calls = self.publish(
            [[VERSION, 404, {}], ["latest", 200, {"version": "0.1.0"}]], publish_code=1,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Publish returned an error", result.stderr)
        self.assertEqual((self.work / "github-output").read_text(), "disposition=attempted\n")
        self.assertEqual(calls, ["publish", "lava89lib-0.2.0.tgz", "--access", "public", "--provenance",
                                 "--ignore-scripts", "--tag", "latest", "--registry=https://registry.npmjs.org/",
                                 "--fetch-retries=0"])

    def test_publish_rejects_digest_or_tool_mismatch(self):
        for options in ({"sha256": "0" * 64}, {"npm_version": "11.5.0"}):
            result, calls = self.publish([], **options)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(calls, [])

    def reconcile(self, *, latest=VERSION, disposition="attempted", provenance=None, identity_code=0,
                  visible_at=0, final_drift=0,
                  historical=False, wrong_subject=False, wrong_source=False, digest_mismatch=False):
        self.assertEqual(self.verify_tarball().returncode, 0)
        archive = self.work / f"lava89lib-{VERSION}.tgz"
        payload = archive.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        sha512 = hashlib.sha512(payload)
        metadata = {"version": VERSION, "dist": {
            "integrity": "sha512-" + base64.b64encode(sha512.digest()).decode(),
            "shasum": "0" * 40 if digest_mismatch else hashlib.sha1(payload).hexdigest(),
        }}
        current_ref = f"refs/tags/v{VERSION}"
        historical_ref, historical_commit = "refs/heads/main", "2" * 40
        ref, commit = (historical_ref, historical_commit) if historical else (current_ref, COMMIT)
        definition = {
            "externalParameters": {"workflow": {
                "repository": reconcile.REPOSITORY, "path": reconcile.WORKFLOW, "ref": ref,
            }},
            "resolvedDependencies": [{
                "uri": f"git+{reconcile.REPOSITORY}@{ref}", "digest": {"gitCommit": "0" * 40 if wrong_source else commit},
            }],
        }
        statement = {
            "_type": "https://in-toto.io/Statement/v1", "predicateType": reconcile.PROVENANCE,
            "subject": [{"name": f"pkg:npm/lava89lib@{VERSION}",
                         "digest": {"sha512": "0" * 128 if wrong_subject else sha512.hexdigest()}}],
            "predicate": {"buildDefinition": definition},
        }
        bundle = {"dsseEnvelope": {"payloadType": "application/vnd.in-toto+json",
                                   "payload": base64.b64encode(json.dumps(statement).encode()).decode()}}
        present = {"attestations": [{"predicateType": reconcile.PROVENANCE, "bundle": bundle}]}
        if provenance == "delayed":
            responses = [reconcile.Pending("npm temporarily unavailable"), {}, present]
        else:
            responses = [present]

        elapsed = 0

        def sleep(seconds):
            nonlocal elapsed
            self.assertGreater(seconds, 0)
            self.assertLessEqual(seconds, 30)
            elapsed += seconds
            if elapsed >= 600:
                elapsed += final_drift

        def fetch(path, _response):
            if path == f"/lava89lib/{VERSION}":
                return metadata
            if path == f"/-/npm/v1/attestations/lava89lib@{VERSION}":
                if provenance == "missing" or elapsed < visible_at:
                    return {}
                response = responses.pop(0)
                if isinstance(response, Exception):
                    raise response
                return response
            self.assertEqual(path, "/-/package/lava89lib/dist-tags")
            return {"latest": latest}

        with (patch.object(reconcile, "fetch_json", side_effect=fetch),
              patch.object(reconcile, "monotonic", new=lambda: elapsed),
              patch.object(reconcile, "sleep", side_effect=sleep) as delay,
              patch.object(reconcile, "HISTORICAL",
                           (VERSION, digest, historical_ref, historical_commit) if historical else reconcile.HISTORICAL),
              patch.object(reconcile.subprocess, "run", return_value=subprocess.CompletedProcess([], identity_code)) as node,
              patch("sys.stdout", new_callable=io.StringIO) as stdout,
              patch("sys.stderr", new_callable=io.StringIO)):
            try:
                reconcile.reconcile(archive, VERSION, digest, disposition, current_ref, COMMIT)
            except ValueError as error:
                return str(error), delay.call_count, node.call_count
            args = node.call_args.args[0]
            self.assertEqual(args[-2:], [f"{reconcile.REPOSITORY}/{reconcile.WORKFLOW}@{ref}", commit])
            self.assertIn("createVerifier", node.call_args.kwargs["input"])
            return stdout.getvalue(), delay.call_count, node.call_count

    def test_reconciliation_allows_a_late_final_poll_only_with_time_to_verify(self):
        message, retries, verifications = self.reconcile(visible_at=600, final_drift=0.005)
        self.assertIn("Publication verified", message)
        self.assertEqual((retries, verifications), (21, 1))
        message, retries, verifications = self.reconcile(visible_at=600, final_drift=10)
        self.assertIn("Could not verify publication completion", message)
        self.assertEqual((retries, verifications), (21, 0))

    def test_reconciliation_requires_provenance_even_when_hashes_match(self):
        for disposition in ("attempted", "existing"):
            with self.subTest(disposition=disposition):
                message, retries, verifications = self.reconcile(disposition=disposition, provenance="missing")
                self.assertIn("Could not verify publication completion", message)
                self.assertEqual((retries, verifications), (21, 0))
        for options, expected in (
            ({"identity_code": 1}, "signature or certificate identity"),
            ({"wrong_subject": True}, "subject differs"),
            ({"wrong_source": True}, "source differs"),
            ({"digest_mismatch": True}, "version or bytes differ"),
        ):
            with self.subTest(options=options):
                message, retries, _ = self.reconcile(**options)
                self.assertIn(expected, message)
                self.assertEqual(retries, 0)

    def test_reconciliation_waits_for_provenance_and_requires_latest_for_new_publish(self):
        message, retries, verifications = self.reconcile(provenance="delayed")
        self.assertIn("Publication verified", message)
        self.assertEqual((retries, verifications), (2, 1))
        message, retries, verifications = self.reconcile(latest="0.1.0")
        self.assertIn("Could not verify publication completion", message)
        self.assertEqual((retries, verifications), (21, 1))
        message, retries, _ = self.reconcile(latest="0.10.0")
        self.assertIn("latest points to newer 0.10.0", message)
        self.assertEqual(retries, 0)

    def test_existing_historical_recovery_accepts_newer_latest_after_verification(self):
        message, retries, verifications = self.reconcile(disposition="existing", historical=True, latest="0.10.0")
        self.assertIn("Existing publication verified", message)
        self.assertIn("latest is 0.10.0", message)
        self.assertEqual((retries, verifications), (0, 1))
        message, _, _ = self.reconcile(disposition="existing", historical=True, identity_code=1)
        self.assertIn("signature or certificate identity", message)


if __name__ == "__main__":
    unittest.main()
