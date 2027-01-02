"""Offline checks for the gallery data contract. Browser behavior is tested separately."""

import json
import re
from pathlib import Path

PREVIEW = Path(__file__).resolve().parents[1] / "preview"


def _embedded(html, name):
    match = re.search(rf"\bconst\s+{name}\s*=\s*", html)
    assert match, name
    data, end = json.JSONDecoder().raw_decode(html, match.end())
    assert html[end:].lstrip().startswith(";")
    return data


def test_gallery_keeps_bilingual_demos_and_local_attachments():
    html = (PREVIEW / "index.html").read_text(encoding="utf-8")
    samples = _embedded(html, "samples")
    assets = _embedded(html, "assets")
    for language in ("chinese", "english"):
        cards = samples[language]
        for key in (
            "song",
            "chart",
            "score",
            "compare",
            "recent",
            "b50",
            "dailyupdate",
            "account",
            "login",
            "help",
            "control",
            "rcg",
            "gacha",
            "pick",
            "ask",
            "rng",
        ):
            assert cards.get(key), (language, key)
        for key, card in cards.items():
            if file := card.get("file"):
                assert assets[file].startswith("data:image/"), (language, key, file)
        assert "NET" in json.dumps([cards["account"], cards["login"]])
        assert not any(key.startswith("mixed") for key in cards)
        # A retired source selector can survive on a secondary difficulty.
        for key, card in cards.items():
            if key.split("-")[0] in {"account", "login", "score", "scores", "b50"}:
                text = json.dumps(card, ensure_ascii=False)
                assert not re.search(
                    r"混合查分|切換紀錄|匯入|mixed_scores|mixed scores|switch records|"
                    r"chunilib|chunirec|\bimport(?:ed)?\b",
                    text,
                    re.IGNORECASE,
                ), (language, key)


def test_gallery_has_local_analysis_destination_and_legacy_bookmarks():
    html = (PREVIEW / "index.html").read_text(encoding="utf-8")
    assert (PREVIEW / "analysis.html").is_file()
    assert "analysis.html" in html
    assert "location.hash" in html
    assert re.search(r"""[?&]lang=|['"]lang['"]""", html)
    for fragment in ("mixed", "rates"):
        assert re.search(rf"""['"]#?{fragment}['"]""", html)
    assert "width=device-width" in html
    assert 'href="#bird"' in html


def test_gallery_forms_lookup_and_private_variants():
    samples = _embedded((PREVIEW / "index.html").read_text(encoding="utf-8"), "samples")
    for language, cards in samples.items():
        for key in (
            "account",
            "account-linked",
            "account-settings",
            "score",
            "score-EXP",
            "scores-ULT",
        ):
            assert cards[key]["private"], (language, key)
        assert cards["song"]["form"]["default"] == "Skyline Arcade"
        for key in ("chart", "score", "direct-mirror", "score-EXP"):
            assert cards[key]["form"]["default"] == ""
        page = "song_search"
        previous = None
        seen = set()
        selected = set()
        while page:
            assert page not in seen
            seen.add(page)
            item = cards[page]
            assert item["private"] and item["form"]["default"] == "ず"
            links = item["links"]
            assert links.get("song_lookup:prev") == previous
            options = [
                o["value"]
                for row in item["components"]
                for control in row["components"]
                if control.get("custom_id") == "song_lookup:select"
                for o in control["options"]
            ]
            assert 1 <= len(options) <= 5
            for value in options:
                assert value not in selected
                selected.add(value)
                assert f"`id:{value}`" in item["content"]
                detail = cards[links[value]]
                assert detail["private"] and detail["links"]["song_lookup:back"] == page
            previous, page = page, links.get("song_lookup:next")
        assert "2765" in selected and len(seen) > 1
