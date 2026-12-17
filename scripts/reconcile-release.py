#!/usr/bin/env python3
"""Check public npm publication state without credentials or registry writes."""

import base64
import hashlib
from importlib import import_module
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep

verify_release = import_module("verify-release")

# The 12-minute step also runs two 10-second version checks. Leave 30 seconds
# for overhead and budget one complete uncached check before starting a poll.
CHECK_BUDGET = 670
FETCH_TIMEOUT = 12
PROVENANCE_TIMEOUT = 25
POLL_RESERVE = 3 * FETCH_TIMEOUT + PROVENANCE_TIMEOUT

REGISTRY = "https://registry.npmjs.org"
PROVENANCE = "https://slsa.dev/provenance/v1"
REPOSITORY = "https://github.com/lkjsxc/lava89lib"
WORKFLOW = ".github/workflows/lava89lib-publish.yml"
HISTORICAL = (
    "0.2.0", "f0a8ffbcb2eacea7c3165b0a8f24469cbec39c1ef43a5402f0924bde19e263d3",
    "refs/heads/main", "bd3974ec1bb2f64e98d217950b72104193065489",
)

# npm's pinned distribution includes this Sigstore verifier and its TUF bootstrap root.
# Fulcio OID 1.3.6.1.4.1.57264.1.13 is Source Repository Digest (DER UTF8String).
VERIFY_BUNDLE = r"""
const [modulePath, bundlePath, identity, commit] = process.argv.slice(2);
const { createVerifier } = require(modulePath);
const { readFileSync } = require('node:fs');
(async () => {
  let verifier;
  try {
    verifier = await createVerifier({
      certificateIssuer: 'https://token.actions.githubusercontent.com',
      certificateIdentityURI: identity,
      certificateOIDs: { '1.3.6.1.4.1.57264.1.13': '\x0c\x28' + commit },
      tlogThreshold: 1,
      ctLogThreshold: 1,
      retry: { retries: 0 },
    });
  } catch (error) {
    console.error(error.message);
    process.exitCode = 75;
    return;
  }
  verifier.verify(JSON.parse(readFileSync(bundlePath, 'utf8')));
})().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
"""


class Pending(Exception):
    """The registry or Sigstore trust root may become available on retry."""


def fetch_json(path, response):
    try:
        result = subprocess.run([
            "curl", "-q", "--silent", "--show-error", "--proto", "=https", "--connect-timeout", "5",
            "--max-time", "10", "--max-filesize", "1048576", "--header", "Cache-Control: no-cache",
            "--output", response, "--write-out", "%{http_code}", REGISTRY + path,
        ], stdout=subprocess.PIPE, text=True, timeout=FETCH_TIMEOUT)
    except subprocess.TimeoutExpired as error:
        raise Pending(f"Timed out reading {path}") from error
    status = result.stdout
    if result.returncode or status in ("404", "408", "429") or re.fullmatch(r"5[0-9][0-9]", status):
        raise Pending(f"npm endpoint {path} unavailable (HTTP {status or 'unknown'})")
    verify_release.require(status == "200", f"Unexpected npm HTTP {status} for {path}")
    try:
        body = json.loads(response.read_text(), object_pairs_hook=verify_release.json_object)
    except json.JSONDecodeError as error:
        raise Pending(f"Incomplete JSON at {path}") from error
    if not isinstance(body, dict):
        raise Pending(f"Incomplete JSON object at {path}")
    return body


def verify_registry_bytes(metadata, version, sha512, shasum):
    dist = metadata.get("dist")
    if not isinstance(dist, dict):
        raise Pending("Incomplete npm distribution metadata")
    fields = (metadata.get("version"), dist.get("integrity"), dist.get("shasum"))
    if not all(isinstance(field, str) for field in fields):
        raise Pending("Incomplete npm distribution metadata")
    if (not re.fullmatch(r"sha512-[A-Za-z0-9+/]{86}==", dist["integrity"])
            or not re.fullmatch(r"[0-9a-f]{40}", dist["shasum"])):
        raise Pending("Incomplete npm distribution hashes")
    integrity = "sha512-" + base64.b64encode(sha512).decode("ascii")
    verify_release.require(fields == (version, integrity, shasum),
                           "Registry version or bytes differ from the verified tarball")


def verify_provenance(doc, bundle_path, version, sha512, ref, commit):
    attestations = doc.get("attestations")
    if not isinstance(attestations, list):
        raise Pending("npm provenance is pending")
    bundles = [entry.get("bundle") for entry in attestations
               if isinstance(entry, dict) and entry.get("predicateType") == PROVENANCE]
    if not bundles:
        raise Pending("npm provenance is pending")
    verify_release.require(len(bundles) == 1 and isinstance(bundles[0], dict), "Invalid npm provenance bundle")
    bundle = bundles[0]
    bundle_path.write_text(json.dumps(bundle))
    npm_root = Path(shutil.which("npm")).resolve().parents[1]
    try:
        result = subprocess.run([
            "node", "-", npm_root / "node_modules/sigstore", bundle_path, f"{REPOSITORY}/{WORKFLOW}@{ref}", commit,
        ], input=VERIFY_BUNDLE, text=True, timeout=PROVENANCE_TIMEOUT)
    except subprocess.TimeoutExpired as error:
        raise Pending("Timed out verifying npm provenance") from error
    if result.returncode == 75:
        raise Pending("Could not obtain the Sigstore trusted root")
    verify_release.require(result.returncode == 0, "npm provenance signature or certificate identity failed verification")

    envelope = bundle["dsseEnvelope"]
    verify_release.require(envelope["payloadType"] == "application/vnd.in-toto+json", "Unexpected provenance payload type")
    statement = json.loads(base64.b64decode(envelope["payload"], validate=True), object_pairs_hook=verify_release.json_object)
    subject = [{"name": f"pkg:npm/lava89lib@{version}", "digest": {"sha512": sha512.hex()}}]
    verify_release.require(statement["_type"] == "https://in-toto.io/Statement/v1"
                           and statement["predicateType"] == PROVENANCE and statement["subject"] == subject,
                           "Signed npm provenance subject differs from the verified tarball")
    definition = statement["predicate"]["buildDefinition"]
    workflow = {"repository": REPOSITORY, "path": WORKFLOW, "ref": ref}
    source = {"uri": f"git+{REPOSITORY}@{ref}", "digest": {"gitCommit": commit}}
    verify_release.require(definition["externalParameters"]["workflow"] == workflow
                           and source in definition["resolvedDependencies"], "Signed npm provenance source differs")


def verify_latest(tags, version, disposition):
    latest = tags.get("latest")
    if not isinstance(latest, str) or not re.fullmatch(verify_release.VERSION, latest):
        raise Pending("npm latest dist-tag is missing or is not canonical stable SemVer")
    if latest == version:
        return latest
    if tuple(map(int, latest.split("."))) < tuple(map(int, version.split("."))):
        raise Pending(f"npm latest still points to {latest}, expected {version}")
    verify_release.require(disposition == "existing", f"npm latest points to newer {latest}, expected {version}")
    return latest


def reconcile(archive, version, digest, disposition, ref, commit):
    started = monotonic()
    verify_release.require(disposition in ("attempted", "existing"), "Missing publish disposition")
    verify_release.require(re.fullmatch(verify_release.VERSION, version)
                           and re.fullmatch(r"[0-9a-f]{40}", commit), "Invalid release identity")
    verify_release.verify_archive(archive, version, digest)
    with archive.open("rb") as stream:
        sha512 = hashlib.file_digest(stream, "sha512").digest()
    with archive.open("rb") as stream:
        shasum = hashlib.file_digest(stream, "sha1").hexdigest()
    # This exact pre-gate release already has an authenticated facade publication.
    if disposition == "existing" and (version, digest) == HISTORICAL[:2]:
        ref, commit = HISTORICAL[2:]

    with TemporaryDirectory() as temp:
        response = Path(temp) / "npm.json"
        bundle_path = Path(temp) / "provenance.json"
        provenance_verified = False
        # Aim for a final observation at ten minutes. A slightly late wake
        # is fine only if the full check still fits the budget.
        deadline = started + 600
        last_start = started + CHECK_BUDGET - POLL_RESERVE
        max_attempts = 22
        for attempt in range(1, max_attempts + 1):
            if monotonic() > last_start:
                break
            try:
                metadata = fetch_json(f"/lava89lib/{version}", response)
                verify_registry_bytes(metadata, version, sha512, shasum)
                if not provenance_verified:
                    attestations = fetch_json(f"/-/npm/v1/attestations/lava89lib@{version}", response)
                    verify_provenance(attestations, bundle_path, version, sha512, ref, commit)
                    provenance_verified = True
                latest = verify_latest(fetch_json("/-/package/lava89lib/dist-tags", response), version, disposition)
                outcome = "Publication verified" if disposition == "attempted" else "Existing publication verified"
                print(f"{outcome} for lava89lib@{version}: bytes and provenance match, npm latest is {latest}")
                return
            except Pending as error:
                print(f"Attempt {attempt}: {error}", file=sys.stderr)
                remaining = deadline - monotonic()
                if attempt == max_attempts or remaining <= 0:
                    break
                sleep(min(10 * attempt, 30, remaining))
    raise ValueError(f"Could not verify publication completion for lava89lib@{version}")


if __name__ == "__main__":
    try:
        archive, *args = sys.argv[1:]
        reconcile(Path(archive), *args)
    except (ValueError, OSError, subprocess.SubprocessError, KeyError, TypeError) as error:
        sys.exit(str(error))
