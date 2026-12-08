"""Run a command in a terminal, as a person would, answering its questions; record it.

The command runs in a pseudo-terminal of a fixed size, so it behaves as it does for a person at
a terminal (programs that check isatty() ask their questions). When it stops at a PROMPT (the
line it is on holds PROMPT, or PROMPT spans lines and ends on it, and nothing more is printed for
SETTLE seconds), ANSWER and a newline are typed: only when asked, never ahead (sudo can run a
command in a terminal of its own, and text typed before the command asks doesn't reach it), and
never for PROMPT's text in lines that were printed and ended, such as a file's contents or a
changelog. Everything it prints goes to stdout as it arrives, with plain line ends (a terminal
ends lines with CR LF; stdout gets LF, so grep -x works on it). With a session, the prompt line,
the output and the answers are appended to the session's terminal recording, with a "cmd" event
before and an "exit" event after.

Only the standard library: this runs inside the machines being recorded.
"""
import fcntl
import os
import pty
import pwd
import select
import signal
import struct
import sys
import termios
import time

from . import session as sessions

SETTLE = 0.3        # seconds with nothing printed after a PROMPT: the command is waiting for its answer


def run(command, answers=(), user=None, show=None, prompt=None, session=None, name="terminal",
        cols=120, rows=34, timeout=3600, idle=None, out=None):
    """Run COMMAND (a shell command line) in a terminal; return its exit status.

    ANSWERS: [(prompt, answer)].  USER: run it as this user, through su -.  SHOW: the command
    line as recorded (default COMMAND).  TIMEOUT: kill it after this many seconds; IDLE: kill it
    after this many seconds with nothing printed (a question nobody answers).  Either kill
    returns 124.
    """
    out = out or sys.stdout.buffer
    show = command if show is None else show
    if prompt is None:
        prompt = f"{user}:~$ " if user else ("# " if os.geteuid() == 0 else "$ ")
    argv = ["su", "-", user, "-c", command] if user else ["sh", "-c", command]
    if user:
        pwd.getpwnam(user)                  # fail here, plainly, for a user that doesn't exist
    ts = sessions.Typescript(session, name, cols, rows) if session else None
    if ts:
        at = ts.write(f"{prompt}{show}\r\n".encode())    # the event and its line: one moment
        sessions.emit(session, "cmd", t=at, text=show, user=user, terminal=name)

    pid, fd = pty.fork()
    if pid == 0:
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        os.environ["TERM"] = "xterm-256color"
        try:
            os.execvp(argv[0], argv)
        finally:
            os._exit(127)

    wanted = [(p.encode(), a.encode() + b"\n") for p, a in answers]
    start = last = time.monotonic()
    recent, killed = b"", None           # recent: the output since the last answer (its end)
    plain = LineEnds(out)
    while True:
        now = time.monotonic()
        if now - start > timeout:
            killed = f"still running after {timeout:g} s"
        elif idle and now - last > idle:
            killed = f"nothing printed for {idle:g} s (a question nobody answered?)"
        if killed:
            os.killpg(pid, signal.SIGKILL)
            break
        asked = waiting_on(recent, wanted)
        ready, _, _ = select.select([fd], [], [], SETTLE if asked else 1)
        if not ready:
            if asked and time.monotonic() - last >= SETTLE:
                _, p, a = max(asked)        # the question nearest the end of the line it waits on
                os.write(fd, a)
                if ts:
                    ts.write(a, "I")
                recent = b""
            continue
        try:
            data = os.read(fd, 65536)
        except OSError:                     # EIO: the command and all it started closed the terminal
            break
        if not data:
            break
        last = time.monotonic()
        plain.write(data)
        if ts:
            ts.write(data)
        recent = (recent + data)[-4096:]

    if killed:
        message = f"\r\n[rushes: {killed}; killed]\r\n".encode()
        plain.write(message)
        if ts:
            ts.write(message)
        os.waitpid(pid, 0)
        status = 124
    else:
        _, wstatus = os.waitpid(pid, 0)
        status = os.waitstatus_to_exitcode(wstatus)
        status = status if status >= 0 else 128 - status
    plain.close()
    os.close(fd)
    if ts:
        sessions.emit(session, "exit", status=status, terminal=name, **({"killed": killed} if killed else {}))
    return status



def waiting_on(recent, wanted):
    """(end, PROMPT, ANSWER) for each wanted PROMPT whose text ends on the line the terminal is on:
    a PROMPT on that line, or one of several lines ending there (an item, then the question about
    it). A PROMPT only in lines printed and ended doesn't count."""
    on = recent.rfind(b"\n") + 1           # where the line the terminal is on begins
    found = []
    for p, a in wanted:
        at = recent.rfind(p)
        if at >= 0 and at + len(p) > on:
            found.append((at + len(p), p, a))
    return found


class LineEnds:
    """Write to OUT with CR LF as LF, also when a CR and its LF arrive in different reads."""

    def __init__(self, out):
        self.out, self.cr = out, False

    def write(self, data):
        if self.cr:
            data = b"\r" + data
        self.cr = data.endswith(b"\r")
        if self.cr:
            data = data[:-1]
        self._write(data.replace(b"\r\n", b"\n"))

    def close(self):
        if self.cr:
            self._write(b"\r")
        self.cr = False

    def _write(self, data):
        """A reader that stopped (grep -q, head) stops the copy, not the command or the recording."""
        if self.out is None:
            return
        try:
            self.out.write(data)
            self.out.flush()
        except BrokenPipeError:
            self.out = None
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())    # so Python's exit doesn't complain about it again
            os.close(devnull)
