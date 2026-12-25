"""Puts the text of a card into columns if it would not fit on the screen otherwise."""

from dataclasses import dataclass
from itertools import combinations, pairwise

from rich.console import Console
from rich.text import Text

from loro.screens import theme

NORMAL = 76  # width of the text on a card, and the most that is easy to read
NARROW = 52  # the least that the table of verb forms needs
GAP = 4
SCROLLBAR = 2


@dataclass(frozen=True)
class Arranged:
    text: Text
    width: int
    fits: bool


def arrange(text: Text, room: int, height: int, console: Console) -> Arranged:
    """Room is the greatest possible width. One column of the normal width if that fits, then
    as many columns as needed. Without room for two, one wide column."""
    text = text.copy()
    text.rstrip()
    blocks = _blocks(text)
    normal = min(NORMAL, room)
    if _height([b.wrap(console, normal) for b in blocks]) <= height:
        return Arranged(text, normal, True)
    found = Arranged(text, room, False)
    most = min((room + GAP) // (NARROW + GAP), len(blocks))
    for count in range(min(2, most), most + 1):
        for spare in (0, SCROLLBAR):  # the scrollbar only takes space if it is needed
            found = _columns(blocks, count, room - spare, height, console)
            if found.fits:
                return found
    if most < 2:
        fits = _height([b.wrap(console, room) for b in blocks]) <= height
        return Arranged(text, room, fits)
    return Arranged(found.text, found.width + SCROLLBAR, False)


def _blocks(text: Text) -> list[Text]:
    """The paragraphs. A heading stays with what follows it."""
    blocks: list[list[Text]] = [[]]
    for line in text.split("\n", allow_blank=True):
        if line.plain.strip():
            blocks[-1].append(line)
        elif blocks[-1] and not (len(blocks[-1]) == 1 and _is_heading(blocks[-1][0])):
            blocks.append([])
        elif blocks[-1]:
            blocks[-1].append(line)
    return [Text("\n").join(b) for b in blocks if b]


def _is_heading(text: Text) -> bool:
    return text.style == theme.HEADING or any(
        s.style == theme.HEADING and s.start == 0 for s in text.spans
    )


def _height(wrapped: list) -> int:
    return sum(len(lines) for lines in wrapped) + max(0, len(wrapped) - 1)


def _lines(wrapped: list) -> list[Text]:
    """Every line by itself, with the empty ones between paragraphs."""
    lines: list[Text] = []
    for block in wrapped:
        lines += [Text(), *block] if lines else [*block]
    return lines


def _flow(lines: list[Text], count: int) -> list[list[Text]]:
    """As even as possible, without a heading or an empty line at the wrong end of a column."""
    height = -(-len(lines) // count)
    while True:
        columns, rest = [], lines
        for _ in range(count):
            while rest and not rest[0].plain.strip():
                rest = rest[1:]
            end = min(height, len(rest))
            while 0 < end < len(rest) and (
                _is_heading(rest[end - 1]) or not rest[end - 1].plain.strip()
            ):
                end -= 1
            columns.append(rest[:end])
            rest = rest[end:]
        if not rest:
            return columns
        height += 1


def _columns(blocks: list[Text], count: int, room: int, height: int, console: Console) -> Arranged:
    width = min(NORMAL, (room - GAP * (count - 1)) // count)
    wrapped = [b.wrap(console, width) for b in blocks]

    def cost(breaks: tuple[int, ...]) -> tuple[int, int, int]:
        """What fits is good enough, then a column should begin with a heading."""
        tallest = max(_height(wrapped[a:b]) for a, b in pairwise((0, *breaks, len(blocks))))
        plain = sum(not _is_heading(blocks[i]) for i in breaks)
        return max(tallest, height), plain, tallest

    breaks = min(combinations(range(1, len(blocks)), count - 1), key=cost)
    columns: list[list[Text]] = []
    for a, b in pairwise((0, *breaks, len(blocks))):
        columns.append(_lines(wrapped[a:b]))
    if max(map(len, columns)) > height:  # paragraphs may go on in the next column
        columns = _flow(_lines(wrapped), count)
    rows = []
    for i in range(max(map(len, columns))):
        row = Text()
        for n, lines in enumerate(columns):
            row.append(" " * (n * (width + GAP) - row.cell_len))
            if i < len(lines):
                row.append_text(lines[i])
        rows.append(row)
    total = count * width + GAP * (count - 1)
    return Arranged(Text("\n").join(rows), total, len(rows) <= height)
