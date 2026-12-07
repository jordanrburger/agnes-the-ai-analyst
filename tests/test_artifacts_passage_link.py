from __future__ import annotations

from urllib.parse import quote

from tests._passage_js import guest_copies, guest_frame_src, run_passage

TEXT = "Intro line. Revenue grew 11% in Q3. Costs fell. Revenue grew 11% in Q3. Outro."


def test_a_passage_is_found_by_its_context_and_an_equal_context_is_a_tie():
    unique = run_passage("P.locate(text, spec)", text=TEXT, spec={"exact": "Costs fell.", "prefix": "", "suffix": ""})
    assert unique == {"start": TEXT.index("Costs fell."), "end": TEXT.index("Costs fell.") + 11, "tied": False}
    picked = run_passage(
        "P.locate(text, spec)",
        text=TEXT,
        spec={"exact": "Revenue grew 11% in Q3.", "prefix": "Costs fell. ", "suffix": " Outro."},
    )
    assert picked["start"] == TEXT.rindex("Revenue grew") and picked["tied"] is False
    tied = run_passage("P.locate(text, spec)", text=TEXT, spec={"exact": "Revenue grew", "prefix": "", "suffix": ""})
    assert tied["tied"] is True
    missing = run_passage(
        "P.locate(text, spec)", text=TEXT, spec={"exact": "Profit doubled", "prefix": "", "suffix": ""}
    )
    assert missing is None


def test_a_long_passage_is_cut_and_every_link_fits_what_sign_in_and_unlock_carry():
    from app.artifacts.reader_auth import PASSAGE_COOKIE_MAX_LENGTH, passage_fragment

    text = "Before " + "a" * 400 + "TAIL" + " after the end."
    start = len("Before ")
    cut = run_passage("P.selector(text, start, end, 300)", text=text, start=start, end=len(text) - 15)
    assert cut == {"exact": "a" * 300, "prefix": "Before ", "suffix": "a" * 32}

    share = "s" * 128
    long_cjk = {"exact": "漢字の文章" * 60, "prefix": "前" * 32, "suffix": "後" * 32}
    for hash_, kept in (("#tab=2", "tab=2&"), ("#view=[x]", ""), ("#present=3", ""), ("#" + "a" * 600, "")):
        built = run_passage("P.withPassage(hash, spec)", hash=hash_, spec=long_cjk)
        fragment = built[1:]
        assert fragment.startswith(kept + "agnes-passage="), hash_
        carried = quote(f"{share}|{fragment}", safe="-_.!~*'()")
        assert len(carried) <= PASSAGE_COOKIE_MAX_LENGTH, hash_
        assert passage_fragment(carried, share) == fragment, hash_
        spec = run_passage("P.split(hash).spec", hash=built)
        assert spec["exact"] and long_cjk["exact"].startswith(spec["exact"]), hash_


def test_the_guest_reader_hands_a_passage_link_to_its_frame_and_nothing_else():
    frame = "/p/s1/guest/frame?v=2"
    built = run_passage(
        "P.withPassage(hash, spec)", hash="#tab=2", spec={"exact": "Costs fell.", "prefix": "", "suffix": ""}
    )
    assert guest_frame_src(built, frame) == frame + built
    assert guest_frame_src(built, frame + "#old") == frame + built
    for kept in (
        "",
        "#totals",
        "#present=2",
        "#agnes-passage=",
        '#agnes-passage={"exact":"x"}',
        "#" + "a" * 600 + "&agnes-passage=x",
    ):
        assert guest_frame_src(kept, frame) == frame, kept


def test_the_guest_reader_copies_a_selected_passage_link_and_offers_it_when_the_clipboard_is_blocked():
    pinned = "https://reader.example/p/s1/pages/ap_1/v/3"
    built = run_passage(
        "P.withPassage(hash, spec)", hash="#tab=2", spec={"exact": "Costs fell.", "prefix": "", "suffix": ""}
    )
    copied = guest_copies(pinned, built)
    assert copied["written"] == [pinned + built] and copied["offered"] == []
    blocked = guest_copies(pinned, built, clipboard_ok=False)
    assert blocked["written"] == [] and blocked["offered"] == [pinned + built]
    nothing = {"written": [], "offered": []}
    assert {k: guest_copies(None, built)[k] for k in nothing} == nothing
    for forged in ("#totals", '#agnes-passage={"exact":"x"}', 42):
        assert {k: guest_copies(pinned, forged)[k] for k in nothing} == nothing, forged


def test_a_copied_passage_link_carries_context_only_when_the_text_repeats():
    text = "Intro\n      \n        PRICING\n        Simple pricing.\n        Download it free.\n   ABOUT\n   Simple pricing.\n   End."
    unique = text.index("Download it free.")
    built = run_passage(
        "P.withPassage('#cenik', P.linkSelector(text, start, end))", text=text, start=unique, end=unique + 17
    )
    assert built == "#cenik&agnes-passage=Download%20it%20free."
    for start in (text.index("Simple pricing."), text.rindex("Simple pricing.")):
        built = run_passage(
            "P.withPassage('', P.linkSelector(text, start, end))", text=text, start=start, end=start + 15
        )
        assert "%5Cn" not in built and len(built) < 90, built
        spec = run_passage("P.split(hash).spec", hash=built)
        assert run_passage("P.locate(text, spec)", text=text, spec=spec) == {
            "start": start,
            "end": start + 15,
            "tied": False,
        }
    old = "#cenik&agnes-passage=" + quote(
        '{"exact":"Simple pricing.","prefix":"\\n  PRICING\\n  ","suffix":""}', safe=""
    )
    spec = run_passage("P.split(hash).spec", hash=old)
    assert run_passage("P.locate(text, spec)", text=text, spec=spec)["start"] == text.index("Simple pricing.")
    tilde = run_passage("P.split(P.withPassage('', {exact: 'a~b', prefix: '', suffix: ''})).spec")
    assert tilde["exact"] == "a~b" and not tilde["prefix"] and not tilde["suffix"]
    emoji = "ABC" + "a" + "\U0001f600" * 15 + "ABC"
    assert run_passage("P.withPassage('', P.linkSelector(text, 0, 3)).startsWith('#agnes-passage=')", text=emoji)
    braces = 'x {"exact":"foo","prefix":"x"} foo y'
    start, end = braces.index("{"), braces.index("}") + 1
    built = run_passage("P.withPassage('', P.linkSelector(text, start, end))", text=braces, start=start, end=end)
    spec = run_passage("P.split(hash).spec", hash=built)
    assert run_passage("P.locate(text, spec)", text=braces, spec=spec) == {"start": start, "end": end, "tied": False}
    old_spacing = "Report header. Total   revenue was up. Report header. Total revenue was up."
    legacy = "#agnes-passage=" + quote(
        '{"exact":"Total   revenue","prefix":"Report header. ","suffix":" was up."}', safe=""
    )
    spec = run_passage("P.split(hash).spec", hash=legacy)
    assert run_passage("P.locate(text, spec)", text=old_spacing, spec=spec)["start"] == 15
    price = "Basic monthly price $10 per user, billed monthly. Trial monthly price $10 per user, billed monthly."
    for start in (price.index("$10"), price.rindex("$10")):
        built = run_passage("P.withPassage('', P.linkSelector(text, start, start + 3, ''))", text=price, start=start)
        spec = run_passage("P.split(hash).spec", hash=built)
        assert run_passage("P.locate(text, spec)", text=price, spec=spec) == {
            "start": start,
            "end": start + 3,
            "tied": False,
        }
    twins = "甲" + "漢" * 294 + "乙丙 x 丁" + "漢" * 294 + "戊己"
    for start in (0, 300):
        built = run_passage(
            "P.withPassage('#tab=2', P.linkSelector(text, start, start + 296, '#tab=2'))", text=twins, start=start
        )
        spec = run_passage("P.split(hash).spec", hash=built)
        hit = run_passage("P.locate(text, spec)", text=twins, spec=spec)
        assert hit["start"] == start and hit["tied"] is False
    spaced = '{"a":1} x {"a":  1} y'
    built = run_passage("P.withPassage('', P.linkSelector(text, 0, 7, ''))", text=spaced)
    spec = run_passage("P.split(hash).spec", hash=built)
    assert run_passage("P.locate(text, spec)", text=spaced, spec=spec) == {"start": 0, "end": 7, "tied": False}


def test_a_long_passage_link_carries_its_first_and_last_words_and_lands_on_the_whole_selection():
    para = (
        "Our plans start at ten dollars a month, and every plan is billed each month. They include unlimited "
        "readers, comments and version history for every artifact you publish, billed each month."
    )
    text = "Intro\n  PRICING\n   " + para.replace(" and every", "\n      and every") + "\n  Other text. End."
    start = text.index("Our plans")
    end = text.index("publish, billed each month.") + len("publish, billed each month.")
    built = run_passage("P.withPassage('#cenik', P.linkSelector(text, start, end))", text=text, start=start, end=end)
    assert built.startswith("#cenik&agnes-passage=~Our%20plans%20start") and len(built) < 110, built
    assert "~publish%2C%20billed%20each%20month.~~" in built, built
    spec = run_passage("P.split(hash).spec", hash=built)
    assert run_passage("P.locate(text, spec)", text=text, spec=spec) == {"start": start, "end": end, "tied": False}
    changed = text.replace("ten dollars", "nine dollars")
    assert run_passage("P.locate(text, spec)", text=changed, spec=spec) is None

    twice = text + " Again: " + para + " Done."
    second = twice.rindex("Our plans")
    built = run_passage(
        "P.withPassage('', P.linkSelector(text, start, end))", text=twice, start=second, end=second + len(para)
    )
    spec = run_passage("P.split(hash).spec", hash=built)
    assert run_passage("P.locate(text, spec)", text=twice, spec=spec) == {
        "start": second,
        "end": second + len(para),
        "tied": False,
    }

    huge = "Start " + "word " * 3000 + "finish here."
    built = run_passage("P.withPassage('', P.linkSelector(text, 0, text.length))", text=huge)
    assert len(built) < 80, built
    spec = run_passage("P.split(hash).spec", hash=built)
    assert run_passage("P.locate(text, spec)", text=huge, spec=spec)["end"] == len(huge)

    brace = '{"exact":"x"} ' + "lead words " * 12 + "closing line."
    built = run_passage("P.withPassage('', P.linkSelector(text, 0, text.length))", text=brace)
    assert not built.startswith("#agnes-passage=%7B"), built
    spec = run_passage("P.split(hash).spec", hash=built)
    assert run_passage("P.locate(text, spec)", text=brace, spec=spec)["end"] == len(brace)

    words = " ".join(f"identifier_number_{i:04d}" for i in range(16))
    shared = "Head. " + words + " first ending here now. " + words + " second ending there now."
    second = shared.rindex("identifier_number_0000")
    built = run_passage("P.withPassage('', P.linkSelector(text, start, text.length))", text=shared, start=second)
    spec = run_passage("P.split(hash).spec", hash=built)
    assert run_passage("P.locate(text, spec)", text=shared, spec=spec) == {
        "start": second,
        "end": len(shared),
        "tied": False,
    }

    lone = "Start. " + "plain words go here and there " * 15 + "bad \ud800 tail end."
    assert run_passage("P.linkSelector(text, 7, text.length, '') !== null", text=lone)

    for broken in ("a~b", "a~b~c~d", "~a~b~~1", "~a~b~~ZZ.1", "~%20~b~~1.1", "~a~b~~1.12345678"):
        assert run_passage("P.split(hash).spec", hash="#agnes-passage=" + broken) is None, broken
