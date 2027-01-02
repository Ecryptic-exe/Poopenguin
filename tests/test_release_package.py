"""The package is an exact allowlist and never picks up a local runtime."""

import hashlib
from zipfile import ZipFile

import pytest

from workspace.package_release import MANIFEST, NAME, archive, verified


def prepare(root, names):
    path = root / MANIFEST
    path.parent.mkdir(parents=True)
    body = "離線示例".encode("utf-8")
    (root / "說明.md").write_bytes(body)
    prefix = hashlib.sha256(body).hexdigest() + "  "
    path.write_text(
        "".join(prefix + name + "\n" for name in names), encoding="utf-8", newline="\n"
    )


def test_approved_files_only_and_repeatable(tmp_path):
    prepare(tmp_path, ["說明.md"])
    (tmp_path / "runtime.txt").write_bytes(b"not part of the release")
    a, b = tmp_path / "a.zip", tmp_path / "b.zip"
    assert archive(tmp_path, a) == archive(tmp_path, b) == 2
    assert a.read_bytes() == b.read_bytes()
    with ZipFile(a) as zf:
        assert zf.namelist() == [NAME + "/說明.md", NAME + "/" + MANIFEST]
    with pytest.raises(FileExistsError):
        archive(tmp_path, a)
    assert a.read_bytes() == b.read_bytes()


def test_drift_does_not_leave_a_broken_package(tmp_path):
    prepare(tmp_path, ["說明.md"])
    (tmp_path / "說明.md").write_bytes(b"other")
    target = tmp_path / "bad.zip"
    with pytest.raises(ValueError):
        archive(tmp_path, target)
    assert not target.exists()


@pytest.mark.parametrize(
    "name",
    [
        "../file",
        ".env",
        "bot.ini",
        "old.db",
        "dist/tmp",
        "說明.md",
        "docs/evidence/release-files.sha256",
    ],
)
def test_invalid_entries_are_not_read(tmp_path, name):
    prepare(tmp_path, ["說明.md", name])
    with pytest.raises(ValueError):
        list(verified(tmp_path))
