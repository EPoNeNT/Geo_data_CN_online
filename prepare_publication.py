"""Prepare a disposable frontend checkout. CI commits only after all checks pass."""
import argparse
import json
from pathlib import Path
import re

from certitude_data import AVAILABILITIES, REGIONS, validate_dataset
from generate_certitude import publish_dataset
from static_publication import REPORTS, publish_json_reports


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def prepare_publication(source: Path, checkout: Path):
    target = checkout / "public" / "data"
    for path in (checkout / "public", target, target / "certitude"):
        if path.is_symlink():
            raise ValueError(f"Unexpected deployment symlink: {path}")

    cert = source / "certitude"
    manifest = read_json(cert / "manifest.json")
    version = manifest["datasetVersion"]
    if not re.fullmatch(r"\d{8}T\d{6}Z-[a-f0-9]{12}", version):
        raise ValueError("Invalid Certitude dataset version")
    scopes = [
        read_json(cert / "versions" / version / "scopes" / region / (availability + ".json"))
        for region in REGIONS for availability in AVAILABILITIES
    ]
    validate_dataset(manifest, scopes)
    reports = [(name, lambda name=name: read_json(source / name))
               for name, method in REPORTS.items() if method]
    publish_json_reports(target, reports, managed=True)
    publish_dataset(manifest, scopes, None, output_dir=target / "certitude")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    args = parser.parse_args()
    if not (args.checkout / ".git").is_dir():
        parser.error("Expected a separate frontend checkout")
    prepare_publication(Path("public/data"), args.checkout)
