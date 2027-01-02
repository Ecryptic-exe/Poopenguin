"""The score renderer can always use its new template if caching fails."""

from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import Image


def load_template(path: Path) -> Image.Image | None:
    try:
        with Image.open(path, formats=("WEBP",)) as cached:
            return cached.convert("RGBA")
    except (OSError, ValueError):
        # A missing cache and a truncated file both need a new template.
        return None


def store_template(path: Path, image: Image.Image) -> None:
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            image.save(stream, format="WEBP", lossless=True)
        # Concurrent renders must never see a half-written WebP.
        temporary.replace(path)
    except OSError:
        if temporary is not None:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
