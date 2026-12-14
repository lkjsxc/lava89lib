#!/usr/bin/env python3
"""Offline release contract tests. Run with Python 3, PyYAML and the runner CLI tools."""

import base64
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest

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
        self.assertEqual(publish["needs"], "verify")
        self.assertEqual(publish["environment"], "npm-publish")
        self.assertNotIn("checkout", str(publish["steps"]))
        download = next(step["with"] for step in publish["steps"]
                        if step.get("uses", "").startswith("actions/download-artifact@"))
        self.assertEqual(download["artifact-ids"], "${{ needs.verify.outputs.artifact_id }}")
        self.assertEqual(download["digest-mismatch"], "error")

    def test_ci_pins_wasm_and_smokes_the_build_version(self):
        steps = WORKFLOWS["ci.yml"]["jobs"]["build-and-smoke"]["steps"]
        wasm = next(step["run"] for step in steps if "wasm-bindgen" in step.get("name", ""))
        self.assertRegex(wasm, r"sha256=[a-f0-9]{64}")
        self.assertIn('sha256sum --check --strict', wasm)
        self.assertNotIn(".sha256sum", wasm)
        self.assertIn("--locked", next(step["run"] for step in steps if "Cargo lockfile" in step.get("name", "")))
        smoke = steps[-1]["run"]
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
        script = WORKFLOWS["ci.yml"]["jobs"]["build-and-smoke"]["steps"][-1]["run"]
        result = subprocess.run(["bash", "-c", script], cwd=example, env=self.env,
                                capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.splitlines(), ["install", "--no-save", "--package-lock=false",
                                                       "../dist/lava89lib-12.34.56.tgz", "run", "smoke"])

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

    def verify_tarball(self, *, extra=None, link_type=None, metadata=None, omit=None, expected=None):
        path = self.work / "lava89lib-0.2.0.tgz"
        files = (
            "CHANGELOG.md", "LICENSE", "NOTICE", "README.md", "THIRD_PARTY_NOTICES.txt",
            "example/index.html", "example/main.js", "index.d.ts", "index.js",
            "lava89_engine.js", "lava89_engine_bg.wasm", "package.json", "worker.js",
        )
        manifest = {"name": "lava89lib", "version": VERSION, "repository": REPOSITORY} | (metadata or {})
        with (gzip.GzipFile(path, "wb", mtime=0) as compressed,
              tarfile.open(fileobj=compressed, mode="w", format=tarfile.USTAR_FORMAT) as archive):
            for name in files:
                if name == omit:
                    continue
                data = json.dumps(manifest).encode() if name == "package.json" else b"fixture"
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
            ["python3", VERIFY, "archive", path, VERSION, expected or hashlib.sha256(path.read_bytes()).hexdigest()],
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

    def test_rejects_lifecycle_and_manifest_mismatches(self):
        for field, value in (
            ("name", "other"), ("version", "0.2.1"), ("repository", {}),
            ("publishConfig", {"registry": "https://example.invalid"}), ("dependencies", {"other": "*"}),
            ("scripts", {"preinstall": "fixture"}), ("scripts", {"postinstall": "fixture"}),
            ("scripts", {"prepublishOnly": "fixture"}),
        ):
            with self.subTest(field=field, value=value):
                self.assertNotEqual(self.verify_tarball(metadata={field: value}).returncode, 0)

    def publish(self, responses, *, publish_code=0, sha256=None, npm_version="11.21.3"):
        # The shell step is run with a synthetic payload, no real registry or npm calls.
        payload = b"verified tarball fixture"
        (self.work / "lava89lib-0.2.0.tgz").write_bytes(payload)
        calls = self.work / "publish-args"
        calls.unlink(missing_ok=True)
        registry = self.work / "responses.json"
        registry.write_text(json.dumps(responses))
        self.mock("node", "#!/bin/sh\nprintf 'v24.24.0\\n'\n")
        self.mock("sleep", "#!/bin/sh\nexit 0\n")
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

    def test_confirmed_404_and_lost_publish_response_reconcile(self):
        result, calls = self.publish(
            [[VERSION, 404, {}], ["latest", 200, {"version": "0.1.0"}], [VERSION, None, {}],
             [VERSION, 404, {}], [VERSION, 200, {"version": VERSION}], [VERSION, 200, self.matched()]],
            publish_code=1,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Publish returned an error", result.stderr)
        self.assertEqual(calls, ["publish", "lava89lib-0.2.0.tgz", "--access", "public", "--provenance",
                                 "--ignore-scripts", "--tag", "latest", "--registry=https://registry.npmjs.org/",
                                 "--fetch-retries=0"])

    def test_reconciliation_exhausts_and_rejects_digest_or_tool_mismatch(self):
        result, calls = self.publish(
            [[VERSION, 404, {}], ["latest", 200, {"version": "0.1.0"}]] + [[VERSION, 404, {}]] * 12
        )
        self.assertIn("Could not verify", result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(calls)
        for options in ({"sha256": "0" * 64}, {"npm_version": "11.5.0"}):
            result, calls = self.publish([], **options)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
