#!/usr/bin/env python3
"""Validate the facade release descriptor and the exact npm tarball it pins."""

import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile

VERSION = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
UPSTREAM = "lkjsxc/lava89"
PACKAGE_REPOSITORY = {"type": "git", "url": "git+https://github.com/lkjsxc/lava89lib.git"}
PACKAGE_FILES = {
    "CHANGELOG.md", "LICENSE", "NOTICE", "README.md", "THIRD_PARTY_NOTICES.txt",
    "example/index.html", "example/main.js", "index.d.ts", "index.js",
    "lava89_engine.js", "lava89_engine_bg.wasm", "package.json", "worker.js",
}

CONSENT_FILES = {"example/consent.js", "example/h.js", "example/ledger.js"}
NIP19_FILES = {"nip19.js", "nip19.d.ts"}
PRE_NIP19 = {"0.2.0", "0.2.1", "0.3.0", "0.4.0"}
READ_FILES = {f"read/{name}" for name in (
    "client.js", "index.d.ts", "index.js", "lava89_engine.js", "lava89_engine_bg.wasm", "worker.js")}
PRE_READ = PRE_NIP19 | {"0.5.0"}
PRE_TILES = {"0.2.0", "0.2.1"}
TILES_FILES = {"tiles/LICENSE", "tiles/NOTICE"} | {
    f"tiles/{module}.{suffix}"
    for module in ("index", "geometry", "layout", "layout-edge", "layout-parse", "layout-presentation", "resize")
    for suffix in ("js", "d.ts")
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def json_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def git(*args):
    return subprocess.check_output(["git", *args], text=True, timeout=30).rstrip("\n")


def release_descriptor(event, ref, protected, deleted, default_branch, input_version):
    require(protected == "true" and deleted == "false", "Release ref must be protected and present")
    if event == "push":
        tag_match = re.fullmatch(f"refs/tags/v({VERSION})", ref)
        require(tag_match, "Release tag must be refs/tags/v<stable SemVer>")
        version = tag_match[1]
        git("merge-base", "--is-ancestor", "HEAD", f"refs/remotes/origin/{default_branch}")
    else:
        require(event == "workflow_dispatch" and ref == f"refs/heads/{default_branch}",
                "Dispatch must use the protected default branch")
        version = input_version
    require(re.fullmatch(VERSION, version), "Expected canonical stable SemVer")

    # Read the descriptor and gitlink from the checked-out commit.
    descriptor_path = f"releases/{version}.json"
    descriptor_entry = git("ls-tree", "HEAD", "--", descriptor_path)
    require(descriptor_entry.startswith("100644 blob "), "Expected a committed release descriptor")
    descriptor = json.loads(git("show", f"HEAD:{descriptor_path}"), object_pairs_hook=json_object)
    fixed = {
        "version": version, "repository": UPSTREAM,
        "tag": f"lava89lib-v{version}", "tarball": f"lava89lib-{version}.tgz",
    }
    require(isinstance(descriptor, dict) and descriptor.keys() == fixed.keys() | {"commit", "sha256"},
            "Unexpected release descriptor fields")
    for key, value in fixed.items():
        require(descriptor[key] == value, f"Release descriptor {key} does not match {value}")
    commit = descriptor["commit"]
    digest = descriptor["sha256"]
    require(isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}", commit),
            "Expected a full upstream commit SHA")
    require(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest),
            "Expected a lowercase tarball SHA-256")
    require(git("ls-tree", "HEAD", "--", "source") == f"160000 commit {commit}\tsource",
            "Release descriptor commit does not match the source gitlink")
    repo_url = f"https://github.com/{UPSTREAM}.git"
    require(git("config", "--blob", "HEAD:.gitmodules", "--get", "submodule.source.url") == repo_url,
            "Unexpected source submodule URL")

    tag_ref = f'refs/tags/{descriptor["tag"]}'
    remote = git("ls-remote", "--exit-code", repo_url, tag_ref, tag_ref + "^{}")
    tags = {ref_name: sha for sha, ref_name in (line.split("\t") for line in remote.splitlines())}
    require(tag_ref in tags and tags.get(tag_ref + "^{}", tags[tag_ref]) == commit,
            "Upstream release tag does not point to the descriptor commit")
    return descriptor


def verify_archive(archive, version, expected_digest):
    require(archive.name == f"lava89lib-{version}.tgz", "Unexpected tarball basename")
    with archive.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == expected_digest,
                "Tarball SHA-256 does not match the committed descriptor")

    # List members without extracting files. Require a single archive of ordinary
    # files with no extended headers, aliases, duplicate paths or hidden members.
    expected = PACKAGE_FILES if version in PRE_TILES else PACKAGE_FILES | TILES_FILES
    if version not in PRE_TILES and version != "0.3.0":
        expected = expected | CONSENT_FILES
    if version not in PRE_NIP19:
        expected = expected | NIP19_FILES
    if version not in PRE_READ:
        expected = expected | READ_FILES
    seen = set()
    end = 0
    with gzip.open(archive, "rb") as contents, tarfile.open(fileobj=contents, mode="r:") as package:
        for member in package:
            filename = member.name.removeprefix("package/")
            require(member.name == f"package/{filename}" and filename in expected,
                    f"Unexpected tarball entry: {member.name!r}")
            require(member.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and member.size > 0,
                    f"Expected a nonempty regular file: {member.name!r}")
            require(filename not in seen, f"Duplicate tarball entry: {member.name!r}")
            require(member.offset == end and member.offset_data == end + tarfile.BLOCKSIZE,
                    f"Unexpected extended tar header: {member.name!r}")
            seen.add(filename)
            end = member.offset_data + (member.size + 511) // 512 * 512
            if filename == "package.json":
                require(member.size <= 65536, "package.json exceeds 64 KiB")
                metadata = json.load(package.extractfile(member), object_pairs_hook=json_object)
                verify_package(metadata, version)
        require(seen == expected, f"Missing tarball entries: {sorted(expected - seen)}")
        contents.seek(end)
        padding = contents.read(65537)
        require(1024 <= len(padding) <= 65536 and len(padding) % 512 == 0 and not any(padding),
                "Unexpected tarball data after the final member")


def verify_package(metadata, version):
    require(isinstance(metadata, dict) and metadata.get("name") == "lava89lib"
            and metadata.get("version") == version and metadata.get("repository") == PACKAGE_REPOSITORY,
            "Package name, version or repository does not match the release")
    if version not in PRE_TILES:
        nip19 = {} if version in PRE_NIP19 else {
            "./nip19": {"types": "./nip19.d.ts", "import": "./nip19.js"}}
        read = {} if version in PRE_READ else {
            "./read": {"types": "./read/index.d.ts", "import": "./read/index.js"}}
        require(metadata.get("exports") == {
            **nip19,
            **read,
            ".": {"types": "./index.d.ts", "import": "./index.js"},
            "./tiles": {"types": "./tiles/index.d.ts", "import": "./tiles/index.js"},
            "./worker.js": "./worker.js",
            "./lava89_engine.js": "./lava89_engine.js",
            "./lava89_engine_bg.wasm": "./lava89_engine_bg.wasm",
        }, "Unexpected lava89lib package exports")
    scripts = metadata.get("scripts", {})
    require(isinstance(scripts, dict) and scripts.keys() <= {"build"}, "Unexpected package scripts")
    require(metadata.get("publishConfig", {"access": "public"}) == {"access": "public"}
            and metadata.get("private", False) is False, "Unexpected package publishing configuration")
    for field in ("dependencies", "optionalDependencies", "peerDependencies",
                  "bundleDependencies", "bundledDependencies"):
        require(field not in metadata, f"Unexpected package field: {field}")


def pin_smoke_tarball(example, archive, version, digest):
    verify_archive(archive, version, digest)
    manifest_path = example / "package.json"
    lock_path = example / "package-lock.json"
    manifest = json.loads(manifest_path.read_text(), object_pairs_hook=json_object)
    lock = json.loads(lock_path.read_text(), object_pairs_hook=json_object)
    packages = lock["packages"]
    pinned = manifest["dependencies"]["lava89lib"]
    require(pinned == packages[""]["dependencies"]["lava89lib"]
            == packages["node_modules/lava89lib"]["resolved"], "Example package and lock disagree")
    with archive.open("rb") as stream:
        encoded = base64.b64encode(hashlib.file_digest(stream, "sha512").digest()).decode("ascii")
    local = f"file:{archive.resolve()}"
    manifest["dependencies"]["lava89lib"] = local
    packages[""]["dependencies"]["lava89lib"] = local
    packages["node_modules/lava89lib"] = {"version": version, "resolved": local, "integrity": "sha512-" + encoded}
    manifest_path.write_text(json.dumps(manifest) + "\n")
    lock_path.write_text(json.dumps(lock) + "\n")


if __name__ == "__main__":
    try:
        command, *args = sys.argv[1:]
        if command == "resolve":
            descriptor = release_descriptor(*args)
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                for key in ("version", "repository", "tag", "tarball", "sha256"):
                    print(f"{key}={descriptor[key]}", file=output)
        elif command == "archive":
            path, version, digest = args
            verify_archive(Path(path), version, digest)
        elif command == "smoke-lock":
            example, path, version, digest = args
            pin_smoke_tarball(Path(example), Path(path), version, digest)
        else:
            raise ValueError(f"Unknown command: {command}")
    except (ValueError, KeyError, OSError, EOFError, subprocess.SubprocessError, tarfile.TarError) as error:
        sys.exit(str(error))
