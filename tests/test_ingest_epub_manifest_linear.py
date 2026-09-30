from __future__ import annotations

import io
import random
import re
import time
import zipfile

import pytest

from src.ingest import text_extract
from src.ingest.text_extract import _epub_spine_order, extract_text

_ELEM = r"<(?:[\w.-]+:)?%s\b"
_ATTR = r"""(?:^|\s)%s\s*=\s*(["'])([^"']*)\1"""
_OLD_ROOTFILE = re.compile(_ELEM % "rootfile" + r"[^>]*" + _ATTR % "full-path", re.IGNORECASE)
_OLD_ITEM = re.compile(_ELEM % "item" + r"[^>]*>", re.IGNORECASE)
_OLD_ITEMREF = re.compile(_ELEM % "itemref" + r"[^>]*" + _ATTR % "idref", re.IGNORECASE)


def _old_rootfile_path(text: str) -> str | None:
    match = _OLD_ROOTFILE.search(text)
    return match.group(2) if match else None


def _old_item_tags(text: str) -> list[str]:
    return [m.group(0) for m in _OLD_ITEM.finditer(text)]


def _old_itemref_ids(text: str) -> list[str]:
    return [m.group(2) for m in _OLD_ITEMREF.finditer(text)]


def _new_rootfile_path(text: str) -> str | None:
    return text_extract._rootfile_path(text)


def _new_item_tags(text: str) -> list[str]:
    return list(text_extract._item_tags(text))


def _new_itemref_ids(text: str) -> list[str]:
    return list(text_extract._itemref_ids(text))


_GOOD_CONTAINER = (
    '<?xml version="1.0"?><container><rootfiles>'
    '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
    "</rootfiles></container>"
)


def _epub(container: str, opf: str, members: tuple[str, ...] = ()) -> zipfile.ZipFile:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("META-INF/container.xml", container)
        archive.writestr("OEBPS/content.opf", opf)
        for name in members:
            archive.writestr(name, "<html><body><p>x</p></body></html>")
    buffer.seek(0)
    return zipfile.ZipFile(buffer)


def _timed_spine(container: str, opf: str) -> tuple[list[str], float]:
    archive = _epub(container, opf)
    started = time.monotonic()
    spine = _epub_spine_order(archive)
    return spine, time.monotonic() - started


_BOUND_SECONDS = 1.0


def _seconds(function, *args) -> float:
    started = time.monotonic()
    function(*args)
    return time.monotonic() - started


class TestSpineOrderStaysLinearOnHostileManifests:
    def test_many_rootfile_openers_with_no_closing_angle_bracket(self):
        spine, elapsed = _timed_spine("<rootfile " * 100_000, "")
        assert spine == []
        assert elapsed < _BOUND_SECONDS, f"{elapsed:.1f}s"

    def test_many_prefixed_rootfile_openers_with_no_closing_angle_bracket(self):
        spine, elapsed = _timed_spine("<opf:rootfile " * 70_000, "")
        assert spine == []
        assert elapsed < _BOUND_SECONDS, f"{elapsed:.1f}s"

    def test_many_item_openers_with_no_closing_angle_bracket(self):
        spine, elapsed = _timed_spine(_GOOD_CONTAINER, "<item " * 170_000)
        assert spine == []
        assert elapsed < _BOUND_SECONDS, f"{elapsed:.1f}s"

    def test_many_itemref_openers_with_no_closing_angle_bracket(self):
        spine, elapsed = _timed_spine(_GOOD_CONTAINER, "<itemref " * 15_000)
        assert spine == []
        assert elapsed < _BOUND_SECONDS, f"{elapsed:.1f}s"

    def test_many_itemref_openers_each_holding_an_unterminated_attribute(self):
        spine, elapsed = _timed_spine(_GOOD_CONTAINER, '<itemref idref="' * 15_000)
        assert spine == []
        assert elapsed < _BOUND_SECONDS, f"{elapsed:.1f}s"

    def test_many_rootfile_openers_each_holding_an_unterminated_attribute(self):
        spine, elapsed = _timed_spine('<rootfile full-path="' * 10_000, "")
        assert spine == []
        assert elapsed < _BOUND_SECONDS, f"{elapsed:.1f}s"

    def test_many_rootfile_openers_sharing_one_distant_closing_angle_bracket(self):
        spine, elapsed = _timed_spine("<rootfile " * 50_000 + ">" + "<rootfile " * 50_000 + ">", "")
        assert spine == []
        assert elapsed < _BOUND_SECONDS, f"{elapsed:.1f}s"

    def test_many_rootfile_openers_with_a_bogus_attribute_and_one_distant_closing_angle_bracket(self):
        container = '<rootfile full-path="' * 40_000 + ">" + "<rootfile full-path=x " * 20_000 + ">"
        spine, elapsed = _timed_spine(container, "")
        assert spine == []
        assert elapsed < _BOUND_SECONDS, f"{elapsed:.1f}s"

    def test_many_openers_sharing_one_distant_closing_angle_bracket(self):
        opf = "<item " * 60_000 + ">" + "<itemref " * 20_000 + ">"
        spine, elapsed = _timed_spine(_GOOD_CONTAINER, opf)
        assert spine == []
        assert elapsed < _BOUND_SECONDS, f"{elapsed:.1f}s"

    def test_many_closed_tags_with_a_huge_attribute_gap_each(self):
        opf = "".join(f'<itemref idref="a{i}" />' for i in range(20_000))
        spine, elapsed = _timed_spine(_GOOD_CONTAINER, opf)
        assert spine == []
        assert elapsed < _BOUND_SECONDS, f"{elapsed:.1f}s"

    def test_many_repeats_of_a_late_chapter_do_not_turn_quadratic(self):
        chapters, repeats = 3_000, 30_000
        members = tuple(f"OEBPS/c{i}.xhtml" for i in range(chapters))
        manifest = "".join(f'<item id="c{i}" href="c{i}.xhtml"/>' for i in range(chapters))
        spine = "".join(f'<itemref idref="c{i}"/>' for i in range(chapters))
        late_repeats = _epub(
            _GOOD_CONTAINER, manifest + spine + f'<itemref idref="c{chapters - 1}"/>' * repeats, members
        )
        unknown_repeats = _epub(_GOOD_CONTAINER, manifest + spine + '<itemref idref="nope"/>' * repeats, members)

        expected = [f"OEBPS/c{i}.xhtml" for i in range(chapters)]
        assert _epub_spine_order(late_repeats) == expected
        assert _epub_spine_order(unknown_repeats) == expected
        late_seconds = min(_seconds(_epub_spine_order, late_repeats) for _ in range(3))
        unknown_seconds = min(_seconds(_epub_spine_order, unknown_repeats) for _ in range(3))
        assert late_seconds < 3 * unknown_seconds + 0.05, f"{late_seconds:.2f}s vs {unknown_seconds:.2f}s"

    def test_a_hostile_opf_through_the_upload_entry_point(self, tmp_path):
        path = tmp_path / "hostile.epub"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("META-INF/container.xml", _GOOD_CONTAINER)
            archive.writestr("OEBPS/content.opf", "<item " * 60_000 + "<itemref " * 15_000)
            archive.writestr("OEBPS/ch1.xhtml", "<html><body><p>chapter one</p></body></html>")

        started = time.monotonic()
        result = extract_text(str(path), "epub")
        elapsed = time.monotonic() - started

        assert result.full_text == "chapter one"
        assert elapsed < _BOUND_SECONDS, f"{elapsed:.1f}s"


class TestSpineOrderStillReadsRealManifests:
    def test_reads_reading_order_from_a_prefixed_single_quoted_opf(self):
        opf = (
            "<opf:package><opf:manifest>"
            "<opf:item id='b' href='ch2.xhtml' media-type='application/xhtml+xml'/>"
            "<opf:item href='ch1.xhtml' id='a'/>"
            "<opf:item id='data-id-only' href='x.xhtml' data-id='a'/>"
            "</opf:manifest><opf:spine>"
            "<opf:itemref idref='a'/><opf:itemref idref='b'/>"
            "</opf:spine></opf:package>"
        )
        archive = _epub(_GOOD_CONTAINER, opf, ("OEBPS/ch1.xhtml", "OEBPS/ch2.xhtml", "OEBPS/x.xhtml"))
        assert _epub_spine_order(archive) == ["OEBPS/ch1.xhtml", "OEBPS/ch2.xhtml"]

    def test_itemref_is_not_read_as_an_item(self):
        opf = '<itemref idref="a" href="ch1.xhtml" id="a"/>'
        archive = _epub(_GOOD_CONTAINER, opf, ("OEBPS/ch1.xhtml",))
        assert _epub_spine_order(archive) == []

    def test_single_quoted_rootfile_with_a_namespace_prefix(self):
        container = "<c:container><c:rootfiles><c:rootfile full-path='OEBPS/content.opf'/></c:rootfiles></c:container>"
        opf = '<item id="a" href="ch1.xhtml"/><itemref idref="a"/>'
        archive = _epub(container, opf, ("OEBPS/ch1.xhtml",))
        assert _epub_spine_order(archive) == ["OEBPS/ch1.xhtml"]

    def test_a_repeated_chapter_is_listed_once_in_first_seen_order(self):
        opf = (
            '<item id="a" href="ch1.xhtml"/><item id="b" href="ch2.xhtml"/>'
            '<itemref idref="b"/><itemref idref="a"/><itemref idref="b"/>'
        )
        archive = _epub(_GOOD_CONTAINER, opf, ("OEBPS/ch1.xhtml", "OEBPS/ch2.xhtml"))
        assert _epub_spine_order(archive) == ["OEBPS/ch2.xhtml", "OEBPS/ch1.xhtml"]


_EDGE_CASES = [
    "",
    "<",
    "<item",
    "<item>",
    "<item >",
    "<item/>",
    "<item id='a' href='b'/>",
    '<item id="a" href="b"/>',
    "<ITEM ID='a' HREF=\"b\"/>",
    "<opf:item id='a' href='b'/>",
    "<a.b-c:item id='a' href='b'/>",
    "<a:b:item id='a'>",
    "<item:item id='a'>",
    "<items id='a'>",
    "<itemref id='a'>",
    "<item-x id='a' href='b'>",
    "<item.x id='a' href='b'>",
    "<item_x id='a' href='b'>",
    "<item id='a' <item id='b'>",
    "<item <item <item",
    "<item <item <item >",
    "<item a>b>c>",
    "<item>\n<item>\n<item>",
    "<item id='a'>\n<item id='b'>",
    "<item id='a' href='b'",
    "<item id='a' href='b'/><item",
    "<item\nid='a'\nhref='b'\n/>",
    "<item id='a'>",
    "<item id='a'>",
    "<item\x1cid='a'>",
    "<ıtem id='a'>",
    "<İtem id='a'>",
    "<itemſ id='a'>",
    "<rootfile",
    "<rootfile>",
    '<rootfile full-path="a"',
    '<rootfile full-path="a"/>',
    "<rootfile full-path='a'/>",
    "<rootfile full-path='a\"/>",
    "<rootfile full-path=\"a'/>",
    '<rootfile full-path=""/>',
    '<rootfile full-path = "a" />',
    '<rootfile full-path=\n"a" />',
    '<rootfile\tfull-path="a"/>',
    '<rootfile data-full-path="a"/>',
    '<rootfile xfull-path="a"/>',
    "<rootfile full-path=a/>",
    '<rootfile full-path="a" full-path="b"/>',
    "<rootfile full-path=\"a\" full-path='b'/>",
    "<rootfile full-path=\"a\"\nfull-path='b'>",
    '<rootfile full-path="x full-path="y"',
    '<rootfile full-path="x full-path="y">',
    '<rootfile full-path="x full-path="y"/> full-path="z"',
    '<rootfile foo="a>b" full-path="c">',
    '<rootfile full-path="a>b">',
    '<rootfile full-path="a>b"> <rootfile full-path="c">',
    '<rootfile> full-path="a"',
    '<rootfile x> <rootfile full-path="a">',
    '<rootfile x <rootfile full-path="a">',
    "<rootfile x <rootfile x",
    '<rootfile:rootfile full-path="a"/>',
    '<a:rootfile full-path="a"/>',
    '<a:b:rootfile full-path="a"/>',
    '<ROOTFILE FULL-PATH="A"/>',
    '<rootfiles full-path="a"/>',
    '<rootfile-x full-path="a"/>',
    '<rootfile x="1" full-path="a" y="2" full-path="b" z="3">',
    '<rootfile x="1" full-path="a"><rootfile full-path="b">',
    "<itemref",
    "<itemref>",
    '<itemref idref="a"/>',
    "<itemref idref='a'/>",
    '<itemref idref="a>b">',
    '<itemref foo="a>b" idref="c">',
    '<itemref idref="a" idref="b">',
    "<itemref idref=\"a\"\nidref='b'>",
    '<itemref idref="a" <itemref idref="b">',
    '<itemref idref="a"><itemref idref="b">',
    '<itemref idref="a"/><itemref idref="b"/><itemref idref="c"/>',
    '<itemref idref="x idref="y"',
    '<itemref idref="x idref="y" idref="z"/>',
    '<itemref idref="x idref="y"/><itemref idref="z"/>',
    '<itemref idref="a"\'>',
    "<itemref idref='a\">",
    '<itemref idref="">',
    '<itemref idref = "a">',
    '<itemref data-idref="a">',
    '<itemref\tidref="a">',
    "<itemref idref=a>",
    '<itemref linear="no" idref="a">',
    '<itemref x> <itemref idref="a">',
    '<itemref x <itemref idref="a">',
    '<opf:itemref idref="a"/>',
    '<itemrefs idref="a"/>',
    '<itemref-x idref="a"/>',
    '<ITEMREF IDREF="A"/>',
    '<itemref idref="a" />\n<itemref\nidref="b"\n/>',
    '<itemref idref="a"' + ' idref="b"' * 5 + ">",
    "<itemref " * 4,
    "<itemref " * 4 + 'idref="a"',
    "<itemref " * 4 + 'idref="a">',
    '<itemref idref="a">' * 4,
    'text <itemref idref="a"/> text <item id="a" href="b"/> <rootfile full-path="c"/>',
]

_FUZZ_PIECES = [
    "<",
    ">",
    "/",
    '<itemref idref="a"/>',
    "<item id='a' href='b'/>",
    "<item",
    "<itemref",
    "<rootfile",
    "<opf:item",
    "<a.b:itemref",
    "<x:rootfile",
    "<ITEM",
    "<ItemRef",
    "item",
    "itemref",
    "rootfile",
    ":",
    "-",
    ".",
    "_",
    " ",
    " ",
    "\n",
    "\t",
    " ",
    '"',
    '"',
    "'",
    "'",
    "=",
    " id",
    " href",
    " idref",
    " full-path",
    " ID",
    " Idref",
    " FULL-PATH",
    "id",
    "idref",
    "full-path",
    "data-",
    "x",
    "a",
    "b",
    '="',
    "='",
    'idref="a"',
    "idref='b'",
    'full-path="p"',
    "full-path='q'",
    ' idref="a"',
    " idref='b'",
    ' full-path="p"',
    " full-path='q'",
    ' id="i"',
    " href='h'",
]


_WHOLE_TAGS = [
    '<itemref idref="a"/>',
    "<itemref idref='b'/>",
    '<opf:itemref linear="no" idref="c"/>',
    '<item id="a" href="x.xhtml"/>',
    "<item href='y.xhtml' id='b'/>",
    '<opf:item id="c" href="z.xhtml" media-type="application/xhtml+xml"/>',
    '<rootfile full-path="OEBPS/content.opf" media-type="m"/>',
    "<c:rootfile media-type='m' full-path='a.opf'/>",
]
_MUTATION_ALPHABET = ["<", ">", '"', "'", "=", " ", "\n", "/", ":", "-", "a", "i", "d", "\u00a0"]


def _mutated_documents(seed: int, count: int) -> list[str]:
    rng = random.Random(seed)
    documents = []
    for _ in range(count):
        chars = list("".join(rng.choice(_WHOLE_TAGS) for _ in range(rng.randint(1, 6))))
        for _ in range(rng.randint(0, 5)):
            where = rng.randrange(len(chars) + 1)
            action = rng.randrange(3)
            if action == 0 and where < len(chars):
                del chars[where]
            elif action == 1:
                chars.insert(where, rng.choice(_MUTATION_ALPHABET))
            elif where < len(chars):
                chars[where] = rng.choice(_MUTATION_ALPHABET)
        documents.append("".join(chars))
    return documents


def _fuzz_cases(seed: int, count: int) -> list[str]:
    rng = random.Random(seed)
    return ["".join(rng.choice(_FUZZ_PIECES) for _ in range(rng.randint(0, 14))) for _ in range(count)]


_FUZZ_SEED = 3059
_FUZZ_COUNT = 40_000
_MUTATION_COUNT = 40_000
_FUZZ_CASES = _fuzz_cases(_FUZZ_SEED, _FUZZ_COUNT)
_MUTATED_CASES = _mutated_documents(_FUZZ_SEED + 2, _MUTATION_COUNT)


class TestScansReadManifestsExactlyAsTheOldPatternsDid:
    @pytest.mark.parametrize("case", _EDGE_CASES, ids=range(len(_EDGE_CASES)))
    def test_edge_case(self, case):
        assert _new_rootfile_path(case) == _old_rootfile_path(case), repr(case)
        assert _new_item_tags(case) == _old_item_tags(case), repr(case)
        assert _new_itemref_ids(case) == _old_itemref_ids(case), repr(case)

    def test_edge_cases_exercise_every_branch_worth_comparing(self):
        assert sum(_old_rootfile_path(c) is not None for c in _EDGE_CASES) >= 15
        assert sum(bool(_old_item_tags(c)) for c in _EDGE_CASES) >= 15
        assert sum(bool(_old_itemref_ids(c)) for c in _EDGE_CASES) >= 25
        assert any(len(_old_itemref_ids(c)) >= 2 for c in _EDGE_CASES)
        assert any(_old_rootfile_path(c) is None and "full-path" in c for c in _EDGE_CASES)

    def test_seeded_fuzz_matches_the_old_patterns(self):
        rootfile_hits = item_hits = itemref_hits = multi_itemref = 0
        for case in _FUZZ_CASES + _MUTATED_CASES:
            expected_rootfile = _old_rootfile_path(case)
            expected_items = _old_item_tags(case)
            expected_itemrefs = _old_itemref_ids(case)
            rootfile_hits += expected_rootfile is not None
            item_hits += bool(expected_items)
            itemref_hits += bool(expected_itemrefs)
            multi_itemref += len(expected_itemrefs) > 1
            assert _new_rootfile_path(case) == expected_rootfile, repr(case)
            assert _new_item_tags(case) == expected_items, repr(case)
            assert _new_itemref_ids(case) == expected_itemrefs, repr(case)
        assert rootfile_hits > 15_000, rootfile_hits
        assert item_hits > 30_000, item_hits
        assert itemref_hits > 25_000, itemref_hits
        assert multi_itemref > 8_000, multi_itemref

    def test_seeded_fuzz_over_longer_documents(self):
        rng = random.Random(_FUZZ_SEED + 1)
        for _ in range(4_000):
            case = "".join(rng.choice(_FUZZ_PIECES) for _ in range(rng.randint(15, 60)))
            assert _new_rootfile_path(case) == _old_rootfile_path(case), repr(case)
            assert _new_item_tags(case) == _old_item_tags(case), repr(case)
            assert _new_itemref_ids(case) == _old_itemref_ids(case), repr(case)
