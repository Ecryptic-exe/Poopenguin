"""Verify the actual Discord sync payload and the guild-specific prefix manual."""

import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest
from discord import app_commands
from discord.ext import commands

from chuni_penguin.ui.help_manual import build_command_page

EXTENSION = "chuni_penguin.cogs.media_voice"
HAN = re.compile(r"[\u3400-\u9fff]")


@pytest.mark.asyncio
async def test_voice_sync_separates_locales_and_preserves_choice_values(monkeypatch):
    async with commands.Bot(
        "!", intents=discord.Intents.none(), application_id=1
    ) as bot:
        # Another command can have the same parameter and choice without opting in.
        @bot.tree.command(name="example", description="Other command")
        @app_commands.describe(language="Language")
        @app_commands.choices(
            language=[app_commands.Choice(name="Cantonese", value="zh-hk")]
        )
        async def example(interaction: discord.Interaction, language: str):
            pass

        await bot.load_extension(EXTENSION)
        upload = AsyncMock(return_value=[])
        monkeypatch.setattr(bot.http, "bulk_upsert_global_commands", upload)
        await bot.tree.sync()
        payload = {row["name"]: row for row in upload.await_args.kwargs["payload"]}
        other = payload.pop("example")
        assert not other.get("description_localizations")
        assert not other["options"][0].get("name_localizations")
        assert not other["options"][0]["choices"][0].get("name_localizations")
        assert {"play", "add", "search", "tts", "ttslang"} <= payload.keys()
        for row in payload.values():
            assert not HAN.search(row["description"]), row["name"]
            for loc in ("zh-TW", "zh-CN"):
                assert HAN.search(row["description_localizations"][loc])
            for param in row["options"]:
                assert not HAN.search(param["description"])
                for loc in ("zh-TW", "zh-CN"):
                    assert HAN.search(param["name_localizations"][loc])
                    assert HAN.search(param["description_localizations"][loc])
        play = payload["play"]
        assert "playlist" in play["description"]
        assert "播放清單" in play["description_localizations"]["zh-TW"]
        assert "播放列表" in play["description_localizations"]["zh-CN"]
        assert play["options"][0]["name"] == "query"
        assert "朗讀" in payload["tts"]["description_localizations"]["zh-TW"]
        choices = payload["ttslang"]["options"][0]["choices"]
        assert [c["value"] for c in choices] == [
            "auto",
            "zh-tw",
            "zh-hk",
            "en",
            "ja",
            "ko",
        ]
        for choice in choices:
            assert not HAN.search(choice["name"])
            assert HAN.search(choice["name_localizations"]["zh-TW"])
            assert HAN.search(choice["name_localizations"]["zh-CN"])
        hk = next(c for c in choices if c["value"] == "zh-hk")
        assert hk["name"] == "Cantonese"
        assert hk["name_localizations"] == {"zh-TW": "粵語", "zh-CN": "粤语"}


@pytest.mark.asyncio
async def test_voice_help_descriptions_use_only_the_guild_language():
    async with commands.Bot("!", intents=discord.Intents.none()) as bot:
        await bot.load_extension(EXTENSION)
        ctx = SimpleNamespace(clean_prefix="!", bot=bot)
        for cmd in bot.get_cog("MediaVoice").get_commands():
            en = build_command_page(ctx, cmd, 1, 1, "english")
            zh = build_command_page(ctx, cmd, 1, 1, "chinese")
            assert not HAN.search(en.description), cmd.name
            assert not any(HAN.search(f.value) for f in en.fields)
            assert HAN.search(zh.description)
            assert en.description not in zh.description


@pytest.mark.asyncio
async def test_extension_preserves_an_existing_tree_translator():
    async with commands.Bot("!", intents=discord.Intents.none()) as bot:
        previous = app_commands.Translator()
        await bot.tree.set_translator(previous)
        await bot.load_extension(EXTENSION)
        assert bot.tree.translator is previous
        await bot.unload_extension(EXTENSION)
        assert bot.tree.translator is previous
