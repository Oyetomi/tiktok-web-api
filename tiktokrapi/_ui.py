"""Terminal rendering for the CLI: text measurement, tables, status line, and QR codes (stdlib only)."""
from __future__ import annotations

import itertools
import os
import shutil
import struct
import sys
import threading
import unicodedata
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone

MIN_WIDTH, MAX_WIDTH, PIPE_WIDTH = 40, 120, 100
READING_WIDTH = 84  # long text is easier to read when lines stay short
GUTTER = 2

_BIDI_CONTROLS = {*range(0x202A, 0x202F), *range(0x2066, 0x206A)}


# --- text -----------------------------------------------------------------------------------


def clean(text: str | None) -> str:
    """Collapse whitespace and drop control characters.

    Captions, names, and messages are written by strangers, so escape sequences in them must
    never reach the terminal.
    """
    kept = (
        " " if ch.isspace() else ch
        for ch in text or ""
        if ch.isspace() or (unicodedata.category(ch) != "Cc" and ord(ch) not in _BIDI_CONTROLS)
    )
    return " ".join("".join(kept).split())


def _clusters(text: str) -> Iterator[tuple[str, int]]:
    """Yield `(cluster, cell_width)`, keeping emoji sequences and accents in one piece."""
    cur, width = "", 0
    joined = flag_open = False
    for ch in text:
        cp = ord(ch)
        if cur:
            if cp == 0xFE0F:  # emoji presentation makes a narrow symbol wide
                cur, width = cur + ch, 2
                continue
            if cp == 0x200D:
                cur, joined = cur + ch, width == 2
                continue
            if joined or (width == 2 and 0x1F3FB <= cp <= 0x1F3FF):
                cur, joined = cur + ch, False
                continue
            if unicodedata.category(ch) in ("Mn", "Me", "Cf"):
                cur += ch
                continue
        is_flag = 0x1F1E6 <= cp <= 0x1F1FF
        if is_flag and flag_open:
            cur, flag_open = cur + ch, False
            continue
        if cur:
            yield cur, width
        cur, flag_open = ch, is_flag
        wide = is_flag or unicodedata.east_asian_width(ch) in ("W", "F")
        width = 0 if unicodedata.category(ch) in ("Mn", "Me", "Cf") else 2 if wide else 1
    if cur:
        yield cur, width


def cell_width(text: str) -> int:
    """Number of terminal columns `text` occupies."""
    return len(text) if text.isascii() else sum(w for _, w in _clusters(text))


def _take(text: str, width: int) -> str:
    out, used = [], 0
    for cluster, w in _clusters(text):
        if used + w > width:
            break
        out.append(cluster)
        used += w
    return "".join(out)


def truncate(text: str, width: int) -> str:
    """Shorten to `width` columns, preferring a word boundary."""
    if cell_width(text) <= width:
        return text
    cut = _take(text, max(0, width - 1))
    head = cut.rsplit(" ", 1)[0]
    if cell_width(head) >= width * 0.6:
        cut = head
    return cut.rstrip(" ,;:-.") + "…"


def wrap(text: str, width: int) -> list[str]:
    """Wrap to `width` columns; words that cannot fit (or CJK text) break mid-word."""
    lines, line, used = [], "", 0
    for word in text.split():
        w = cell_width(word)
        if line and used + 1 + w <= width:
            line, used = f"{line} {word}", used + 1 + w
            continue
        if line:
            lines.append(line)
        while w > width:
            part = _take(word, width) or word[0]
            lines.append(part)
            word = word[len(part):]
            w = cell_width(word)
        line, used = word, w
    return [*lines, line] if line else lines


# --- values ---------------------------------------------------------------------------------


def count(n: int | None) -> str:
    """1234 -> 1.2K."""
    if n is None:
        return "–"
    if n < 1000:
        return str(n)
    value, units = float(n), ["K", "M", "B", "T"]
    unit = ""
    while units and round(value, 1) >= 1000:
        value, unit = value / 1000, units.pop(0)
    return f"{value:.1f}".removesuffix(".0") + unit


def plural(n: int, one: str, many: str | None = None) -> str:
    return f"{count(n)} {one if n == 1 else many or one + 's'}"


def duration(seconds: int | None) -> str:
    """63 -> 1:03."""
    if not seconds or seconds <= 0:
        return ""
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def file_size(num: int) -> str:
    if num < 1024:
        return f"{num} B"
    if num < 1024 * 1024:
        return f"{num / 1024:.0f} KB"
    return f"{num / (1024 * 1024):.1f} MB"


def local_time(ts: int | None) -> datetime | None:
    """Convert a TikTok timestamp to local time. Messages use milliseconds, everything else seconds."""
    if not ts:
        return None
    return datetime.fromtimestamp(ts / 1000 if ts > 10_000_000_000 else ts, tz=timezone.utc).astimezone()


def age(ts: int | None, now: datetime | None = None) -> str:
    """Compact relative time: now, 5m, 3h, 12d, 4mo, 2y."""
    when = local_time(ts)
    if when is None:
        return "–"
    secs = max(0, ((now or datetime.now(timezone.utc)) - when).total_seconds())
    for limit, size, unit in ((60, 0, "now"), (3600, 60, "m"), (86400, 3600, "h"), (30 * 86400, 86400, "d"),
                              (365 * 86400, 30 * 86400, "mo")):
        if secs < limit:
            return f"{int(secs // size)}{unit}" if size else unit
    return f"{int(secs // (365 * 86400))}y"


def date(ts: int | None) -> str:
    """`21 Dec 2026 (8d ago)`."""
    when = local_time(ts)
    if when is None:
        return ""
    rel = age(ts)
    return f"{when.day} {when:%b %Y} ({'just now' if rel == 'now' else rel + ' ago'})"


# --- output ---------------------------------------------------------------------------------


@dataclass
class Row:
    """One table entry: a title with numeric cells, and a quieter second line."""

    title: str
    cells: list[str]
    below: str = ""
    mark: str = ""
    muted: bool = False


@dataclass
class UI:
    """Styling and layout for one command run. Plain text when output is piped."""

    color: bool = False
    tty: bool = False
    width: int = PIPE_WIDTH
    status_line: bool = False
    current: Status | None = field(default=None, repr=False)
    """The latest status line."""

    @classmethod
    def detect(cls, *, no_color: bool = False) -> UI:
        dumb = os.environ.get("TERM") == "dumb"
        tty = sys.stdout.isatty() and not dumb
        cols = shutil.get_terminal_size(fallback=(PIPE_WIDTH, 24)).columns if tty else PIPE_WIDTH
        return cls(
            color=tty and not no_color and not os.environ.get("NO_COLOR"),
            tty=tty,
            width=max(MIN_WIDTH, min(cols, MAX_WIDTH)),
            status_line=sys.stderr.isatty() and not dumb,
        )

    def _sgr(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.color and text else text

    def bold(self, text: str) -> str:
        return self._sgr("1", text)

    def dim(self, text: str) -> str:
        return self._sgr("2", text)

    def accent(self, text: str) -> str:
        return self._sgr("36", text)

    def good(self, text: str) -> str:
        return self._sgr("32", text)

    def warn(self, text: str) -> str:
        return self._sgr("33", text)

    def bad(self, text: str) -> str:
        return self._sgr("1;31", text)

    @property
    def reading_width(self) -> int:
        return min(self.width, READING_WIDTH)

    def links(self, items: list[tuple[str, str, int]]) -> list[str]:
        """Style `(url, short_fallback, room)` links so they all fit.

        A link is never cut, so it can always be copied. If one is too long, the whole list
        switches to a shorter form together: no `https://www.`, then the fallback (which may be empty).
        """
        forms = [lambda url, _: url, lambda url, _: url.removeprefix("https://www."), lambda _, alt: alt]
        shown = [url for url, _, _ in items]
        for form in forms if self.tty else ():
            shown = [form(url, alt) for url, alt, _ in items]
            if all(len(text) <= room for text, (_, _, room) in zip(shown, items, strict=True)):
                break
        if not self.color:
            return shown
        return [f"\033]8;;{url}\033\\{self.dim(text)}\033]8;;\033\\" if text else ""
                for text, (url, _, _) in zip(shown, items, strict=True)]

    def link(self, url: str, room: int, fallback: str = "") -> str:
        return self.links([(url, fallback or url.removeprefix("https://www."), room)])[0]

    def dots(self, *parts: str) -> str:
        return self.dim(" · ").join(p for p in parts if p)

    def heading(self, title: str, *notes: str) -> None:
        note = " · ".join(n for n in notes if n)
        print(f"{self.bold(title)}  {self.dim(note)}" if note else self.bold(title))
        print()

    def empty(self, message: str) -> None:
        print(self.dim(message))

    def paragraph(self, text: str, *, indent: int = 0) -> None:
        for ln in wrap(text, self.reading_width - indent):
            print(" " * indent + ln)

    def stats(self, items: list[tuple[int | None, str]]) -> None:
        """Big numbers above small labels, wrapping to more rows on narrow terminals."""
        cells = [(count(n), label) for n, label in items]
        rows: list[list[tuple[str, str, int]]] = [[]]
        used = 0
        for value, label in cells:
            w = max(len(value), len(label)) + 3
            if rows[-1] and used + w > self.width:
                rows.append([])
                used = 0
            rows[-1].append((value, label, w))
            used += w
        for row in rows:
            print("".join(self.bold(v) + " " * (w - len(v)) for v, _, w in row).rstrip())
            print("".join(self.dim(lb) + " " * (w - len(lb)) for _, lb, w in row).rstrip())

    def fields(self, items: list[tuple[str, str]]) -> None:
        """Aligned `label  value` lines. Values are printed as given, so style them first."""
        pad = max(len(k) for k, _ in items) + GUTTER
        for key, value in items:
            print(f"{self.dim(key)}{' ' * (pad - len(key))}{value}")

    def bars(self, title: str, items: list[tuple[str, float | None, str]]) -> None:
        """A bar per `(label, size, value)` line, scaled to the largest. A size of None is unknown."""
        print(self.bold(title))
        names = max(cell_width(label) for label, _, _ in items)
        values = max(cell_width(value) for _, _, value in items)
        top = max((size or 0 for _, size, _ in items), default=0) or 1
        room = max(8, min(36, self.width - names - values - 2 * GUTTER))
        for label, size, value in items:
            bar = "━" * max(1, round((size or 0) / top * room)) if size else ""
            lead = f"{label}{' ' * (names - cell_width(label) + GUTTER)}{' ' * (values - cell_width(value))}"
            print(f"{lead}{self.dim(value) if size is None else value}  {self.accent(bar) if bar else ''}".rstrip())

    @staticmethod
    def table_indent(rows: int) -> int:
        return len(str(rows)) + GUTTER

    def table(self, title: str, note: str, columns: list[tuple[str, int]], rows: list[Row]) -> None:
        """Print rows with right-aligned numeric columns under one combined heading line.

        `columns` is `(label, priority)`; the lowest priorities are hidden first when the
        terminal is too narrow to leave a readable title.
        """
        lead = self.table_indent(len(rows))
        widths = [max(len(lb), *(len(r.cells[i]) for r in rows)) for i, (lb, _) in enumerate(columns)]
        shown = [i for i in range(len(columns)) if any(r.cells[i] not in ("", "–") for r in rows)]
        while len(shown) > 1 and self.width - lead - sum(widths[i] + GUTTER for i in shown) < 40:
            shown.remove(min(shown, key=lambda i: columns[i][1]))
        marks = [cell_width(r.mark) + 1 if r.mark else 0 for r in rows]
        head_w = cell_width(title) + (cell_width(note) + 2 if note else 0)
        # Keep the numbers next to the text when every title is short.
        needed = max(head_w - lead, *(cell_width(r.title) + m for r, m in zip(rows, marks, strict=True)))
        title_w = min(self.width - lead - sum(widths[i] + GUTTER for i in shown), needed + GUTTER)

        def right(values: list[str], paint: Callable[[str], str]) -> str:
            return "".join(" " * (GUTTER + widths[i] - len(v)) + paint(v)
                           for i, v in zip(shown, values, strict=True))

        # Terminals disagree about emoji widths, so jump to the column instead of trusting spaces.
        jump = f"\033[{lead + title_w + 1}G" if self.tty else ""
        labels = right([columns[i][0] for i in shown], self.dim)
        heading = self.bold(title) + (f"  {self.dim(note)}" if note else "")
        if head_w <= lead + title_w:
            print(f"{heading}{' ' * (lead + title_w - head_w)}{jump}{labels}")
        else:
            print(f"{heading}\n{' ' * (lead + title_w)}{labels}")
        for n, (row, mark_w) in enumerate(zip(rows, marks, strict=True), 1):
            text = truncate(row.title, title_w - mark_w)
            fill = " " * max(0, title_w - cell_width(text) - mark_w)
            styled = self.dim(text) if row.muted else self.bold(text)
            if row.mark:
                styled += f" {self.accent(row.mark)}"
            cells = right([row.cells[i] for i in shown], str)
            print(f"{self.dim(f'{n:>{lead - GUTTER}}')}  {styled}{fill}{jump}{cells}")
            if row.below:
                print(f"{' ' * lead}{row.below}")

    def status(self, message: str) -> Status:
        self.current = Status(message, enabled=self.status_line, color=self.color)
        return self.current


class Status:
    """A spinner on stderr that erases itself. Silent when stderr is not a terminal."""

    def __init__(self, message: str, *, enabled: bool, color: bool) -> None:
        self.message = message
        self._enabled = enabled
        self._color = color
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def update(self, message: str) -> None:
        self.message = message

    def print(self, text: str) -> None:
        """Print to stdout without colliding with the spinner."""
        with self._lock:
            if self._thread:
                sys.stderr.write("\r\033[2K")
                sys.stderr.flush()
            print(text, flush=True)

    def _spin(self) -> None:
        for frame in itertools.cycle("⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"):
            mark = f"\033[36m{frame}\033[0m" if self._color else frame
            with self._lock:
                sys.stderr.write(f"\r\033[2K{mark} {self.message}")
                sys.stderr.flush()
            if self._stop.wait(0.09):
                return

    def __enter__(self) -> Status:
        if self._enabled:
            self._thread = threading.Thread(target=self._spin, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        if self._thread:
            self._stop.set()
            self._thread.join()
            sys.stderr.write("\r\033[2K")
            sys.stderr.flush()


# --- QR codes -------------------------------------------------------------------------------


def _png_dark_pixels(png: bytes) -> list[list[bool]] | None:
    """Decode a non-interlaced greyscale, palette, or RGB(A) PNG to a dark/light grid."""
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos, idat, palette = 8, b"", b""
    header: tuple[int, ...] = ()
    while pos + 8 <= len(png):
        size, kind = struct.unpack(">I4s", png[pos:pos + 8])
        body = png[pos + 8:pos + 8 + size]
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"PLTE":
            palette = body
        elif kind == b"IDAT":
            idat += body
        pos += size + 12
    if not header:
        return None
    width, height, depth, kind_id, _, _, interlaced = header
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(kind_id)
    if interlaced or channels is None or (depth != 8 and (channels > 1 or depth > 8)):
        return None
    stride, step = (width * channels * depth + 7) // 8, max(1, channels * depth // 8)
    data = zlib.decompress(idat)
    prev, grid = bytearray(stride), []
    for y in range(height):
        start = y * (stride + 1)
        mode, line = data[start], bytearray(data[start + 1:start + 1 + stride])
        for i in range(stride if mode else 0):
            a, b = line[i - step] if i >= step else 0, prev[i]
            c = prev[i - step] if i >= step else 0
            if mode == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                guess = a if pa <= pb and pa <= pc else b if pb <= pc else c
            else:
                guess = (0, a, b, (a + b) // 2)[mode]
            line[i] = (line[i] + guess) & 0xFF
        prev = line
        row = []
        for x in range(width):
            if depth == 8:
                value = line[x * channels]
            else:
                value = (line[x * depth // 8] >> (8 - depth - x * depth % 8)) & ((1 << depth) - 1)
            if kind_id == 3:
                value = palette[value * 3]
            elif depth < 8:
                value = value * 255 // ((1 << depth) - 1)
            row.append(value < 128)
        grid.append(row)
    return grid


def qr_modules(png: bytes) -> list[list[bool]] | None:
    """Read the module grid out of a QR code image, or None if it does not look like one."""
    try:
        pixels = _png_dark_pixels(png)
    except (IndexError, ValueError, struct.error, zlib.error):
        return None
    if not pixels or not any(map(any, pixels)):
        return None
    ys = [y for y, row in enumerate(pixels) if any(row)]
    xs = [x for x in range(len(pixels[0])) if any(row[x] for row in pixels)]
    top, left = ys[0], xs[0]
    side_y, side_x = ys[-1] - top + 1, xs[-1] - left + 1
    corner = next((i for i, dark in enumerate(pixels[top][left:]) if not dark), 0)
    if not corner:
        return None
    # The top-left finder pattern is 7 modules wide; valid sizes are 21, 25, 29, ...
    size = round((side_x * 7 / corner - 17) / 4) * 4 + 17
    if not 21 <= size <= 177 or abs(side_x - side_y) > 2:
        return None
    grid = [
        [pixels[top + int((y + 0.5) * side_y / size)][left + int((x + 0.5) * side_x / size)] for x in range(size)]
        for y in range(size)
    ]
    finder = [all(row) for row in (grid[0][:7], grid[6][:7], grid[0][-7:], grid[-1][:7])]
    return grid if all(finder) and not any(grid[7][:8]) else None


def render_qr(modules: list[list[bool]]) -> str:
    """Draw a QR code with half blocks, always black on white so it scans on any theme."""
    size = len(modules) + 4
    blank = [False] * size
    grid = [blank, blank, *([False, False, *row, False, False] for row in modules), blank, blank]
    if len(grid) % 2:
        grid.append(blank)
    return "\n".join(
        "\033[38;5;16;48;5;231m"
        + "".join(" ▀▄█"[top + 2 * bottom] for top, bottom in zip(grid[y], grid[y + 1], strict=True))
        + "\033[0m"
        for y in range(0, len(grid), 2)
    )
