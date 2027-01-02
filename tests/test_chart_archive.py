"""Offline checks using synthetic WebP layers only."""

import json
from dataclasses import asdict, replace
from hashlib import sha256
from io import BytesIO

import pytest
from PIL import Image

from chuni_penguin.services.chart_archive import load_layers, save_layers
from chuni_penguin.services.chart_locator import ChartLocator
from chuni_penguin.services.chart_view import ChartLayers


def _image(size, color, fmt="WEBP"):
    output = BytesIO()
    with Image.new("RGBA", size, color) as image:
        image.save(output, format=fmt, lossless=True)
    return output.getvalue()


def _layers(*, mirror=False):
    root = "https://sdvx.in/chunithm"
    prefix = "mrr" if mirror else "data"
    viewer = f"{root}/_/viewer.php?id=10071&diff=mst"
    locator = ChartLocator(
        song_id=2765,
        id="10071",
        difficulty="MAS",
        end_index="",
        mirror=mirror,
        viewer=viewer + ("&mrr=1" if mirror else ""),
        background_url=f"{root}/10/bg/10071bg.webp",
        objects_url=f"{root}/10/obj/{prefix}10071mst.webp",
        bars_url=f"{root}/10/bg/10071bar.webp",
    )
    return ChartLayers(
        locator=locator,
        background=_image((6, 8), "black"),
        objects=_image((6, 8), "blue" if mirror else "red"),
        bars=_image((6, 8), (255, 255, 255, 128)),
    )


def test_original_bytes_and_public_metadata_round_trip(tmp_path):
    layers = _layers()
    package = save_layers(layers, tmp_path)
    assert package.parent == tmp_path
    assert load_layers(package, expected=layers.locator) == layers
    assert load_layers(package) == layers
    manifest = json.loads((package / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["locator"] == asdict(layers.locator)
    assert tmp_path.name not in json.dumps(manifest, ensure_ascii=False)
    roles = {"background", "objects", "bars"}
    assert set(manifest["layers"]) == roles
    for role in roles:
        original = getattr(layers, role)
        metadata = manifest["layers"][role]
        assert metadata["file"] == f"{role}.webp"
        assert (package / metadata["file"]).read_bytes() == original
        assert metadata["sha256"] == sha256(original).hexdigest()
        assert metadata["size"] == len(original)
        assert (metadata["width"], metadata["height"]) == (6, 8)


def test_mirror_is_distinct_and_existing_package_is_never_replaced(tmp_path):
    normal, mirror = _layers(), _layers(mirror=True)
    first = save_layers(normal, tmp_path)
    second = save_layers(mirror, tmp_path)
    assert first != second
    with pytest.raises(FileExistsError):
        save_layers(replace(normal, objects=mirror.objects), tmp_path)
    assert load_layers(first) == normal
    assert load_layers(second) == mirror
    with pytest.raises(ValueError):
        load_layers(first, expected=mirror.locator)


@pytest.mark.parametrize(
    "bad",
    [
        b"",
        b"<html>not a chart</html>",
        _image((6, 8), "red", "PNG"),
        _image((7, 8), "red"),
    ],
)
def test_bad_input_cannot_reserve_a_key(tmp_path, bad):
    original = _layers()
    with pytest.raises(ValueError):
        save_layers(replace(original, bars=bad), tmp_path)
    assert load_layers(save_layers(original, tmp_path)) == original


def test_mixed_source_urls_are_rejected_before_export(tmp_path):
    layers = _layers()
    mixed = replace(
        layers.locator, objects_url=_layers(mirror=True).locator.objects_url
    )
    with pytest.raises(ValueError):
        save_layers(replace(layers, locator=mixed), tmp_path)


@pytest.mark.parametrize("change", ["missing", "damaged", "swapped", "other_mirror"])
def test_invalid_or_mixed_layer_files_are_rejected(tmp_path, change):
    package = save_layers(_layers(), tmp_path)
    objects, bars = package / "objects.webp", package / "bars.webp"
    if change == "missing":
        objects.unlink()
    elif change == "damaged":
        objects.write_bytes(objects.read_bytes()[:-1])
    elif change == "swapped":
        # Both images decode and have equal dimensions.
        original = objects.read_bytes()
        objects.write_bytes(bars.read_bytes())
        bars.write_bytes(original)
    else:
        objects.write_bytes(_layers(mirror=True).objects)
    with pytest.raises(ValueError):
        load_layers(package)


@pytest.mark.parametrize("change", ["path", "digest", "width", "key", "url", "role"])
def test_manifest_cannot_redirect_or_relabel_layers(tmp_path, change):
    layers = _layers()
    package = save_layers(layers, tmp_path)
    path = package / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    objects = manifest["layers"]["objects"]
    if change == "path":
        (tmp_path / "copy.webp").write_bytes(layers.objects)
        objects["file"] = "../copy.webp"
    elif change == "digest":
        objects["sha256"] = "0" * 64
    elif change == "width":
        objects["width"] += 1
    elif change == "key":
        manifest["locator"]["difficulty"] = "EXP"
    elif change == "url":
        manifest["locator"]["bars_url"] = layers.locator.background_url
    else:
        manifest["layers"]["bars"], manifest["layers"]["objects"] = (
            objects,
            manifest["layers"]["bars"],
        )
    raw = json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    path.write_bytes(raw.encode("utf-8"))
    with pytest.raises(ValueError):
        load_layers(package)


@pytest.mark.parametrize(
    ("song_id", "key", "end"), [(8000, "008", ""), (8306, "01052", "2")]
)
def test_worlds_end_keeps_exact_id_suffix_and_viewer(tmp_path, song_id, key, end):
    root = "https://sdvx.in/chunithm"
    locator = ChartLocator(
        song_id=song_id,
        id=key,
        difficulty="WE",
        end_index=end,
        mirror=False,
        viewer=None if end else f"{root}/_/viewer.php?id={key}&diff=we",
        background_url=f"{root}/end/bg/{key}bg.webp",
        objects_url=f"{root}/end/obj/data{key}end{end}.webp",
        bars_url=f"{root}/end/bg/{key}bar.webp",
    )
    layers = replace(_layers(), locator=locator)
    package = save_layers(layers, tmp_path)
    assert load_layers(package, expected=locator) == layers
    if end:
        with pytest.raises(ValueError):
            load_layers(package, expected=replace(locator, end_index=""))


def test_trusted_receipt_detects_valid_replacement_for_same_key(tmp_path):
    original = _layers()
    first = save_layers(original, tmp_path / "first")
    receipt = sha256((first / "manifest.json").read_bytes()).hexdigest()
    assert load_layers(first, manifest_sha256=receipt) == original

    changed = replace(original, objects=_image((6, 8), "green"))
    second = save_layers(changed, tmp_path / "second")
    assert load_layers(second, expected=original.locator) == changed
    with pytest.raises(ValueError):
        load_layers(second, manifest_sha256=receipt)
