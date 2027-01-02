"""Serialize the real hybrid commands with a local registry and no Discord client."""

import re
from types import SimpleNamespace
from unittest.mock import Mock

import discord
import pytest
from discord import app_commands

from chuni_penguin.cogs import help as manual
from chuni_penguin.cogs import media_voice
from chuni_penguin.ui.help_manual import build_command_page


def local_registry(translator=None):
    cogs = {}
    tree = SimpleNamespace(
        allowed_contexts=app_commands.AppCommandContext(),
        allowed_installs=app_commands.AppInstallationType(),
        translator=translator,
        add_command=Mock(),
        remove_command=Mock(),
    )

    async def set_translator(value):
        tree.translator = value

    async def add_cog(cog):
        cogs[cog.qualified_name] = cog

    tree.set_translator = set_translator
    return SimpleNamespace(
        tree=tree,
        add_cog=add_cog,
        get_cog=cogs.get,
        remove_cog=cogs.pop,
        add_command=Mock(),
        remove_command=Mock(),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("voice_first", [False, True])
async def test_help_and_voice_keep_their_localizations_in_either_order(voice_first):
    registry = local_registry()
    tree = registry.tree
    order = (media_voice, manual) if voice_first else (manual, media_voice)
    for extension in order:
        await extension.setup(registry)

    voice = registry.get_cog("MediaVoice")
    commands = {cmd.name: cmd for cmd in voice.get_commands()}
    tree.get_command = lambda name: commands[name].app_command
    ctx = SimpleNamespace(clean_prefix="!", bot=registry)
    payloads = {}
    for name, command in commands.items():
        row = await command.app_command.get_translated_payload(tree, tree.translator)
        payloads[name] = row
        for item in [row, *row["options"]]:
            labels = item["description_localizations"]
            assert labels["en-US"] == labels["en-GB"]
            for locale in ("zh-TW", "zh-CN"):
                assert re.search(r"[\u3400-\u9fff]", labels[locale])
        for option in row["options"]:
            assert set(option["name_localizations"]) == {"zh-TW", "zh-CN"}
        en = build_command_page(ctx, command, "english")
        zh = build_command_page(ctx, command, "chinese")
        assert not re.search(r"[\u3400-\u9fff]", en.description)
        assert re.search(r"[\u3400-\u9fff]", zh.description)

    play = payloads["play"]
    assert "播放清單" in play["description_localizations"]["zh-TW"]
    assert "播放列表" in play["description_localizations"]["zh-CN"]
    assert play["options"][0]["name"] == "query"
    assert play["options"][0]["name_localizations"] == {
        "zh-TW": "連結或關鍵字",
        "zh-CN": "链接或关键词",
    }
    picker = commands["ttslang"].app_command.get_parameter("language")
    assert picker.choices[4].name_localizations[discord.Locale.taiwan_chinese] == "日文"
    localized = await picker.choices[2].get_translated_payload_for_locale(
        tree.translator, discord.Locale.chinese
    )
    assert localized["name"] == "粤语" and localized["value"] == "zh-hk"
    language = payloads["ttslang"]["options"][0]
    assert language["name_localizations"] == {"zh-TW": "語言", "zh-CN": "语言"}
    assert [c["value"] for c in language["choices"]] == [
        "auto",
        "zh-tw",
        "zh-hk",
        "en",
        "ja",
        "ko",
    ]
    assert language["choices"][2] == {
        "value": "zh-hk",
        "name": "Cantonese",
        "name_localizations": {"zh-TW": "粵語", "zh-CN": "粤语"},
    }

    help_row = await manual.help_slash.get_translated_payload(tree, tree.translator)
    assert help_row["description_localizations"]["zh-TW"] == "查看指令與用法。"
    unrelated = app_commands.Choice(
        name=app_commands.locale_str("Cantonese"), value="zh-hk"
    )
    assert await unrelated.get_translated_payload(tree.translator) == {
        "name": "Cantonese",
        "value": "zh-hk",
    }

    if voice_first:
        await manual.teardown(registry)
        row = await commands["play"].app_command.get_translated_payload(
            tree, tree.translator
        )
        assert "播放列表" in row["description_localizations"]["zh-CN"]
    registry.remove_cog("MediaVoice")
    await media_voice.teardown(registry)
    if not voice_first:
        assert (
            await manual.help_slash.get_translated_payload(tree, tree.translator)
            == help_row
        )
        await manual.teardown(registry)
    assert tree.translator is None


@pytest.mark.asyncio
async def test_help_and_voice_leave_an_unrelated_translator_in_place():
    existing = app_commands.Translator()
    registry = local_registry(existing)
    await manual.setup(registry)
    await media_voice.setup(registry)
    assert registry.tree.translator is existing
    registry.remove_cog("MediaVoice")
    await media_voice.teardown(registry)
    await manual.teardown(registry)
    assert registry.tree.translator is existing
