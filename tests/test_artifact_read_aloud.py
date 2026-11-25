from __future__ import annotations

import os

import numpy

from src.artifacts import read_aloud
from src.artifacts.read_aloud import (
    CHUNK_CHARS,
    FIRST_CHUNK_CHARS,
    chunk_text,
    detect_language,
    speakable,
    speech_blocks,
)
from src.artifacts.read_aloud_render import _snap


def test_speech_blocks_read_what_a_reader_sees():
    html = """<html><head><title>T</title><style>.note{display:none}</style></head><body>
    <nav aria-hidden="true">Menu</nav><h1>Report</h1>
    <p>Revenue grew <b>twelve</b> percent.</p>
    <p class="note">Hidden by the stylesheet</p>
    <p style="display: none">Hidden inline</p>
    <table><tr><th>Region</th><th>Revenue</th><th>Deals</th></tr>
    <tr><td>Germany</td><td>6.8 m</td><td>12</td></tr></table>
    <script>var secret = "never read";</script><div hidden>hidden text</div>
    <img src="a.png" alt="Revenue chart"><img hidden alt="decorative">
    <pre><code>graph TD; A--&gt;B</code></pre></body></html>"""
    assert speech_blocks(html) == [
        "Report",
        "Revenue grew twelve percent.",
        "Region: Germany. Revenue: 6.8 m. Deals: 12",
        "Revenue chart",
    ]


def test_speakable_text_drops_symbols_and_says_abbreviations():
    assert speakable("Tržby (bez DPH): 6,8 mil. Kč, +21 % – např. Německo.", "cs") == (
        "Tržby, bez DPH, 6,8 milionu korun, plus 21 procent, například Německo."
    )
    assert speakable("Revenue (excl. VAT) grew 12% at 09:00, e.g. $1 234 / month & 9-10 users.", "en") == (
        "Revenue, excluding VAT, grew 12 percent at 9 o'clock, for example 1234 dollars per month and 9 to 10 users."
    )
    assert speakable("Ztráta (1 200) k 2026-11-24, CI/CD < 5.", "cs") == (
        "Ztráta minus 1200 k 24. 11. 2026, CI CD méně než 5."
    )
    assert speakable("Krysař (1915), marže (12 %), změna (1,2 mil. Kč).", "cs") == (
        "Krysař, 1915, marže, 12 procent, změna minus 1,2 milionu korun."
    )
    assert speakable("Target >= 5, latency<=200 ms.", "en") == "Target at least 5, latency at most 200 ms."
    assert speakable("Headcount: 14 -> 18.", "en") == "Headcount, 14 to 18."


def test_a_long_document_is_cut_at_a_word_and_says_so(monkeypatch):
    monkeypatch.setattr(read_aloud, "MAX_DOCUMENT_CHARS", 30)
    blocks, truncated = read_aloud.speech_text("<p>" + "word " * 40 + "</p>")
    assert truncated
    assert blocks and len(blocks[0]) <= 30 and blocks[0].endswith("word")


def test_chunks_start_short_and_keep_every_word():
    blocks = [f"Sentence number {i} is here." for i in range(200)]
    chunks = chunk_text(blocks)
    assert len(chunks[0]) <= FIRST_CHUNK_CHARS
    assert all(len(c) <= CHUNK_CHARS for c in chunks)
    assert " ".join(chunks).split() == " ".join(blocks).split()
    texts, marks = read_aloud.reading(["Přehled", "Tržby (1,2 mil. Kč) rostly. Náklady klesly. My ne.", *blocks], "cs")
    assert texts[0].startswith("Přehled. Tržby minus 1,2 milionu korun rostly. Náklady klesly. My ne.")
    first = [(m["text"], m["block"]) for m in marks[:4]]
    assert first == [
        ("Přehled.", True),
        ("Tržby (1,2 mil. Kč) rostly.", True),
        ("Náklady klesly.", False),
        ("My ne.", False),
    ]
    assert texts[0][round(marks[2]["at"] * len(texts[0])) :].startswith("Náklady")
    assert [m["part"] for m in marks] == sorted(m["part"] for m in marks)
    assert {m["part"] for m in marks} == set(range(len(texts)))
    rate = 1000
    samples = numpy.full(4000, 0.5, dtype="float32")
    samples[900:1100] = 0
    samples[2400:2600] = 0
    spoken = {
        "marks": [{"part": 0, "at": 0.0}, {"part": 0, "at": 0.3}, {"part": 0, "at": 0.55}, {"part": 0, "at": 0.6}]
    }
    _snap(spoken, 0, samples, rate)
    assert [round(m["at"] * 4, 1) for m in spoken["marks"]] == [0.0, 1.0, 2.5, 2.5]


def test_every_language_has_a_default_voice_with_codes():
    langs = sorted({v.language for v in read_aloud.voices()})
    assert langs == ["cs", "de", "en", "pl", "sk"]
    for lang in langs:
        chosen = read_aloud.default_voice(lang)
        assert chosen is not None and chosen.language == lang
        codes = read_aloud.voice_codes(chosen)
        assert codes and len(codes[0]) == 10
    assert read_aloud.voice("../evil") is None
    assert detect_language("Tržby za třetí čtvrtletí vzrostly, protože jsou noví zákazníci.", langs) == "cs"
    assert detect_language("Tržby sú vyššie ako pred rokom, keď sa predaj zlepšil.", langs) == "sk"
    assert detect_language("Revenue for the quarter grew and the team closed eight deals.", langs) == "en"
    assert detect_language("Der Umsatz ist im dritten Quartal gestiegen und wird weiter wachsen.", langs) == "de"
    assert detect_language("12 345 678", langs) == "en"


def test_cache_evicts_least_recently_read_versions(tmp_path, monkeypatch):
    monkeypatch.setattr(read_aloud, "_root", lambda: tmp_path)
    monkeypatch.setattr(read_aloud, "cache_limit_bytes", lambda: 3000)
    for number in (1, 2, 3):
        path = read_aloud.part_path("art", number, "cs-narrator", 0)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 1400)
        os.utime(read_aloud.version_dir("art", number), (number, number))
    read_aloud.evict(keep=read_aloud.version_dir("art", 3))
    assert not read_aloud.version_dir("art", 1).exists()
    assert read_aloud.version_dir("art", 2).exists()
    assert read_aloud.version_dir("art", 3).exists()
