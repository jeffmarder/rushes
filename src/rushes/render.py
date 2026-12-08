"""Render a session to a video: SESSION/NAME.mp4, plus a still after each command.

    rushes render [--out FILE] [--fps N] [--name TERMINAL] [--keep-frames] SESSION...

The frames are made in SESSION/frames and deleted once the video is encoded, unless --keep-frames.

Frame (1920x1080):
  +---------------------------------------------------------------+
  | title                    step                  fast-forward 8× |
  +---------------------------------------------------------------+
  |  the terminal, as it looked                                    |
  +---------------------------------------------------------------+
  |  caption, or the latest checks                                |
  +---------------------------------------------------------------+

Pacing: real time, except that a pause longer than --max-gap seconds is cut short (the header
says how much was skipped), and a command running longer than 8 seconds plays its first 4 in
real time and the rest in 4. The video holds on each command line, at the end of each command,
on checks and captions, so they can be read. Cards are full frames of their own.

Events it reads (the session's events.jsonl, "t" = unix time):
  terminal  name, cols, rows        a terminal recording starts (written by rushes run)
  cmd       text                    a command line, as typed (rushes run)
  exit      status, killed?         the command finished (rushes run)
  title     text                    the header's title (default: the session directory's name)
  step      text                    the header's middle
  caption   text, step?             the bottom bar
  check     text, ok (true/false)   a test's check: listed in the bottom bar
  card      title, sub?, seconds?   a full-frame card, inserted (takes no real time)
"""
import argparse
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pyte
from PIL import Image, ImageDraw, ImageFont

from . import session as sessions

W, H = 1920, 1080
TOP, CAPTION = 56, 150
BG, PANEL, TERM_BG, CAPTION_BG = (24, 27, 34), (36, 40, 50), (14, 16, 20), (10, 12, 16)
ACCENT = (151, 135, 230)      # a soft purple, light enough for a dark background
TEXT, DIM, FF = (236, 239, 244), (140, 148, 160), (255, 196, 0)
OK, FAIL = (120, 220, 140), (240, 100, 100)

# The terminal's 16 colours (pyte's names), as a dark theme shows them.
COLORS = {
    "black": (40, 44, 52), "red": (224, 108, 117), "green": (152, 195, 121), "brown": (229, 192, 123),
    "blue": (97, 175, 239), "magenta": (198, 120, 221), "cyan": (86, 182, 194), "white": (200, 204, 212),
    "brightblack": (110, 118, 130), "brightred": (255, 130, 140), "brightgreen": (180, 230, 150),
    "brightbrown": (255, 220, 150), "brightblue": (130, 200, 255), "brightmagenta": (220, 150, 240),
    "brightcyan": (120, 210, 220), "brightwhite": (255, 255, 255),
}

HOLD = {"cmd": 0.8, "exit": 1.5, "check": 0.9, "caption": 1.5, "step": 1.0}
LONG, FIRST, REST = 8.0, 4.0, 4.0     # a command longer than LONG s: FIRST s real time, the rest in REST s
CUT = 0.5                             # video seconds for a pause longer than --max-gap


def font(spec, size):
    path = subprocess.run(["fc-match", "-f", "%{file}", spec], capture_output=True, text=True).stdout
    return ImageFont.truetype(path, size)


class Fonts:
    def __init__(self):
        self.title = font("Noto Sans:bold", 26)
        self.small = font("Noto Sans", 22)
        self.cap = font("Noto Sans", 34)
        self.check = font("Noto Sans Mono", 28)
        self.card = font("Noto Sans:bold", 72)
        self.card2 = font("Noto Sans", 36)
        self.card3 = font("Noto Sans", 30)
        self._mono = {}

    def mono(self, size, bold=False):
        key = (size, bold)
        if key not in self._mono:
            self._mono[key] = font("Noto Sans Mono" + (":bold" if bold else ""), size)
        return self._mono[key]


def color(name, default):
    if name == "default":
        return default
    if name in COLORS:
        return COLORS[name]
    if re.fullmatch(r"[0-9a-fA-F]{6}", name):
        return tuple(int(name[i:i + 2], 16) for i in (0, 2, 4))
    return default


def plan(events, chunks, max_gap, fps):
    """Yield (real time, header note, hold reason or card event) for each video frame."""
    moments = sorted({t for t, stream, _ in chunks if stream == "O"} |
                     {e["t"] for e in events if e["type"] in HOLD or e["type"] == "card"})
    if not moments:
        return
    # A long command: its first FIRST s in real time, the rest in REST s.
    fast = []
    cmd = None
    for e in events:
        if e["type"] == "cmd":
            cmd = e["t"]
        elif e["type"] == "exit" and cmd is not None:
            if e["t"] - cmd > LONG:
                fast.append((cmd + FIRST, e["t"], (e["t"] - cmd - FIRST) / REST))
            cmd = None
    at = {}
    for e in events:
        at.setdefault(e["t"], []).append(e)

    def holds(t):
        for e in at.get(t, []):
            if e["type"] == "card":
                for _ in range(int(e.get("seconds", 5) * fps)):
                    yield t, "", e
            elif e["type"] in HOLD:
                for _ in range(int(HOLD[e["type"]] * fps)):
                    yield t, "", e["type"]

    yield from holds(moments[0])
    for a, b in zip(moments, moments[1:], strict=False):
        gap = b - a
        mult = next((m for s, e, m in fast if s <= a < e), 1.0)
        if gap > max_gap and gap / mult > max_gap:
            n = max(1, int(CUT * fps))
            note = f"skipped {duration(gap)}"
        else:
            n = int(gap / mult * fps)
            note = f"fast-forward {round(mult)}×" if mult > 1.5 else ""
        for k in range(n):
            yield a + gap * k / n, note, None
        yield from holds(b)


def duration(seconds):
    s = int(round(seconds))
    return f"{s // 60}m {s % 60:02d}s" if s >= 60 else f"{s}s"


class Renderer:
    def __init__(self, fonts, cols, rows, title):
        self.f, self.cols, self.rows, self.title = fonts, cols, rows, title
        # The terminal as large as the space allows.
        aw, ah = W - 64, H - TOP - CAPTION - 40
        size = int(min(aw / cols / 0.6, ah / rows / 1.2))
        while size > 8 and (fonts.mono(size).getlength("M") * cols > aw or int(size * 1.2) * rows > ah):
            size -= 1
        self.mono, self.bold = fonts.mono(size), fonts.mono(size, True)
        self.cw, self.lh = self.mono.getlength("M"), int(size * 1.2)
        self.tw, self.th = int(self.cw * cols) + 32, self.lh * rows + 24
        self.tx, self.ty = (W - self.tw) // 2, TOP + (H - TOP - CAPTION - self.th) // 2

    def frame(self, screen, state, note, elapsed):
        im = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(im)
        d.rectangle([0, 0, W, TOP], fill=PANEL)
        d.text((24, 12), self.title, font=self.f.title, fill=ACCENT)
        if state["step"]:
            d.text(((W - d.textlength(state["step"], font=self.f.small)) / 2, 16), state["step"],
                   font=self.f.small, fill=TEXT)
        right = (note or "real time") + f"   ·   {int(elapsed) // 60}:{int(elapsed) % 60:02d}"
        d.text((W - d.textlength(right, font=self.f.small) - 24, 16), right, font=self.f.small,
               fill=FF if note else DIM)
        self.terminal(d, screen)
        d.rectangle([0, H - CAPTION, W, H], fill=CAPTION_BG)
        d.rectangle([0, H - CAPTION, 8, H], fill=ACCENT)
        y = H - CAPTION + 16
        if state["checks"]:
            for e in state["checks"][-3:]:
                ok = e.get("ok") in (True, "true", "ok")
                label = "ok  " if ok else "FAIL"
                d.text((40, y), label, font=self.f.check, fill=OK if ok else FAIL)
                x = 40 + d.textlength("FAIL  ", font=self.f.check)
                d.text((x, y), e.get("text", ""), font=self.f.check, fill=TEXT)
                y += 40
        else:
            for line in textwrap.wrap(state["caption"], 92)[:3]:
                d.text((40, y), line, font=self.f.cap, fill=TEXT)
                y += 44
        return im

    def terminal(self, d, screen):
        x0, y0 = self.tx, self.ty
        d.rectangle([x0, y0, x0 + self.tw, y0 + self.th], fill=TERM_BG, outline=(70, 76, 90))
        x0, y0 = x0 + 16, y0 + 12
        for row in range(self.rows):
            line = screen.buffer[row]
            col = 0
            while col < self.cols:
                c = line[col]
                style = (c.fg, c.bg, c.bold, c.reverse)
                end = col
                while end < self.cols and (line[end].fg, line[end].bg, line[end].bold, line[end].reverse) == style:
                    end += 1
                text = "".join(line[i].data for i in range(col, end))
                fg = color(c.fg, TEXT)
                bg = color(c.bg, None)
                if c.bold and c.fg in COLORS and "bright" + c.fg in COLORS:
                    fg = COLORS["bright" + c.fg]
                if c.reverse:
                    fg, bg = bg or TERM_BG, fg
                x, y = x0 + col * self.cw, y0 + row * self.lh
                if bg:
                    d.rectangle([x, y, x + (end - col) * self.cw, y + self.lh], fill=bg)
                if text.strip():
                    d.text((x, y), text, font=self.bold if c.bold else self.mono, fill=fg)
                col = end
        cx, cy = x0 + screen.cursor.x * self.cw, y0 + screen.cursor.y * self.lh
        if not screen.cursor.hidden:
            d.rectangle([cx, cy + 2, cx + self.cw, cy + self.lh - 2], fill=DIM)

    def card(self, e):
        """The title, and under it SUB: each line of it a paragraph.  A few lines are centred;
        more are set smaller, left-aligned in a centred block."""
        im = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(im)
        title, paragraphs = e.get("title", ""), e.get("sub", "").split("\n")
        lines = [part for p in paragraphs for part in (textwrap.wrap(p, 80) or [""])]
        long = len(lines) > 4
        if long:
            lines = []
            for i, p in enumerate(paragraphs):
                lines += ([""] if i else []) + (textwrap.wrap(p, 100) or [""])
        f, lh = (self.f.card3, 40) if long else (self.f.card2, 52)
        block = max((d.textlength(line, font=f) for line in lines), default=0)
        top = max(60, (H - 140 - lh * len(lines)) / 2)
        d.text(((W - d.textlength(title, font=self.f.card)) / 2, top), title, font=self.f.card, fill=ACCENT)
        y = top + 140
        for line in lines:
            x = (W - block) / 2 if long else (W - d.textlength(line, font=f)) / 2
            d.text((x, y), line, font=f, fill=TEXT)
            y += lh if line else lh // 2
        return im


def slug(text, n=40):
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")[:n].rstrip("-") or "command"


def render(session, out=None, fps=10, max_gap=1.5, name="terminal", fonts=None, keep_frames=False):
    session = Path(session)
    events = sessions.events(session)
    start = next((e for e in events if e["type"] == "terminal" and e["name"] == name), None)
    if start is None:
        raise SystemExit(f"rushes: {session} has no terminal named {name}")
    chunks = [c for c in sessions.chunks(session, name) if c[1] == "O"]
    title = next((e["text"] for e in events if e["type"] == "title"), session.name)
    r = Renderer(fonts or Fonts(), start["cols"], start["rows"], title)
    screen = pyte.Screen(start["cols"], start["rows"])
    stream = pyte.ByteStream(screen)

    frames, stills = session / "frames", session / "stills"
    for d in (frames, stills):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir()
    state = {"caption": "", "step": "", "checks": []}
    ci = ei = n = 0
    last_key = last_path = None
    t0 = events[0]["t"]
    command, ncmd = None, 0

    for t, note, hold in plan(events, chunks, max_gap, fps):
        while ci < len(chunks) and chunks[ci][0] <= t:
            stream.feed(chunks[ci][2])
            ci += 1
        while ei < len(events) and events[ei]["t"] <= t:
            e = events[ei]
            if e["type"] == "cmd":
                state["checks"], command = [], e["text"]
            elif e["type"] == "step":
                state["step"] = e["text"]
            elif e["type"] == "caption":
                state["caption"], state["checks"] = e["text"], []
                if e.get("step") is not None:
                    state["step"] = e["step"]
            elif e["type"] == "check":
                state["checks"].append(e)
            ei += 1
        path = frames / f"{n:07d}.jpg"
        key = ("card", id(hold)) if isinstance(hold, dict) else (ci, ei, note, int(t - t0))
        if key == last_key:
            shutil.copyfile(last_path, path)
        else:
            im = r.card(hold) if isinstance(hold, dict) else r.frame(screen, state, note, t - t0)
            im.save(path, quality=90)
            if hold == "exit" and command is not None:
                ncmd += 1
                im.save(stills / f"{ncmd:02d}-{slug(command)}.png")
                command = None
        last_key, last_path = key, path
        n += 1
    if not n:
        raise SystemExit(f"rushes: {session}: nothing to render")
    out = Path(out or session / f"{session.name}.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(fps), "-i", str(frames / "%07d.jpg"),
                    "-c:v", "libx264", "-preset", "medium", "-tune", "stillimage", "-crf", "23", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", str(out)], check=True)
    if not keep_frames:
        shutil.rmtree(frames)
    print(f"{out}: {n / fps:.0f} s; stills in {stills}" + (f"; frames in {frames}" if keep_frames else ""))
    return out


def main(argv):
    ap = argparse.ArgumentParser(prog="rushes render", description=__doc__.split("\n\n")[0])
    ap.add_argument("sessions", nargs="+", metavar="SESSION")
    ap.add_argument("--out", help="the video's file (one session only; default SESSION/NAME.mp4)")
    ap.add_argument("--fps", type=int, default=10)
    ap.add_argument("--max-gap", type=float, default=1.5, help="pauses longer than this are cut short (seconds)")
    ap.add_argument("--name", default="terminal", help="the terminal to show (default: terminal)")
    ap.add_argument("--keep-frames", action="store_true", help="keep SESSION/frames, every frame as a JPEG")
    a = ap.parse_args(argv)
    if a.out and len(a.sessions) > 1:
        ap.error("--out takes one session")
    fonts, status = Fonts(), 0
    for s in a.sessions:
        try:
            render(s, a.out, a.fps, a.max_gap, a.name, fonts, a.keep_frames)
        except SystemExit as e:             # one session that can't be rendered doesn't stop the rest
            print(e.code, file=sys.stderr)
            status = 1
    return status
