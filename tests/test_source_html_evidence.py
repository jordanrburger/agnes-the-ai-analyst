import pytest

from src.ingest.html_table_evidence import read_single_html_table

_HEADER = "<tr><th>ID</th><th>Měna</th></tr>"
_ROW = "<tr><td>00047</td><td>USD</td></tr>"
_PREFIX = "<h2>Faktury</h2><table>" + _HEADER
_TABLE = _PREFIX + _ROW + "</table>"


def test_html_table_preserves_raw_citation_and_decoded_values():
    row = "<TR><td>00047</td><td>A &amp; B &#x010D;</td></TR>"
    document = (
        "<!doctype html>\r\n"
        "<HTML>\r\n"
        "<body>\r\n"
        "<h2>Faktury za březen</h2>\r\n"
        "<table>\r\n"
        f"<thead>{_HEADER}</thead>\r\n"
        "<tbody>\r\n"
        f"  {row}\r\n"
        "</tbody>\r\n"
        "</table>\r\n"
        "</body>\r\n"
        "</HTML>"
    )
    assert read_single_html_table(document) == ("Faktury za březen", ["ID", "Měna"], [(8, row, ["00047", "A & B č"])])


def test_html_table_distinguishes_empty_authorized_table_from_an_empty_document():
    assert read_single_html_table(_PREFIX + "</table>") == ("Faktury", ["ID", "Měna"], [])
    assert read_single_html_table("") is None


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("<body>" + _TABLE + "</body><p>Invoice 00047 was voided.</p>", id="text-after-body"),
        pytest.param(_TABLE.replace(_ROW, _ROW.replace("<tr>", "<tr hidden>")), id="hidden-row"),
        pytest.param(_TABLE.replace(_ROW, _ROW.replace("<td>", '<td style="display:none">', 1)), id="hidden-cell"),
        pytest.param(_TABLE.replace(_ROW, _ROW.replace("<td>", '<td rowspan="2">', 1)), id="spanning-cell"),
        pytest.param(_TABLE.replace("</h2>", "</h2></>"), id="skipped-malformed-token"),
        pytest.param(_TABLE.replace("</table>", ""), id="unfinished-table"),
        pytest.param(_TABLE.replace("<td>USD</td>", ""), id="rectangular-rows"),
        pytest.param(_TABLE.replace("<th>ID</th>", "<td>ID</td>"), id="explicit-header"),
        pytest.param(_TABLE.replace("<th>Měna</th>", "<th>ID</th>"), id="ambiguous-header"),
        pytest.param(_TABLE.replace("<td>USD</td>", "<td><table></table></td>"), id="nested-table"),
        pytest.param(_TABLE.replace("USD", "&nbsp"), id="incomplete-reference"),
        pytest.param(_TABLE.replace("USD", "&#x202e;USD"), id="invisible-control"),
        pytest.param(_TABLE.replace("</table>", "</table><script>ignored()</script>"), id="out-of-scope-script"),
    ],
)
def test_html_table_refuses_incomplete_source_evidence(source):
    assert read_single_html_table(source) is None
