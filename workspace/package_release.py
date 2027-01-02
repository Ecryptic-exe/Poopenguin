"""Verify the reviewed v2027.1 file list and rebuild a local, reproducible ZIP."""

from __future__ import annotations

import argparse
import hashlib
import re
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
NAME = "PP-UI-full-v2027.1"
MANIFEST = "docs/evidence/release-files.sha256"
SKIP_DIRS = {
    ".git",
    ".idea",
    ".venv",
    "__pycache__",
    "dist",
    ".pytest_cache",
    ".ruff_cache",
}
SKIP_NAMES = {"bot.ini", ".env", "secrets.json", "credentials", ".vault.key"}
SKIP_TYPES = {".db", ".sqlite", ".sqlite3", ".log", ".pyc", ".key", ".pfx"}


def source(root, name):
    relative = PurePosixPath(name)
    if (
        not relative.parts
        or relative.is_absolute()
        or relative.as_posix() != name
        or ":" in name
        or "\\" in name
        or any(
            part in {"..", "."}
            or part.casefold() in SKIP_DIRS
            or part.rstrip(". ") != part
            for part in relative.parts
        )
        or relative.name.casefold() in SKIP_NAMES
        or relative.suffix.casefold() in SKIP_TYPES
    ):
        raise ValueError(name)
    path = root.joinpath(*relative.parts)
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError(name)
    return path


def verified(root):
    # Only read files on the reviewed list. In particular do not walk a
    # developer's runtime directories or include extra files in the ZIP.
    manifest = source(root, MANIFEST).read_bytes()
    seen = {MANIFEST.casefold()}
    count = 0
    for line in manifest.decode("utf-8").splitlines():
        digest, sep, name = line.partition("  ")
        if (
            not sep
            or not re.fullmatch("[0-9a-f]{64}", digest)
            or name.casefold() in seen
        ):
            raise ValueError(name)
        seen.add(name.casefold())
        data = source(root, name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(name)
        count += 1
        yield name, data
    if not count:
        message = "Empty release manifest."
        raise ValueError(message)
    yield MANIFEST, manifest


def archive(root, output):
    # Exclusive creation prevents replacing a prior build or a user file.
    count = 0
    with output.open("xb") as stream:
        try:
            with zipfile.ZipFile(stream, "w") as zf:
                for name, data in verified(root):
                    item = zipfile.ZipInfo(
                        f"{NAME}/{name}", date_time=(2027, 1, 2, 0, 0, 0)
                    )
                    item.create_system = 3
                    item.external_attr = 0o100644 << 16
                    zf.writestr(
                        item, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6
                    )
                    count += 1
        except BaseException:
            stream.close()
            output.unlink(missing_ok=True)
            raise
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--build", action="store_true", help="Create a new ZIP under dist"
    )
    args = parser.parse_args()
    if not args.build:
        total = sum(1 for _ in verified(ROOT))
        print(NAME, "verified", total - 1, "files plus the manifest")
        return
    folder = ROOT / "dist"
    if folder.resolve() != folder:
        raise ValueError(folder)
    folder.mkdir(exist_ok=True)
    output = folder / (NAME + ".zip")
    count = archive(ROOT, output)
    with output.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    print(output.name, count, "entries", digest)


if __name__ == "__main__":
    main()
