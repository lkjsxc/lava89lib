#!/usr/bin/env python3
"""Check the matrix against an immutable app snapshot without editing source/."""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
APP = "a5669e5b076103aaf93fef0fc8285dc6f9a5af39"
BASE = f"https://github.com/lkjsxc/lava89/blob/{APP}/"
EXTRA = ROOT / "tests/nip34.rs"


def parse(snapshot, table, base):
    tests = {}
    for line in (ROOT / "releases" / table).read_text().splitlines():
        if not line.startswith("| ") or line.startswith(("| NIP ", "| ---")):
            continue
        nip, status, library, source, witness, limit = line.strip("| ").split(" | ")
        if not re.fullmatch("[A-Z0-9]{2}", nip) or nip in tests:
            raise ValueError(f"Invalid or duplicate NIP {nip}")
        if status not in {"supported", "partial"} or not library or not limit:
            raise ValueError(f"Incomplete scope for {nip}")
        link = re.fullmatch(r"\[[^]]+\]\(([^)]+)\)", source)
        test = re.fullmatch(r"\[`([\w:]+)`\]\(([^)]+)#L([1-9]\d*)\)", witness)
        if not link or not test:
            raise ValueError(f"Malformed links for {nip}")
        name, path, number = test.groups()

        def pinned(url):
            if not url.startswith(base + "crates/") or ".." in url:
                raise ValueError(f"Unpinned link for {nip}")
            return snapshot / url[len(base):]

        if not pinned(link[1]).is_file():
            raise ValueError(f"Missing source for {nip}")
        file = EXTRA if path == "../tests/nip34.rs" else pinned(path)
        declaration = file.read_text().splitlines()[int(number) - 1]
        if f"fn {name.split('::')[-1]}(" not in declaration:
            raise ValueError(f"Stale test link for {nip}")
        tests[nip] = name
    if not tests:
        raise ValueError("Empty matrix")
    return tests


def check(snapshot, candidate):
    repo = candidate or ROOT / "source"
    revision = APP
    if candidate:
        revision = subprocess.check_output(
            ["git", "-C", repo, "rev-parse", "HEAD"], text=True
        ).strip()
    archive = snapshot.parent / "app.tar"
    subprocess.run(["git", "-C", repo, "archive", revision, "-o", archive], check=True)
    subprocess.run(["tar", "-xf", archive, "-C", snapshot], check=True)
    tests = parse(snapshot, "nips.md", BASE)
    if candidate:
        # Keep historical release claims pinned. Check the two candidate rows
        # and rerun all unchanged witnesses on the same candidate snapshot.
        base = f"https://github.com/lkjsxc/lava89/blob/{revision}/"
        updates = parse(snapshot, "nips-candidate.md", base)
        if set(updates) != {"01", "42"} or not updates.keys() <= tests.keys():
            raise ValueError("Expected candidate witnesses for NIP-01 and NIP-42")
        tests.update(updates)
    shutil.copyfile(EXTRA, snapshot / "crates/lava89-core/tests/nip34.rs")
    for key in ("CARGO_BUILD_JOBS", "RUST_TEST_THREADS"):
        os.environ.setdefault(key, "4")
    names = sorted(set(tests.values()))
    run = subprocess.run(["cargo", "test", "--locked", "--workspace", "--quiet", "--no-fail-fast", "--", "--format=pretty", "--exact", *names],
                         cwd=snapshot, text=True, stdout=subprocess.PIPE)
    passed = set(re.findall(r"^test ([\w:]+) \.\.\. ok$", run.stdout, re.M))
    missing = [nip for nip, name in tests.items() if name not in passed]
    if run.returncode or missing:
        print(run.stdout[-2000:], file=sys.stderr)
        raise ValueError(f"cargo exit {run.returncode}, missing NIPs {missing}")
    print(f"complete: {len(tests)}/{len(tests)} rows, {len(passed)}/{len(names)} tests at {revision}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", type=Path, metavar="LAVA89")
    args = parser.parse_args()
    try:
        with TemporaryDirectory() as temp:
            snapshot = Path(temp) / "app"
            snapshot.mkdir()
            check(snapshot, args.candidate)
    except (ValueError, IndexError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"failed: {error}")
