from pathlib import Path

import pytest

import check_track_pack as ctp

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "packs" / "2026-12-22-winter-commute-cafe.sample.md"


@pytest.fixture(scope="module")
def rules():
    return ctp.load_rules()


@pytest.fixture()
def sample_text():
    return SAMPLE.read_text(encoding="utf-8")


def rule_ids(report, level="FAIL"):
    return {i["rule"] for i in report["issues"] if i["level"] == level}


def test_sample_pack_passes(rules, sample_text):
    report = ctp.run(sample_text, rules)
    assert report["verdict"] == "PASS", report["issues"]
    assert len(report["tracks"]) == 10


def test_artist_blocklist_loaded_from_judge_rules(rules):
    assert "taylor swift" in rules["banned"]["artist_names"]


def test_watchlist_word_repeated_across_tracks_fails(rules, sample_text):
    text = sample_text.replace("Number nine is running late again", "Golden light, number nine is late")
    text = text.replace("Bread and batteries and stamps", "Golden bread and stamps")
    report = ctp.run(text, rules)
    assert "watchlist_repeat" in rule_ids(report)


def test_breakup_and_rap_fail(rules, sample_text):
    text = sample_text.replace("I laugh out loud, I didn't plan to", "I said goodbye, I didn't plan to")
    text = text.replace("Café jazz-pop, 108 BPM", "Café jazz-pop with a rap verse, 108 BPM")
    ids = rule_ids(ctp.run(text, rules))
    assert {"breakup", "rap"} <= ids


def test_artist_name_fails(rules, sample_text):
    text = sample_text.replace("Café jazz-pop, 108 BPM", "Café jazz-pop like Adele, 108 BPM")
    assert "artist_name" in rule_ids(ctp.run(text, rules))


def test_length_limits_fail(rules, sample_text):
    long_title = "A" * 81
    text = sample_text.replace("## 03. Scarf Season", f"## 03. {long_title}")
    text = text.replace("Avoid: big reverb", "x" * 300 + " Avoid: big reverb")
    ids = rule_ids(ctp.run(text, rules))
    assert {"title_length", "style_length"} <= ids


def test_structure_order_fails(rules, sample_text):
    text = sample_text.replace("[Instrumental Break]", "[Break]", 1)
    assert "structure" in rule_ids(ctp.run(text, rules))


def test_bridge_is_optional_after_break(rules, sample_text):
    text = sample_text.replace(
        "[Instrumental Break]\n", "[Instrumental Break]\n\n[Bridge]\n", 1
    )
    assert "structure" not in rule_ids(ctp.run(text, rules))


def test_word_count_out_of_range_fails(rules, sample_text):
    text = sample_text.replace("Number nine is running late again",
                               "Number nine is running late again and again and again and again")
    assert "sung_words" in rule_ids(ctp.run(text, rules))


def test_long_outro_warns(rules, sample_text):
    text = sample_text.replace("Here comes nine, I'm ready", "Here comes nine\nI'm ready\nHere I go")
    assert "outro_length" in rule_ids(ctp.run(text, rules), level="WARN")


def test_section_tags_do_not_count_as_words():
    lyrics = "[Intro]\n[Verse 1]\nOne two three\n[Chorus]\nfour five"
    assert ctp.sung_words(lyrics) == 5


def test_missing_style_block_is_not_filled_from_lyrics(rules, sample_text):
    start = sample_text.index("### Style\n```text")
    end = sample_text.index("```\n", start + len("### Style\n```text")) + len("```\n")
    text = sample_text[:start] + "### Style\n" + sample_text[end:]
    report = ctp.run(text, rules)
    assert "style_missing" in rule_ids(report)
    assert report["verdict"] == "FAIL"
