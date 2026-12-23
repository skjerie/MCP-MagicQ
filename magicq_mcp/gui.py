"""Drive the MagicQ PC window (Windows only) for what OSC / HTTP cannot do: add a *standard* FX and edit its parameters.

Safety rules:
- acts only on the top-level window titled "MagicQ PC"; refuses to send input if that window cannot be made foreground;
- every change is verified afterwards through the read-only web page (prog.html?3=x), never trusted blindly;
- coordinates are the reference layout (1918x1039 window) scaled to the real window size, and the result is checked.
The user's mouse/keyboard are used while this runs: do not touch them for ~10 s per call.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import html
import re
import time
import urllib.request

REF_W, REF_H = 1918, 1039
TITLE = "MagicQ PC"

# reference coordinates (window-relative, 1918x1039)
PROG_KEY = (1709, 243)
VIEW_FX = (322, 89)
VIEW_FX_PROBE = (322, 75)           # turns blue when Prog -> View FX is active
ADD_FX = (699, 89)
HEADER_FIRST_CELL = (235, 169)       # first cell of the "All" FX row in Prog -> View FX
CATEGORY_X = {"user": 215, "intensity": 281, "position": 347, "colour": 413, "beam": 479, "any": 545, "old": 611, "pixmap": 677}
TILE_Y = (187, 228)
TILE_X0, TILE_DX, TILES_PER_ROW = 215, 66, 20
CANCEL_DIALOG = (844, 359)
# "Use FX on head sub elements?" (LED bars / pixel heads): Dup elements | Include elements | Inc elements (synced)
ELEMENT_BUTTONS = {"dup": (764, 210), "include": (843, 210), "synced": (922, 210)}
ELEMENT_CANCEL = (844, 280)

# on-screen keypad (Full panel): client coordinates relative to the BOTTOM-RIGHT corner - the same for every window size
KEYPAD = {"INT": (-214, -173), "POS": (-244, -143), "COL": (-214, -143), "BEAM": (-184, -143),
          "THRU": (-124, -173), "/": (-94, -173), "*": (-64, -173), "-": (-34, -173),
          "7": (-124, -143), "8": (-94, -143), "9": (-64, -143), "+": (-34, -143),
          "4": (-124, -113), "5": (-94, -113), "6": (-64, -113), "1": (-124, -83), "2": (-94, -83), "3": (-64, -83),
          "0": (-124, -53), ".": (-94, -53), "ENTER": (-49, -53)}
PALETTE_KEY = {"intensity_palette": "INT", "position": "POS", "colour": "COL", "color": "COL", "beam": "BEAM"}
PALETTE_TIME_RE = re.compile(r"^(\d+(?:\.\d+)?)(?:/(\d+(?:\.\d+)?)(?=\*))?(\*[+\-/.]?)?$")


def parse_palette_time(t) -> tuple[str, str]:
    """'5*+' -> (what is typed, what the web page shows): ('5*+', '5.00*+s'). Raises ValueError on anything else."""
    s = re.sub(r"\s", "", str(t)).replace(",", ".")
    m = PALETTE_TIME_RE.match(s)
    if not m:
        raise ValueError(f"bad palette time {t!r}; use 5 (plain fade), 5* (fan), 5*/ (reverse), 5*+ (into centre), 5*- (centre out), "
                         "5*. (random) or total/per-head like 10/2*+")
    shown = f"{float(m.group(1)):.2f}" + (f"/{float(m.group(2)):.2f}" if m.group(2) else "") + (m.group(3) or "") + "s"
    return s, shown


# order of columns of the FX spreadsheet (as in the web header)
COLUMNS = ["Head name", "Attrib", "Speed", "Xfade", "Size", "Spd type", "0 size", "Dir", "Spread", "Parts", "Segment",
           "Add", "Width", "Group spread", "Eles", "Init offset", "Track out", "Rnd", "One shot", "Group offset"]
NUMERIC = {"Speed", "Xfade", "Size", "Width", "Init offset", "Group offset"}

# tile order of the standard FX folders (show/fx), alphabetical as MagicQ lists them
FX_TILES = {
    "intensity": ["2flicker", "2flickersync", "2int", "dim chase", "dim ramp down", "dim ramp", "flicker", "flickerdown",
                  "flickersync", "flickerup", "flickerxfade", "rndchase"],
    "position": ["2pos", "2posdamped", "2posdim", "3pos", "3posdamped", "4pos", "4posdamped", "burst1", "burst2", "burst3",
                 "circle", "cross", "diamond", "figof8", "figof8vert", "follow1", "lift1", "lift2", "pan", "pandm",
                 "pandimxfade", "pansine", "poscoldim", "posdm", "solo", "spider", "square", "tilt", "tiltdim",
                 "tiltdimxfade", "tiltsine", "zigzag", "zigzag2"],
}
FX_DISPLAY = {"dim chase": "Dim Chase", "circle": "Circle", "square": "Square", "diamond": "Diamond", "pan": "Pan",
              "tilt": "Tilt"}

_u = ctypes.windll.user32 if hasattr(ctypes, "windll") else None


class GuiError(RuntimeError):
    pass


def _windows() -> list[tuple[int, str, tuple[int, int, int, int]]]:
    res: list = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(h, _):
        n = _u.GetWindowTextLengthW(h)
        if n and _u.IsWindowVisible(h) | _u.IsIconic(h):
            b = ctypes.create_unicode_buffer(n + 1)
            _u.GetWindowTextW(h, b, n + 1)
            if b.value == TITLE:
                r = wt.RECT()
                _u.GetWindowRect(h, ctypes.byref(r))
                res.append((h, b.value, (r.left, r.top, r.right, r.bottom)))
        return True

    _u.EnumWindows(cb, 0)
    return res


class MagicQGui:
    def __init__(self, http_base: str = "http://127.0.0.1:8080"):
        if _u is None:
            raise GuiError("GUI control is Windows-only")
        _u.SetProcessDPIAware()
        self.http = http_base

    # ---- window primitives -------------------------------------------------------------------------------
    def _hwnd(self) -> int:
        w = _windows()
        if not w:
            raise GuiError(f"window '{TITLE}' not found - is MagicQ PC running?")
        return w[0][0]

    def focus(self) -> int:
        h = self._hwnd()
        if _u.IsIconic(h):
            _u.ShowWindow(h, 9)
            time.sleep(0.6)
        for _ in range(4):
            if _u.GetForegroundWindow() == h:
                self._normalize(h)
                return h
            _u.keybd_event(0x12, 0, 0, 0)
            _u.keybd_event(0x12, 0, 2, 0)  # an ALT tap lifts Windows' foreground lock
            _u.SetForegroundWindow(h)
            time.sleep(0.3)
        raise GuiError("could not bring MagicQ PC to the foreground - refusing to send input")

    def _normalize(self, h: int) -> None:
        """MagicQ's button layout is not proportional to the window size, and after a restart the window comes up maximized.
        All click coordinates are valid for REF_W x REF_H, so put the window back to exactly that size."""
        l, t, r, b = _windows()[0][2]
        if abs((r - l) - REF_W) <= 24 and abs((b - t) - REF_H) <= 24:
            return
        if _u.IsZoomed(h):
            _u.ShowWindow(h, 9)
            time.sleep(0.5)
        _u.SetWindowPos(h, 0, 40, 30, REF_W, REF_H, 0x0044)   # SWP_NOZORDER | SWP_SHOWWINDOW
        time.sleep(0.9)

    def rect(self) -> tuple[int, int, int, int]:
        self.focus()
        return _windows()[0][2]

    def _abs(self, x: int, y: int) -> tuple[int, int]:
        l, t, r, b = self.rect()
        return l + round(x * (r - l) / REF_W), t + round(y * (b - t) / REF_H)

    def click(self, xy: tuple[int, int], double: bool = False) -> None:
        ax, ay = self._abs(*xy)
        _u.SetCursorPos(ax, ay)
        time.sleep(0.08)
        for _ in range(2 if double else 1):
            _u.mouse_event(2, 0, 0, 0, 0)
            _u.mouse_event(4, 0, 0, 0, 0)
            time.sleep(0.07)
        time.sleep(0.35)

    def key(self, vk: int, times: int = 1) -> None:
        self.focus()
        for _ in range(times):
            _u.keybd_event(vk, 0, 0, 0)
            _u.keybd_event(vk, 0, 2, 0)
            time.sleep(0.07)
        time.sleep(0.1)

    def type_text(self, s: str) -> None:
        self.focus()
        for ch in s:
            _u.keybd_event(_u.VkKeyScanW(ord(ch)) & 0xFF, 0, 0, 0)
            _u.keybd_event(_u.VkKeyScanW(ord(ch)) & 0xFF, 0, 2, 0)
            time.sleep(0.04)

    def pixel(self, xy: tuple[int, int]) -> tuple[int, int, int]:
        from PIL import ImageGrab  # lazy: only GUI users need Pillow

        l, t, r, b = self.rect()
        img = ImageGrab.grab(bbox=(l, t, r, b), all_screens=True)
        x, y = round(xy[0] * img.size[0] / REF_W), round(xy[1] * img.size[1] / REF_H)
        return img.getpixel((x, y))[:3]

    def screenshot(self, path: str) -> str:
        from PIL import ImageGrab

        ImageGrab.grab(bbox=self.rect(), all_screens=True).save(path)
        return path

    # ---- read-back through the web server ---------------------------------------------------------------
    def fx_state(self) -> tuple[list[str], dict[str, str]]:
        t = urllib.request.urlopen(f"{self.http}/prog.html?3=x", timeout=6).read().decode("latin-1")
        head = [html.unescape(h).strip() for h in re.findall(r"<TH>([^<]*)", t)]
        rows = [[html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in re.split(r"<TD>", r)[1:]] for r in re.split(r"<TR>", t)[2:]]
        rows = [r for r in rows if any(r)]
        names = [r[0] for r in rows if r[0] and r[0] != "All"]
        row = next((dict(zip(head, r)) for r in rows if r and r[0] == "All"), {})
        return names, row

    def fx_rows(self) -> list[dict[str, str]]:
        """Parameter row of every FX in the programmer, in the order they were added (the 'All' header row is not included)."""
        t = urllib.request.urlopen(f"{self.http}/prog.html?3=x", timeout=6).read().decode("latin-1")
        head = [html.unescape(h).strip() for h in re.findall(r"<TH>([^<]*)", t)]
        rows = [[html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in re.split(r"<TD>", r)[1:]] for r in re.split(r"<TR>", t)[2:]]
        rows = [r for r in rows if any(r)][1:]                  # drop the 'All' header row
        out = []
        for i in range(0, len(rows) - 1, 2):                    # name row, parameter row, name row, ...
            d = dict(zip(head, rows[i + 1]))
            d["_fx"] = rows[i][0]
            d["_heads"] = rows[i][1] if len(rows[i]) > 1 else ""
            out.append(d)
        return out

    # ---- palettes with time: background keypad, no mouse / focus / resize ----------------------------------
    def press_keypad(self, k: str) -> None:
        """Press one on-screen keypad key with window messages: the cursor and focus stay where they are, any window size works."""
        h = self._hwnd()
        if _u.IsIconic(h):
            raise GuiError("MagicQ PC is minimized - open its window (it may stay behind other windows)")
        r = wt.RECT()
        _u.GetClientRect(h, ctypes.byref(r))
        dx, dy = KEYPAD[k]
        lp = (((r.bottom + dy) & 0xFFFF) << 16) | ((r.right + dx) & 0xFFFF)
        _u.PostMessageW(h, 0x0200, 0, lp)      # move, left down, left up
        _u.PostMessageW(h, 0x0201, 1, lp)
        time.sleep(0.06)
        _u.PostMessageW(h, 0x0202, 0, lp)
        time.sleep(0.12)

    def palette_times(self) -> list[list[str]]:
        """Rows (cells) of the programmer times view: prog.html?4=x."""
        t = urllib.request.urlopen(f"{self.http}/prog.html?4=x", timeout=6).read().decode("latin-1")
        rows = [[html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in r.split("<TD>")[1:]] for r in t.split("<TR>")]
        return [r for r in rows if any(r)]

    def programmer_table(self, tab: int) -> dict[int, list[str]]:
        """Programmer rows by group number: tab 1 = values, 4 = times. Cells: 3 intensity, 4-5 position, 6+ colour / beam."""
        t = urllib.request.urlopen(f"{self.http}/prog.html?{int(tab)}=x", timeout=8).read().decode("latin-1")
        out: dict[int, list[str]] = {}
        for r in t.split("<TR>"):
            c = [html.unescape(re.sub(r"<[^>]+>", "", x)).strip() for x in r.split("<TD>")[1:]]
            m = re.match(r"Group (\d+)$", c[0]) if c else None
            if m:
                out[int(m.group(1))] = c
        return out

    def palette_timed(self, kind: str, palette_id: int, t: str) -> str:
        """Type e.g. COL 2 / 5 * + ENTER on the on-screen keypad. Touches only the SELECTED heads (unlike CREP 10/11/12)."""
        typed, shown = parse_palette_time(t)
        for k in [PALETTE_KEY[kind], *str(int(palette_id)), "/", *typed, "ENTER"]:
            self.press_keypad(k)
        time.sleep(1.0)
        return shown

    # ---- high level --------------------------------------------------------------------------------------
    def _prog_fx_active(self) -> bool:
        r, g, b = self.pixel(VIEW_FX_PROBE)
        return b > 150 and r < 100

    def ensure_prog_fx(self) -> None:
        if self._prog_fx_active():
            return
        for _ in range(3):
            self.click(PROG_KEY)
            time.sleep(0.7)
            self.click(VIEW_FX)
            time.sleep(0.6)
            if self._prog_fx_active():
                return
        raise GuiError("could not open Programmer -> View FX")

    def _elements_dialog_open(self) -> bool:
        """The 'Use FX on head sub elements?' dialog: a dark question bar with a blue (default) button below it."""
        from PIL import ImageGrab
        l, t, r, b = self.rect()
        im = ImageGrab.grab(bbox=(l, t, r, b), all_screens=True).convert("RGB")
        sx, sy = im.width / REF_W, im.height / REF_H

        def frac(box, pred):
            x0, y0, x1, y1 = (int(box[0] * sx), int(box[1] * sy), int(box[2] * sx), int(box[3] * sy))
            px = [im.getpixel((x, y)) for x in range(x0, x1, 3) for y in range(y0, y1, 3)]
            return sum(1 for c in px if pred(c)) / max(1, len(px))

        blue = frac((730, 196, 800, 226), lambda c: c[2] > 190 and c[0] < 60 and c[1] < 60)
        bar = frac((660, 148, 1030, 184), lambda c: 50 < c[0] < 100 and abs(c[0] - c[1]) < 10 and abs(c[1] - c[2]) < 10)
        return blue > 0.35 and bar > 0.6

    def add_fx(self, name: str, category: str | None = None, elements: str = "include") -> str:
        """Add a standard FX (e.g. 'dim chase', 'circle') to the currently selected heads. Returns the FX name MagicQ shows."""
        key = name.strip().lower()
        cat = category or next((c for c, lst in FX_TILES.items() if key in lst), None)
        if not cat or key not in FX_TILES.get(cat, []):
            raise GuiError(f"unknown standard FX '{name}'. Known: " + ", ".join(sum(FX_TILES.values(), [])))
        idx = FX_TILES[cat].index(key)
        before, _ = self.fx_state()
        self.ensure_prog_fx()
        self.click(ADD_FX)
        time.sleep(1.0)
        self.click((CATEGORY_X[cat], TILE_Y[0]))
        time.sleep(1.0)
        self.click((TILE_X0 + TILE_DX * (idx % TILES_PER_ROW), TILE_Y[idx // TILES_PER_ROW]))
        time.sleep(1.3)
        if self._elements_dialog_open():
            if elements not in ELEMENT_BUTTONS:
                raise GuiError(f"elements must be one of {sorted(ELEMENT_BUTTONS)}")
            self.click(ELEMENT_BUTTONS[elements])
            time.sleep(1.2)
        names, _ = self.fx_state()
        if len(names) <= len(before):
            self.click(CANCEL_DIALOG)  # a palette-select dialog (or nothing) is open: back out
            raise GuiError(f"FX '{name}' was not added (select heads first; some FX ask for a palette - not supported)")
        return names[-1]

    FX_ROW_Y0, FX_ROW_DY, FX_ROW_X = 223, 54, 195        # parameter row of FX #1 (y), spacing between FX blocks, first cell (x)

    def set_param(self, column: str, value: str, row: int = 0) -> str:
        """Set one column. row=0 edits the 'All FX' header row (affects every FX in the programmer); row=k (1-based) edits the
        parameter row of the k-th FX. Numeric columns take a value; option columns are cycled with Enter until the web page shows
        `value`."""
        if column not in COLUMNS:
            raise GuiError(f"unknown FX column '{column}'")
        if row > 5:
            raise GuiError("only the first 5 FX of the programmer are addressable (the spreadsheet scrolls)")
        steps = COLUMNS.index(column)
        self.ensure_prog_fx()
        self.click(HEADER_FIRST_CELL if row == 0 else (self.FX_ROW_X, self.FX_ROW_Y0 + self.FX_ROW_DY * (row - 1)))
        self.key(0x27, steps)  # Right arrow
        read = (lambda: self.fx_state()[1]) if row == 0 else (lambda: (self.fx_rows() + [{}] * 6)[row - 1])
        if column in NUMERIC:
            self.type_text(str(value))
            self.key(0x0D)
            time.sleep(0.5)
        else:
            for _ in range(24):
                if read().get(column, "").lower() == str(value).lower():
                    break
                self.key(0x0D)
                time.sleep(0.35)
        return read().get(column, "")

