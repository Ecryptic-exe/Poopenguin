import asyncio
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
from io import BytesIO
from time import monotonic
from weakref import WeakKeyDictionary

import httpx
from discord.ext import commands
from PIL import Image

from chuni_penguin.database import Chart

from .chart_locator import ChartLocator, locate_chart

_MAX_PIXELS = 12_000_000
_MAX_LAYER_BYTES = 16 * 1024 * 1024
_MAX_CACHE_BYTES = 64 * 1024 * 1024
_MAX_ENTRIES = 32
_TTL = 900
_ERROR = "Failed to fetch chart view. Please try again later."
# A cancelled asyncio waiter cannot stop a running native WebP decode.
_decoder = ThreadPoolExecutor(max_workers=1, thread_name_prefix="chart-view")


@dataclass(frozen=True, slots=True)
class ChartLayers:
    locator: ChartLocator
    background: bytes
    objects: bytes
    bars: bytes


@dataclass(frozen=True, slots=True)
class _Rendered:
    layers: ChartLayers
    jpeg: bytes
    expires: float

    @property
    def weight(self) -> int:
        raw = self.layers
        return len(raw.background) + len(raw.objects) + len(raw.bars) + len(self.jpeg)


@dataclass(slots=True)
class _Pending:
    task: asyncio.Task[_Rendered]
    waiters: int = 0


class _Cache:
    def __init__(self):
        self.ready: OrderedDict[ChartLocator, _Rendered] = OrderedDict()
        self.pending: dict[ChartLocator, _Pending] = {}
        self.slots = asyncio.Semaphore(2)

    def remember(self, result: _Rendered) -> None:
        if result.weight > _MAX_CACHE_BYTES:
            return
        self.ready[result.layers.locator] = result
        while (
            len(self.ready) > _MAX_ENTRIES
            or sum(item.weight for item in self.ready.values()) > _MAX_CACHE_BYTES
        ):
            self.ready.popitem(last=False)


_caches: WeakKeyDictionary[httpx.AsyncClient, _Cache] = WeakKeyDictionary()


def invalidate_chart_cache(client: httpx.AsyncClient) -> None:
    cache = _caches.pop(client, None)
    if cache is not None:
        cache.ready.clear()
        for pending in cache.pending.values():
            pending.task.cancel()


def compose_chart_view(bg: bytes, data: bytes, bar: bytes) -> BytesIO:
    """Flatten static WebPs at their original coordinates on opaque black."""
    output = BytesIO()
    try:
        with ExitStack() as stack:
            canvas = None
            for raw in (bg, data, bar):
                if (
                    len(raw) > _MAX_LAYER_BYTES
                    or raw[:4] != b"RIFF"
                    or raw[8:12] != b"WEBP"
                    or int.from_bytes(raw[4:8], "little") + 8 != len(raw)
                ):
                    raise commands.CommandError(_ERROR)
                with Image.open(BytesIO(raw), formats=["WEBP"]) as layer:
                    if (
                        layer.width * layer.height > _MAX_PIXELS
                        or max(layer.size) > 65_500
                        or layer.n_frames != 1
                        or layer.is_animated
                        or (canvas is not None and layer.size != canvas.size)
                    ):
                        raise commands.CommandError(_ERROR)
                    if canvas is None:
                        canvas = stack.enter_context(
                            Image.new("RGB", layer.size, "black")
                        )
                    layer.load()
                    canvas.paste(layer, mask=layer if layer.mode == "RGBA" else None)
            assert canvas is not None
            for quality in (92, 85, 75):
                output.seek(0)
                output.truncate()
                canvas.save(output, format="JPEG", quality=quality)
                if output.tell() <= 10 * 1024 * 1024:
                    output.seek(0)
                    return output
            raise commands.CommandError(_ERROR)
    except (
        OSError,
        ValueError,
        SyntaxError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as exc:
        raise commands.CommandError(_ERROR) from exc


async def _download(client: httpx.AsyncClient, url: str) -> bytes:
    async with client.stream(
        "GET",
        url,
        follow_redirects=False,
        headers={"Cache-Control": "no-cache, no-store"},
    ) as response:
        mime = response.headers.get("content-type", "").partition(";")[0]
        if response.status_code != 200 or mime.strip().lower() != "image/webp":
            raise commands.CommandError(_ERROR)
        content = BytesIO()
        async for chunk in response.aiter_bytes():
            if content.tell() + len(chunk) > _MAX_LAYER_BYTES:
                raise commands.CommandError(_ERROR)
            content.write(chunk)
        length = response.headers.get("content-length")
        if (
            length is not None
            and "content-encoding" not in response.headers
            and length.strip() != str(content.tell())
        ):
            raise commands.CommandError(_ERROR)
        return content.getvalue()


async def _load(
    client: httpx.AsyncClient, key: ChartLocator, cache: _Cache
) -> _Rendered:
    async with cache.slots:
        try:
            async with asyncio.timeout(18), asyncio.TaskGroup() as group:
                bg = group.create_task(_download(client, key.background_url))
                data = group.create_task(_download(client, key.objects_url))
                bar = group.create_task(_download(client, key.bars_url))
        except (ExceptionGroup, TimeoutError) as exc:
            raise commands.CommandError(_ERROR) from exc

        layers = ChartLayers(key, bg.result(), data.result(), bar.result())
        image = await asyncio.get_running_loop().run_in_executor(
            _decoder, compose_chart_view, layers.background, layers.objects, layers.bars
        )
        with image:
            return _Rendered(layers, image.getvalue(), monotonic() + _TTL)


async def _fetch(client: httpx.AsyncClient, chart: Chart, *, mirror: bool) -> _Rendered:
    key = locate_chart(chart, mirror=mirror)
    cache = _caches.get(client)
    if cache is None:
        cache = _caches[client] = _Cache()
    hit = cache.ready.get(key)
    if hit is not None:
        if hit.expires > monotonic():
            cache.ready.move_to_end(key)
            return hit
        del cache.ready[key]

    pending = cache.pending.get(key)
    if pending is None:
        pending = _Pending(asyncio.create_task(_load(client, key, cache)))
        cache.pending[key] = pending
    pending.waiters += 1
    try:
        result = await asyncio.shield(pending.task)
        if key not in cache.ready and _caches.get(client) is cache:
            cache.remember(result)
        return result
    finally:
        pending.waiters -= 1
        if not pending.waiters:
            del cache.pending[key]
            if not pending.task.done():
                pending.task.cancel()
                await asyncio.gather(pending.task, return_exceptions=True)


async def fetch_chart_layers(
    client: httpx.AsyncClient, chart: Chart, *, mirror: bool = False
) -> ChartLayers:
    return (await _fetch(client, chart, mirror=mirror)).layers


async def fetch_chart_view(
    client: httpx.AsyncClient, chart: Chart, *, mirror: bool = False
) -> BytesIO:
    return BytesIO((await _fetch(client, chart, mirror=mirror)).jpeg)
