"""Keep public aggregate selection separate from personal NET controls."""

from types import SimpleNamespace

import pytest

from chuni_penguin.ui.panel import PanelSession


@pytest.mark.parametrize("provider", ["mixed", "lib", "rec"])
def test_public_provider_never_becomes_a_player_account(provider):
    command = SimpleNamespace(qualified_name="rating_chart")
    ctx = SimpleNamespace(
        command=command,
        author=SimpleNamespace(id=11),
        interaction=SimpleNamespace(namespace=SimpleNamespace(source=provider)),
    )
    analysis = PanelSession(ctx)
    assert not analysis.obsolete_source
    assert analysis.route.source == "net"
    for name in ("account", "score", "b50", "recent", "sync"):
        command.qualified_name = name
        assert PanelSession(ctx).obsolete_source


@pytest.mark.asyncio
async def test_translated_rating_options_stay_separate_from_the_score_entry():
    import discord

    from chuni_penguin.cogs.chunithm.rating_analysis import RatingAnalysisCog
    from chuni_penguin.cogs.help import HelpTranslator
    from chuni_penguin.ui.entrypoints import score_entry

    tree = discord.app_commands.CommandTree(
        SimpleNamespace(http=None, _connection=SimpleNamespace(_command_tree=None))
    )
    for command in (RatingAnalysisCog.rating_chart, score_entry):
        tree.add_command(command)
    translator = HelpTranslator()
    personal = await score_entry.get_translated_payload(tree, translator)
    assert [o["name"] for o in personal["options"]] == ["query"]
    payload = await RatingAnalysisCog.rating_chart.get_translated_payload(
        tree, translator
    )
    parameters = {o["name"]: o for o in payload["options"]}
    assert set(parameters) == {"song", "difficulty", "detailed", "source"}
    assert [c["value"] for c in parameters["source"]["choices"]] == [
        "mixed",
        "lib",
        "rec",
    ]
    for language in ("zh-TW", "en-US"):
        rendered = {
            k: p["description_localizations"][language] for k, p in parameters.items()
        }
        assert all(0 < len(s) <= 100 for s in rendered.values())
        assert all(hint in rendered["source"] for hint in ("Chunilib", "Chunirec"))
        assert "MASTER" in rendered["difficulty"]
        assert "SS" in rendered["detailed"] and "MAX" in rendered["detailed"]
