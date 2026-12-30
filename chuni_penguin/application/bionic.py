"""Optionally preload local models in an already running Bionic desktop."""

import asyncio
import json
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp

from chuni_penguin.cogs import DEFAULT_EXTENSIONS
from chuni_penguin.config import CogsConfig
from chuni_penguin.logging import logger


class BionicError(Exception):
    """A startup diagnostic safe to show in the terminal."""


def ai_enabled(cogs: CogsConfig) -> bool:
    spec = next(s for s in DEFAULT_EXTENSIONS if s.key == "poopenguin.ai_cog")
    names = {spec.key, spec.module, *spec.aliases}
    return bool(names & (cogs.extra | cogs.enabled)) and names.isdisjoint(cogs.disabled)


async def _lms(*args: str) -> str:
    exe = Path.home() / ".lmstudio" / "bin" / "lms.exe"
    if not exe.is_file():
        msg = "Cannot find .lmstudio/bin/lms.exe. Check the Bionic installation."
        raise BionicError(msg)
    process = await asyncio.create_subprocess_exec(
        str(exe),
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        async with asyncio.timeout(120 if args[0] == "load" else 12):
            output, _ = await process.communicate()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode:
        if args[:2] == ("daemon", "status"):
            return ""
        msg = f"lms {args[0]} failed (exit {process.returncode}). Check Bionic."
        raise BionicError(msg)
    return output.decode("utf-8-sig", errors="replace")


async def _desktop_running() -> bool:
    # Check status once. Other lms commands may start a local backend on demand.
    raw = await _lms("daemon", "status", "--json")
    state = json.loads(raw) if raw else {}
    return (
        isinstance(state, dict)
        and state.get("status") == "running"
        and state.get("isDaemon") is False
    )


async def _server_port(port: int) -> int:
    async def status() -> dict:
        state = json.loads(await _lms("server", "status", "--json"))
        if not isinstance(state, dict):
            msg = "Unexpected Bionic server status."
            raise BionicError(msg)
        return state

    state = await status()
    if state.get("running") is False:
        logger.info("Starting Bionic loopback API", port=port)
        # The desktop app can start the API itself between status and start.
        try:
            await _lms("server", "start", "--port", str(port), "--bind", "127.0.0.1")
        except BionicError:
            state = await status()
            if not state.get("running"):
                raise
        else:
            state = await status()
    actual = state.get("port")
    if not state.get("running") or type(actual) is not int or not 1 <= actual <= 65535:
        msg = "Bionic did not report a running API on a valid port."
        raise BionicError(msg)
    if actual != port:
        logger.warning(
            "Using the running Bionic API for this session",
            configured=port,
            actual=actual,
        )
    return actual


async def _loaded() -> set[str]:
    rows = json.loads(await _lms("ps", "--json"))
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        msg = "Unexpected lms ps response."
        raise BionicError(msg)
    return {row["identifier"] for row in rows if isinstance(row.get("identifier"), str)}


async def _api_models(url: str) -> set[str]:
    async with (
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session,
        session.get(f"{url}/models", allow_redirects=False) as response,
    ):
        response.raise_for_status()
        data = await response.json()
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        msg = "Invalid Bionic /v1/models response."
        raise BionicError(msg)
    return {
        row["id"]
        for row in rows
        if isinstance(row, dict) and isinstance(row.get("id"), str)
    }


async def prepare_bionic(base_url: str, text: str, vision: str) -> str:
    """Keep the original endpoint when the desktop has not been opened manually."""
    url = urlsplit(base_url)
    if (
        url.scheme != "http"
        or url.hostname not in {"localhost", "127.0.0.1"}
        or not url.port
        or url.path.rstrip("/") != "/v1"
        or url.username is not None
        or url.query
        or url.fragment
    ):
        msg = (
            "Bionic preload requires a local HTTP URL such as http://localhost:1234/v1."
        )
        raise BionicError(msg)
    if any(not name or name.startswith("-") for name in (text, vision)):
        msg = "Check LM_STUDIO_MODEL and LM_STUDIO_VISION_MODEL."
        raise BionicError(msg)
    if not await _desktop_running():
        logger.info("Bionic desktop is not running. Skipping model preload.")
        return base_url
    port = await _server_port(url.port)
    active_url = f"http://127.0.0.1:{port}/v1"
    loaded = await _loaded()
    # Split the text model across CPU/GPU and run vision layers on CPU.
    for model, gpu in ((text, "0.40"), (vision, "off")):
        if model in loaded:
            continue
        logger.info("Loading Bionic model", model=model, gpu=gpu)
        await _lms(
            "load",
            model,
            "--identifier",
            model,
            "--gpu",
            gpu,
            "--context-length",
            "8192",
            "--parallel",
            "1",
        )
        loaded.add(model)
    expected = {text, vision}
    if not expected <= await _loaded():
        msg = "Both models must be loaded. Check Bionic model IDs and available memory."
        raise BionicError(msg)
    if not expected <= await _api_models(active_url):
        msg = "The Bionic API does not list the configured model IDs."
        raise BionicError(msg)
    logger.info("Bionic ready", port=port, text_model=text, vision_model=vision)
    return active_url
