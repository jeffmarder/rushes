"""A recording session: a directory of raw recordings, rendered later.

    SESSION/events.jsonl              one JSON object per line: {"t": unix time, "type": ..., ...}
    SESSION/NAME.log, NAME.timing     a terminal, in util-linux script's advanced format
                                      (scriptreplay -B NAME.log -T NAME.timing plays it)
    SESSION/NAME/screens/<ms>.jpg     a machine's screen, whenever it changed (capture)

A session holds what was typed, answers included, so only its owner can read it: the directory
is made 0700 and the files 0600, an existing directory must be the recorder's own, and nothing
is written through a symbolic link (a session in a shared place such as /tmp can't be steered).

Only the standard library: this module runs inside the machines being recorded.
"""
import json
import os
import time
from pathlib import Path


def from_env(session=None):
    """The session to record into: SESSION, else $RUSHES_SESSION, else None (record nothing)."""
    session = session or os.environ.get("RUSHES_SESSION")
    return Path(session) if session else None


def prepare(session):
    """Make SESSION (0700) if it's missing; refuse one that belongs to someone else."""
    session = Path(session)
    session.mkdir(mode=0o700, parents=True, exist_ok=True)
    owner = session.stat().st_uid
    if owner != os.geteuid():
        raise SystemExit(f"rushes: {session} belongs to uid {owner}, not to you (uid {os.geteuid()}); "
                         "record into a directory of your own")
    return session


def write(path, mode="a"):
    """Open PATH to append to (a, ab) or to start (w): 0600 when made, never through a symbolic link."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | (os.O_TRUNC if "w" in mode else os.O_APPEND)
    try:
        return open(os.open(path, flags, 0o600), mode)
    except OSError as e:
        if os.path.islink(path):
            raise SystemExit(f"rushes: {path} is a symbolic link; not writing through it") from e
        raise


def emit(session, type_, t=None, **fields):
    """Append one event.  Does nothing without a session."""
    if session is None:
        return
    session = prepare(session)
    line = json.dumps({"t": time.time() if t is None else t, "type": type_, **fields})
    with write(session / "events.jsonl") as f:
        f.write(line + "\n")


def events(session):
    path = Path(session) / "events.jsonl"
    if not path.exists():
        return []
    with open(path) as f:
        return sorted((json.loads(line) for line in f if line.strip()), key=lambda e: e["t"])


class Typescript:
    """A terminal recording that several commands, one after another, append to.

    The timing file holds the time since the previous entry, so the time of the last entry is
    the start (from the "terminal" event that created it) plus every delay so far.  Delays are
    rounded to the microseconds the file keeps, and added up in order, here and in chunks(), so
    both arrive at the same times exactly.
    """

    def __init__(self, session, name="terminal", cols=120, rows=34, term="xterm-256color"):
        self.session, self.name = prepare(session), name
        self.log = self.session / f"{name}.log"
        self.timing = self.session / f"{name}.timing"
        self.cols, self.rows = cols, rows
        if self.timing.exists():
            start = next((e["t"] for e in events(session) if e["type"] == "terminal" and e["name"] == name), None)
            if start is None:
                raise SystemExit(f"rushes: {self.timing} has no terminal event in events.jsonl")
            self.last = start
            for _, delay, _ in read_timing(self.timing):
                self.last += delay
            return
        now = time.time()
        stamp = time.strftime("%Y-%m-%d %H:%M:%S%z", time.localtime(now))
        stamp = stamp[:-2] + ":" + stamp[-2:]
        with write(self.log, "w") as f:
            f.write(f"Script started on {stamp} [TERM=\"{term}\" COLUMNS=\"{cols}\" LINES=\"{rows}\"]\n")
        with write(self.timing, "w") as f:
            for key, value in (("START_TIME", stamp), ("TERM", term), ("COLUMNS", cols), ("LINES", rows)):
                f.write(f"H 0.000000 {key} {value}\n")
        emit(self.session, "terminal", t=now, name=name, cols=cols, rows=rows)
        self.last = now

    def write(self, data, stream="O", t=None):
        """Bytes the terminal printed (O) or that were typed into it (I), at time T (default
        now).  Returns the time recorded for them."""
        if not data:
            return self.last
        t = time.time() if t is None else t
        delay = round(max(0.0, t - self.last), 6)
        self.last += delay
        with write(self.log, "ab") as f:
            f.write(data)
        with write(self.timing) as f:
            f.write(f"{stream} {delay:.6f} {len(data)}\n")
        return self.last


def read_timing(path):
    """[(stream, delay, bytes)] for the O and I entries of a timing file."""
    out = []
    with open(path) as f:
        for line in f:
            parts = line.split()
            if len(parts) == 3 and parts[0] in ("O", "I"):
                out.append((parts[0], float(parts[1]), int(parts[2])))
    return out


def chunks(session, name="terminal"):
    """[(unix time, stream, bytes)]: a terminal recording with each piece's time."""
    session = Path(session)
    start = next(e["t"] for e in events(session) if e["type"] == "terminal" and e["name"] == name)
    data = (session / f"{name}.log").read_bytes()
    pos = data.index(b"\n") + 1                 # the "Script started" line
    t, out = start, []
    for stream, delay, size in read_timing(session / f"{name}.timing"):
        t += delay
        out.append((t, stream, data[pos:pos + size]))
        pos += size
    return out
