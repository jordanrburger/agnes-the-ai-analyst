from collections.abc import Iterable

from rich.cells import cell_len

from cli.lib.terminal_text import terminal_plain, terminal_text


def column_width(minimum: int, values: Iterable[object]) -> int:
    return max(minimum, max((cell_len(terminal_plain(value)) for value in values), default=0))


def fixed_width_cell(value: object, width: int) -> str:
    cell = terminal_text(value)
    cell.plain = cell.plain.replace("\t", " ").replace("\n", " ")
    cell.truncate(width, overflow="ellipsis", pad=True)
    return cell.plain


def fixed_width_row(widths: tuple[int, ...], *values: object) -> str:
    cells = [fixed_width_cell(value, width) for value, width in zip(values[:-1], widths, strict=True)]
    return " ".join([*cells, terminal_plain(values[-1])])
