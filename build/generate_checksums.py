"""Check Data Package resource hashes and generate the candidate checksum index."""

import argparse
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INDEX = "CHECKSUMS-SHA256.txt"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    package = json.loads((ROOT / "datapackage.json").read_text(encoding="utf-8"))
    hashes = {}
    for resource in package["resources"]:
        name = resource["path"]
        data = (ROOT / name).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if name in hashes or resource["hash"] != f"sha256:{digest}" or resource["bytes"] != len(data):
            raise SystemExit(f"Duplicate resource path or hash/size mismatch: {name}")
        hashes[name] = digest
    for name in (
        "CITATION.cff", "manifest.json", "project_metadata.json", "project_identity.json",
        "supersession_registry.json", "provenance.generated.json", "catalog.jsonld",
        "ro-crate-metadata.json", "datapackage.json", "DATA_DICTIONARY.md",
    ):
        hashes[name] = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
    expected = "".join(f"{hashes[name]}  {name}\n" for name in sorted(hashes)).encode("utf-8")
    path = ROOT / INDEX
    if args.check:
        if path.read_bytes() != expected:
            raise SystemExit(f"Stale checksum index: {INDEX}")
    else:
        path.write_bytes(expected)
    print(f"Verified SHA-256 and generated index for {len(hashes)} candidate files.")


if __name__ == "__main__":
    main()
