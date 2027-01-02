"""Best 50 templates are optional, including on a first run or after cleanup."""

from unittest.mock import patch

from PIL import Image

from chuni_penguin.renderers.b50_cache import load_template, store_template


def test_fresh_and_damaged_templates(tmp_path):
    location = tmp_path / "b50" / "image.webp"
    assert load_template(location) is None
    with Image.new("RGBA", (16, 16), "#116699") as first:
        store_template(location, first)
        assert load_template(location).tobytes() == first.tobytes()
        location.write_bytes(location.read_bytes()[:12])
        assert load_template(location) is None
        store_template(location, first)
        assert load_template(location).tobytes() == first.tobytes()


def test_write_failure_leaves_prior_template_intact(tmp_path):
    location = tmp_path / "b50" / "image.webp"
    with Image.new("RGBA", (16, 16), "#113355") as first:
        store_template(location, first)
        before = location.read_bytes()
        with patch.object(Image.Image, "save", side_effect=OSError):
            store_template(location, first)
        assert location.read_bytes() == before
        assert list(location.parent.iterdir()) == [location]
        # A file at the intended directory makes it unwritable on every platform.
        store_template(location / "nested.webp", first)
        assert first.getpixel((1, 1)) == (17, 51, 85, 255)
