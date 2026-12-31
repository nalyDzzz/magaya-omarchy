"""Refresh or check the files fetched by the curl installer."""

import argparse
import hashlib
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if any checksum is stale")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    script = root / "install.sh"
    text = script.read_text(encoding="utf-8")
    start = text.index("<<'SUMS'\n") + len("<<'SUMS'\n")
    end = text.index("\nSUMS\n", start)
    files = [line.split()[1] for line in text[start:end].splitlines()]
    manifest = "\n".join(f"{hashlib.sha256((root / name).read_bytes()).hexdigest()}  {name}"
                         for name in files)
    if manifest != text[start:end]:
        if args.check:
            raise SystemExit("Installer checksums are stale. Run python3 update_checksums.py.")
        script.write_text(text[:start] + manifest + text[end:], encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
