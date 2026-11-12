from rich.console import Console
from rich.text import Text

from cli.lib.terminal_text import terminal_row


def test_terminal_row_prints_markup_and_control_bytes_as_text():
    cells = terminal_row("[red]x[/red] \x1b]0;pwned\x07", None, 0)
    console = Console(width=80, force_terminal=True, record=True)
    for cell in cells:
        console.print(cell)
    out = console.export_text()
    assert "[red]x[/red] \\u001b]0;pwned\\u0007" in out
    assert "\x1b" not in out and "\x07" not in out
    assert [c.plain for c in cells[1:]] == ["", "0"]


def test_terminal_row_keeps_existing_text_style():
    styled = Text("STUCK?", style="bold red")
    assert terminal_row(styled)[0] is styled
