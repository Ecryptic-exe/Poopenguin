import importlib
import json
import os
from unittest.mock import AsyncMock, Mock, patch

import pytest

from chuni_penguin.application.credentials import read_env_file
from chuni_penguin.config import Config
from chuni_penguin.utils import monkey

TEXT = "qwen/qwen3-8b"
VISION = "qwen3-vl-4b-instruct"
URL = "http://localhost:1234/v1"


@pytest.fixture
def env_file(tmp_path, monkeypatch):
    for key in ("LM_STUDIO_BASE_URL", "LM_STUDIO_MODEL", "LM_STUDIO_VISION_MODEL"):
        monkeypatch.delenv(key, raising=False)
    path = tmp_path / "bionic.fixture.env"
    path.write_text(
        "TOKEN=synthetic-token\nBOT_COGS_EXTRA=poopenguin.ai_cog\n"
        f"LM_STUDIO_BASE_URL={URL}\nLM_STUDIO_MODEL={TEXT}\n"
        f"LM_STUDIO_VISION_MODEL={VISION}\nBIONIC_PRELOAD=1\n",
        encoding="utf-8",
    )
    return path


def test_preload_is_an_explicit_literal_setting(env_file):
    assert read_env_file(env_file).get("BIONIC_PRELOAD") == "1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change,should_start",
    [
        ("", True),
        ("chuni_penguin.legacy_b.ai_cog", True),
        ("disabled", False),
        ("opt-out", False),
        ("no-ai", False),
        ("unavailable", True),
    ],
)
async def test_bootstrap_before_login_without_blocking_other_cogs(
    env_file, monkeypatch, change, should_start
):
    with patch.object(monkey, "patch_all"):
        launcher = importlib.import_module("launcher")
    data = env_file.read_text(encoding="utf-8")
    if change == "disabled":
        data += "BOT_COGS_DISABLED=chuni_penguin.cogs.poopenguin.ai_cog\n"
    elif change == "opt-out":
        data = data.replace("BIONIC_PRELOAD=1", "BIONIC_PRELOAD=0")
    elif change == "no-ai":
        data = data.replace("poopenguin.ai_cog", "poopenguin.messages_cog")
    elif change.startswith("chuni_penguin."):
        data = data.replace("poopenguin.ai_cog", change)
    env_file.write_text(data, encoding="utf-8")
    events = []

    async def prepare(url, text, vision):
        assert (url, text, vision) == (URL, TEXT, VISION)
        events.append("prepare")
        if change == "unavailable":
            msg = "sensitive details"
            raise OSError(msg)
        return "http://127.0.0.1:1235/v1"

    async def login(settings, token):
        events.append(os.environ["LM_STUDIO_BASE_URL"])

    log = Mock()
    monkeypatch.setattr(launcher, "logger", log)
    monkeypatch.setattr(launcher, "get_config", lambda: Config.from_mapping({}))
    monkeypatch.setattr(launcher, "prepare_bionic", prepare)
    monkeypatch.setattr(launcher, "run_bot", login)
    await launcher.startup(env_file=env_file)
    if should_start:
        expected = URL if change == "unavailable" else "http://127.0.0.1:1235/v1"
        assert events == ["prepare", expected]
    else:
        assert events == [URL]
    assert read_env_file(env_file)["LM_STUDIO_BASE_URL"] == URL
    assert "sensitive details" not in str(log.mock_calls)


@pytest.mark.asyncio
@pytest.mark.parametrize("existing", [(), (TEXT,), (VISION,), (TEXT, VISION)])
async def test_load_only_missing_models_and_reuse_running_server(monkeypatch, existing):
    from chuni_penguin.application import bionic

    instances = dict.fromkeys(existing)
    started = []
    running = bool(existing)
    port = 1235 if running else 1234

    async def cli(*args, **kwargs):
        nonlocal running
        if args == ("daemon", "status", "--json"):
            return '{"status":"running","isDaemon":false}'
        if args == ("server", "status", "--json"):
            return json.dumps({"running": running, "port": port})
        if args[:2] == ("server", "start"):
            assert args[2:] == ("--port", "1234", "--bind", "127.0.0.1")
            assert not running
            running = True
            return ""
        if args == ("ps", "--json"):
            return json.dumps([{"identifier": k} for k in instances])
        assert running and args[0] == "load"
        name = args[1]
        assert name not in instances
        assert args[2:] == (
            "--identifier",
            name,
            "--gpu",
            "0.40" if name == TEXT else "off",
            "--context-length",
            "8192",
            "--parallel",
            "1",
        )
        instances[name] = True
        started.append(name)
        return ""

    monkeypatch.setattr(bionic, "_lms", cli)
    monkeypatch.setattr(bionic, "_api_models", AsyncMock(return_value={TEXT, VISION}))
    result = await bionic.prepare_bionic(URL, TEXT, VISION)
    assert result == f"http://127.0.0.1:{port}/v1"
    assert started == [model for model in (TEXT, VISION) if model not in existing]
    assert set(instances) == {TEXT, VISION}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "state",
    [
        "",
        '{"status":"stopped"}',
        '{"status":"starting"}',
        '{"status":"running","isDaemon":true}',
    ],
)
async def test_no_desktop_skips_preload_and_continues_to_login(
    env_file, monkeypatch, state
):
    from chuni_penguin.application import bionic

    with patch.object(monkey, "patch_all"):
        launcher = importlib.import_module("launcher")
    login = AsyncMock()
    status = AsyncMock(side_effect=[state])
    monkeypatch.setattr(launcher, "get_config", lambda: Config.from_mapping({}))
    monkeypatch.setattr(launcher, "run_bot", login)
    monkeypatch.setattr(bionic, "_lms", status)
    with patch.object(os, "startfile", create=True) as start:
        await launcher.startup(env_file=env_file)
    start.assert_not_called()
    status.assert_awaited_once_with("daemon", "status", "--json")
    login.assert_awaited_once()
    assert os.environ["LM_STUDIO_BASE_URL"] == URL


@pytest.mark.asyncio
async def test_api_listing_alone_is_not_proof_of_preload(monkeypatch):
    from chuni_penguin.application import bionic

    monkeypatch.setattr(bionic, "_api_models", AsyncMock(return_value={TEXT, VISION}))
    monkeypatch.setattr(
        bionic,
        "_lms",
        AsyncMock(
            side_effect=[
                '{"status":"running","isDaemon":false}',
                '{"running":true,"port":1234}',
                "[]",
                "",
                "",
                "[]",
            ]
        ),
    )
    with pytest.raises(bionic.BionicError, match="loaded"):
        await bionic.prepare_bionic(URL, TEXT, VISION)


@pytest.mark.asyncio
async def test_nonlocal_address_never_launches_an_app(monkeypatch):
    from chuni_penguin.application import bionic

    cli = AsyncMock()
    monkeypatch.setattr(bionic, "_lms", cli)
    with pytest.raises(bionic.BionicError):
        await bionic.prepare_bionic("http://example.org:9000/v1", TEXT, VISION)
    cli.assert_not_awaited()
