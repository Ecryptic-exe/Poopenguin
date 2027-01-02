"""Offline release checks. Run with the locked Python 3.14 environment and -I -S -B.

This is an allowlist for the 2027.1 player feature set, not a general pytest
replacement. No real login, bot startup, network requests or live services.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import runpy
import sys
import tempfile
import tomllib
from collections import Counter
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
VERSION = "2027.1"
PLAYER_SUITES = [
    "account_all30",
    "account_state",
    "all30_offline",
    "alias_learning",
    "alias_legacy_conflicts",
    "analysis_audit",
    "analysis_card",
    "analysis_command",
    "analysis_controls",
    "analysis_data",
    "analysis_engine",
    "analysis_entrypoints",
    "analysis_help",
    "analysis_lib",
    "analysis_mix",
    "analysis_navigation",
    "analysis_plot",
    "analysis_rec",
    "analysis_reference",
    "b50_delivery",
    "b50_cache",
    "bionic_startup",
    "chart_analysis",
    "chart_archive",
    "chart_card_recovery",
    "chart_data_integration",
    "chart_http_cache",
    "chart_identity",
    "chart_identity_routes",
    "chart_layers",
    "chart_locator",
    "chart_reference_links",
    "chart_results",
    "chart_reviews",
    "command_registration_shapes",
    "custom_justice",
    "dailyupdate",
    "dismiss",
    "distribution_service",
    "distribution_ui",
    "explicit_song_id",
    "identity_source_guards",
    "interaction_response",
    "jackets",
    "language_parity",
    "maintenance",
    "mate_missing_song",
    "mate_update",
    "mixed_scores",
    "mixed_score_ui",
    "net_account_routes",
    "net_account_state",
    "net_auth",
    "net_player_routes",
    "net_profile",
    "net_record_page",
    "net_result_paging",
    "net_song_cache",
    "net_song_card",
    "net_sync",
    "net_workflow",
    "observed_rates",
    "phase1",
    "player_guide",
    "player_journeys",
    "processing",
    "rating_bot_routes",
    "review_background",
    "review_ui",
    "score_history",
    "sdvx_projection",
    "search_modal_lifetime",
    "search_recovery",
    "select_ui",
    "song_discovery",
    "song_lookup",
    "song_requery",
    "song_variant_discovery",
    "tsaibee_catalog",
    "tsaibee_statistics",
    "release_catalog",
    "release_net",
    "release_analysis",
    "release_layers",
    "release_package",
    "net_queued_write",
    "sync_publication",
    "voice_translation_merge",
]
UPSTREAM = [
    "border",
    "chart_view",
    "overpower",
    "rating",
    "song_details",
    "song_details_boundaries",
    "song_details_data",
]

# Other selected tests in these files use a local test double. The shared ctx
# below is an exception. It actually instantiates a bot and runs setup_hook.
BOT_FIXTURES = {
    "test_account_all30.py",
    "test_language_parity.py",
    "test_maintenance.py",
    "test_score_history.py",
    "upstream/test_song_details_boundaries.py",
}
EXCLUSIONS = {
    "test_interaction_response.py::test_bot_does_not_read_interaction_settings_twice": "Bot construction",
    "test_interaction_response.py::test_prefix_context_still_loads_settings": "Bot construction",
    "test_phase1.py::test_startup_required_commands_and_safe_defaults": "Bot construction",
    "test_phase1.py::test_optional_b_modules_load_without_registration_or_network": "Bot construction",
    "test_dailyupdate.py::test_cog_registers_shared_hybrid_command_and_optional_date": "Bot construction",
    "test_dismiss.py::test_real_discord_dismiss_uses_message_webhook_for_both_visibilities": "Discord Client construction",
    "test_distribution_service.py::test_expired_source_survives_outage_and_shutdown_with_original_date": "legacy worker process",
    "test_distribution_service.py::test_expired_plot_is_redrawn_from_the_newer_archived_view": "legacy worker process",
}
AUDITS = (
    ("check_public_sources", ()),
    ("audit_chart_identity", ("--check",)),
    ("audit_analysis", ("--check",)),
    ("evaluate_analysis", ()),
)
PREVIEWS = (
    ("render_analysis_examples", ()),
    ("render_analysis_preview", ()),
    ("render_player_samples", ()),
)


def validate_context():
    if not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode):
        message = "Use python -I -S -B -X utf8 workspace/check_release.py"
        raise SystemExit(message)
    if Path.cwd().resolve() != ROOT or sys.version_info < (3, 14):
        message = "Run in the release root with Python 3.14 or newer."
        raise SystemExit(message)
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = [d.get("version") for d in lock["package"] if d["name"] == project["name"]]
    if project["version"] != VERSION or locked != [VERSION]:
        message = "Unexpected release version or lock file."
        raise SystemExit(message)
    if sys.prefix == sys.base_prefix:
        message = "Use an isolated virtual environment with the locked test and rating dependencies."
        raise SystemExit(message)
    site_lib = (
        Path(sys.prefix) / "Lib/site-packages"
        if os.name == "nt"
        else Path(sys.prefix)
        / f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages"
    )
    if not site_lib.is_dir():
        message = "This environment has no installed packages."
        raise SystemExit(message)
    # -S skips editable mappings, user packages, and third-party .pth startup hooks.
    sys.path[:0] = [str(ROOT), str(ROOT / "packages/httpx-aiohttp/src")]
    sys.path.append(str(site_lib))


def verify_paths():
    packages = {
        "tests",
        "workspace",
        "chuni_penguin",
        "dbutils",
        "vendor",
        "penguin",
        "httpx_aiohttp",
    }
    files = {
        name: Path(module.__file__).resolve()
        for name, module in sys.modules.items()
        if name.partition(".")[0] in packages and getattr(module, "__file__", None)
    }
    if not files or any(not path.is_relative_to(ROOT) for path in files.values()):
        message = "Project modules came from a different tree."
        raise SystemExit(message)
    print(
        "Local modules",
        len(files),
        files.get("chuni_penguin.ui.entrypoints", files.get("chuni_penguin")),
        flush=True,
    )


def isolate(folder):
    required = {
        "PATH",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "PROGRAMFILES",
        "COMSPEC",
        "PROCESSOR_ARCHITECTURE",
        "PATHEXT",
        "NUMBER_OF_PROCESSORS",
    }
    for key in list(os.environ):
        if key.upper() not in required:
            del os.environ[key]
    for key in (
        "HOME",
        "USERPROFILE",
        "TEMP",
        "TMP",
        "TMPDIR",
        "APPDATA",
        "LOCALAPPDATA",
        "XDG_CACHE_HOME",
        "MPLCONFIGDIR",
    ):
        os.environ[key] = str(folder)
    os.environ.update(
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        MPLBACKEND="Agg",
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
    )
    tempfile.tempdir = str(folder)

    def local(path):
        if isinstance(path, int):
            return True
        if path is None:
            return False
        name = os.fsdecode(path)
        if name.startswith("file:"):
            url, _, query = name.partition("?")
            if not url.startswith("file:///") or query != "mode=ro":
                return False
            return Path.from_uri(url).resolve().is_relative_to(folder)
        return Path(name).resolve().is_relative_to(folder)

    def deny(reason):
        raise PermissionError(reason)

    def audit(event, args):
        if event == "open":
            path, _, flags = args
            if flags & (
                os.O_CREAT | os.O_WRONLY | os.O_RDWR | os.O_TRUNC | os.O_APPEND
            ) and not local(path):
                deny("Write outside the temporary directory")
            if isinstance(path, (str, bytes)) and Path(
                os.fsdecode(path)
            ).name.casefold() in {
                ".env",
                "bot.ini",
                "credentials",
                "secrets.json",
                ".vault.key",
            }:
                deny("Private configuration")
        elif event in {
            "os.remove",
            "os.rename",
            "os.link",
            "os.symlink",
            "os.mkdir",
            "os.rmdir",
            "os.chmod",
        }:
            if not local(args[0]) or (
                event in {"os.rename", "os.link", "os.symlink"} and not local(args[1])
            ):
                deny("File operation outside the temporary directory")
        elif event in {
            "subprocess.Popen",
            "os.startfile",
            "os.system",
            "socket.getaddrinfo",
            "socket.gethostbyname",
            "socket.gethostbyaddr",
            "socket.sendto",
        }:
            deny(event)
        elif event in {"socket.connect", "socket.bind"}:
            # The Windows event loop creates a local socket pair for wakeups.
            if not (isinstance(args[1], tuple) and args[1][0] in {"127.0.0.1", "::1"}):
                deny(event)
        elif (
            event == "sqlite3.connect" and args[0] != ":memory:" and not local(args[0])
        ):
            deny("Database outside the temporary directory")

    sys.addaudithook(audit)


def disabled(*_args, **_kwargs):
    message = (
        "This offline check prohibits client construction, login and live requests."
    )
    raise RuntimeError(message)


@contextlib.contextmanager
def offline():
    import discord

    from chuni_penguin.config import Config, use_config

    with contextlib.ExitStack() as stack:
        stack.enter_context(use_config(Config.from_mapping({})))
        for name in ("__new__", "start", "run", "login"):
            stack.enter_context(patch.object(discord.Client, name, disabled))
        from chuni_penguin.bot import ChuniBot

        stack.enter_context(patch.object(ChuniBot, "setup_hook", disabled))
        for method in ("sock_connect", "create_connection", "create_datagram_endpoint"):
            stack.enter_context(patch.object(asyncio.BaseEventLoop, method, disabled))
        verify_paths()
        yield
        verify_paths()


class Collection:
    def __init__(self):
        self.cases = []
        self.excluded = []

    def pytest_collection_modifyitems(self, config, items):
        keep, skip = [], []
        for item in items:
            path = item.path.relative_to(ROOT / "tests").as_posix()
            test = item.nodeid.removeprefix("tests/").partition("[")[0]
            reason = EXCLUSIONS.get(test)
            if path in BOT_FIXTURES and "ctx" in item.fixturenames:
                reason = "Bot fixture from test_panels"
            if reason:
                self.excluded.append((item.nodeid, reason))
                skip.append(item)
            else:
                keep.append(item)
        config.hook.pytest_deselected(items=skip)
        items[:] = keep

    def pytest_runtest_logreport(self, report):
        if report.when == "call" or report.outcome != "passed":
            self.cases.append((report.nodeid, report.outcome))


def tests(folder, selected):
    import pytest

    collector = Collection()
    files = [f"tests/test_{name}.py" for name in PLAYER_SUITES]
    files.extend(f"tests/upstream/test_{name}.py" for name in UPSTREAM)
    if selected:
        files = [p for p in files if Path(p).stem[5:] in selected]
    options = [
        "-q",
        "--capture=sys",
        "--tb=short",
        "--assert=plain",
        "--basetemp",
        str(folder / "tests"),
        "-p",
        "no:cacheprovider",
        "-p",
        "no:faulthandler",
        "-p",
        "no:logging",
        "-p",
        "pytest_asyncio.plugin",
    ]
    status = pytest.main(options + files, plugins=[collector])
    counts = Counter(state for _, state in collector.cases)
    excluded = Counter(reason for _, reason in collector.excluded)
    print(
        json.dumps(
            {"files": len(files), "outcomes": counts, "excluded": excluded},
            sort_keys=True,
        )
    )
    if not counts["passed"] or set(counts) != {"passed"}:
        return status or 1
    return status


def replay(modules):
    for name, options in modules:
        print("Checking", name, flush=True)
        with patch.object(sys, "argv", [name, *options]):
            runpy.run_module("workspace." + name, run_name="__main__")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=("tests", "data", "previews"))
    parser.add_argument(
        "--only", nargs="+", choices=[*PLAYER_SUITES, *UPSTREAM], metavar="SUITE"
    )
    args = parser.parse_args()
    check = args.check
    if args.only and check != "tests":
        parser.error("--only requires tests")
    validate_context()
    print("Poopenguin", VERSION, "Python", sys.version.split()[0], check, flush=True)
    with tempfile.TemporaryDirectory(prefix=".pp-qa-", dir=ROOT) as tmp:
        folder = Path(tmp).resolve()
        if folder.parent != ROOT or not folder.name.startswith(".pp-qa-"):
            message = "Unexpected temporary directory"
            raise SystemExit(message)
        isolate(folder)
        with offline():
            if check == "tests":
                return tests(folder, args.only)
            replay(AUDITS if check == "data" else PREVIEWS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
