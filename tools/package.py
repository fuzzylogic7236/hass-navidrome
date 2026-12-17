"""Create a manual install ZIP and optionally a separate private CA edition."""

import argparse
import hashlib
import json
import ssl
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "navidrome"


def build(destination: Path, pem: str | None = None):
    files = [
        p
        for p in COMPONENT.rglob("*")
        if p.is_file()
        and p.suffix in {".py", ".json", ".yaml", ".png"}
        and "__pycache__" not in p.parts
    ]
    with ZipFile(destination, "w", ZIP_DEFLATED) as archive:
        for path in sorted(files):
            archive.write(path, path.relative_to(ROOT).as_posix())
        if pem:
            archive.writestr("navidrome-ca.pem", pem)
    with ZipFile(destination) as archive:
        if (
            archive.testzip()
            or "custom_components/navidrome/manifest.json" not in archive.namelist()
        ):
            raise RuntimeError("Invalid installation archive")
    print(destination.name, hashlib.sha256(destination.read_bytes()).hexdigest())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--ca", type=Path, help="Verified public root PEM for a separate private bundle"
    )
    parser.add_argument(
        "--fingerprint",
        help="Required SHA-256 certificate fingerprint when including a CA",
    )
    args = parser.parse_args()
    version = json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))[
        "version"
    ]
    dest = ROOT / "dist"
    dest.mkdir(exist_ok=True)
    build(dest / f"navidrome-{version}.zip")
    if args.ca:
        pem = args.ca.read_text(encoding="ascii").strip()
        if "PRIVATE KEY" in pem or pem.count("-----BEGIN") != 1 or not args.fingerprint:
            parser.error(
                "Provide only one public certificate and its SHA-256 fingerprint"
            )
        der = ssl.PEM_cert_to_DER_cert(pem)
        if hashlib.sha256(der).hexdigest() != args.fingerprint.replace(":", "").lower():
            parser.error("Public root fingerprint did not match")
        build(
            dest / f"navidrome-{version}-private-ca.zip", ssl.DER_cert_to_PEM_cert(der)
        )


if __name__ == "__main__":
    main()
