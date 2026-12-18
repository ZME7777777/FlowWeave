"""Generate and check build identities from the reviewed immutable source lock.

Run with --write after advancing source.lock.json, then review and commit the
result together with the archive and passing Runtime contract evidence.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

from fetch_source import _load_lock


def baseline_assets(root: Path) -> dict[Path, str]:
    directory = root / "infra/openhands"
    lock = _load_lock(directory / "source.lock.json")
    archive_name = Path(lock["archive_url"]).name
    archive = directory / "vendor" / archive_name
    if hashlib.sha256(archive.read_bytes()).hexdigest() != lock["archive_sha256"]:
        raise RuntimeError("locked vendor archive digest mismatch")
    identities = {
        "VERSION": lock["package_version"],
        "UPSTREAM_BASE_COMMIT": lock["upstream_base_commit"],
        "SOURCE_COMMIT": lock["source_commit"],
        "SOURCE_ARCHIVE_SHA256": lock["archive_sha256"],
    }
    domain = root / "services/platform/src/flowweave/shared/domain/openhands.py"
    text = domain.read_text()
    for key, value in identities.items():
        text, count = re.subn(
            rf'^OPENHANDS_{key} = "[^"]+"$',
            f'OPENHANDS_{key} = "{value}"',
            text,
            flags=re.M,
        )
        if count != 1:
            raise RuntimeError(f"missing platform identity: {key}")
    result = {domain: text}
    probe = directory / "contract_check.py"
    text = probe.read_text()
    for key, value in {
        "VERSION": lock["package_version"],
        "UPSTREAM_BASE": lock["upstream_base_commit"],
        "SOURCE_COMMIT": lock["source_commit"],
        "SOURCE_ARCHIVE_SHA256": lock["archive_sha256"],
    }.items():
        text, count = re.subn(
            rf'^EXPECTED_{key} = (?:"[^"\n]+"|\(\n    "[^"\n]+"\n\))',
            f'EXPECTED_{key} = "{value}"',
            text,
            flags=re.M,
        )
        if count != 1:
            raise RuntimeError(f"missing probe identity: {key}")
    result[probe] = text
    dockerfile = directory / "Dockerfile"
    text = dockerfile.read_text()
    text = re.sub(r"openhands-source-[0-9a-f]{40}\.tar\.gz", archive_name, text)
    text = re.sub(
        r'(OPENHANDS_BUILD_GIT_(?:SHA|REF)=")[0-9a-f]{40}("?)',
        lambda m: m[1] + lock["source_commit"] + m[2],
        text,
    )
    text = re.sub(
        r"expected='[^']+'; packages=",
        f"expected='{lock['package_version']}'; packages=",
        text,
    )
    result[dockerfile] = text
    result[directory / "openhands-source-provenance.json"] = (
        json.dumps(
            {
                "schema_version": 1,
                "build_input": lock,
                "source_archive_sha256": lock["archive_sha256"],
                "source_root": "/opt/openhands-source",
                "overlays": {},
            },
            indent=2,
        )
        + "\n"
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    stale = []
    for path, expected in baseline_assets(root).items():
        if path.read_text() != expected:
            stale.append(str(path.relative_to(root)))
            if args.write:
                path.write_text(expected)
    if stale and not args.write:
        raise SystemExit(
            "OpenHands baseline assets are stale; run sync_baseline.py --write: "
            + ", ".join(stale)
        )
    print("OpenHands source lock and generated build identities agree")


if __name__ == "__main__":
    main()
