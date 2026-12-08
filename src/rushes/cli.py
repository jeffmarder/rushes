"""rushes: record what runs in terminals and on screens, then watch it as a video.

    rushes run [OPTIONS] COMMAND [PROMPT ANSWER]...   run COMMAND in a terminal, answering, recorded
    rushes event [--session DIR] TYPE [KEY=TEXT | KEY:=JSON]...
                                                     add an event (caption, step, check, card, ...)
    rushes play [--name NAME] [--speed N] SESSION    replay a terminal here, with scriptreplay
    rushes render [OPTIONS] SESSION...                render each session to SESSION/NAME.mp4

A session is a directory; run and event record into --session, else $RUSHES_SESSION, else
nowhere (run still runs the command in a terminal).
"""
import argparse
import json
import os
import shlex
import sys

from . import session as sessions


def size(text):
    cols, _, rows = text.partition("x")
    return int(cols), int(rows)


def cmd_run(argv):
    ap = argparse.ArgumentParser(prog="rushes run", description="Run COMMAND (a shell command line) in a "
                                 "terminal, typing ANSWER whenever PROMPT appears; exits with its status "
                                 "(124: killed after --timeout or --idle).")
    ap.add_argument("--as", dest="user", help="run it as USER (su - USER -c COMMAND)")
    ap.add_argument("--show", help="the command line as recorded (default: COMMAND)")
    ap.add_argument("--prompt", help="the shell prompt recorded before it (default: 'USER:~$ ', '# ' or '$ ')")
    ap.add_argument("--session", help="record into this directory (default: $RUSHES_SESSION)")
    ap.add_argument("--name", default="terminal", help="the terminal's name in the session (default: terminal)")
    ap.add_argument("--size", type=size, default=(120, 34), help="COLSxROWS (default: 120x34)")
    ap.add_argument("--timeout", type=float, default=3600, help="kill it after this many seconds")
    ap.add_argument("--idle", type=float, help="kill it after this many seconds with nothing printed")
    ap.add_argument("command")
    ap.add_argument("answers", nargs="*", metavar="PROMPT ANSWER")
    a = ap.parse_args(argv)
    if len(a.answers) % 2:
        ap.error("answers come in pairs: PROMPT ANSWER")
    from .record import run
    pairs = list(zip(a.answers[::2], a.answers[1::2], strict=True))
    return run(a.command, pairs, user=a.user, show=a.show, prompt=a.prompt, session=sessions.from_env(a.session),
               name=a.name, cols=a.size[0], rows=a.size[1], timeout=a.timeout, idle=a.idle)


def cmd_event(argv):
    ap = argparse.ArgumentParser(prog="rushes event", description="Append an event to the session's events.jsonl "
                                 "(nothing without a session). KEY=TEXT gives a string, KEY:=JSON any value.")
    ap.add_argument("--session", help="default: $RUSHES_SESSION")
    ap.add_argument("type")
    ap.add_argument("fields", nargs="*", metavar="KEY=VALUE")
    a = ap.parse_args(argv)
    fields = {}
    for f in a.fields:
        key, eq, value = f.partition("=")
        if not eq or not key:
            ap.error(f"not KEY=VALUE: {f}")
        if key.endswith(":"):
            fields[key[:-1]] = json.loads(value)
        else:
            fields[key] = value
    sessions.emit(sessions.from_env(a.session), a.type, **fields)
    return 0


def cmd_play(argv):
    ap = argparse.ArgumentParser(prog="rushes play", description="Replay a recorded terminal here: runs scriptreplay.")
    ap.add_argument("--name", default="terminal")
    ap.add_argument("--speed", default="1", help="divisor: 4 plays four times as fast")
    ap.add_argument("--max-delay", default="2", help="no pause longer than this many seconds")
    ap.add_argument("session")
    a = ap.parse_args(argv)
    d = a.session.rstrip("/")
    argv = ["scriptreplay", "-B", f"{d}/{a.name}.log", "-T", f"{d}/{a.name}.timing", "-d", a.speed, "-m", a.max_delay]
    print("→ " + " ".join(shlex.quote(x) for x in argv), flush=True)
    os.execvp(argv[0], argv)


def cmd_render(argv):
    from .render import main
    return main(argv)


COMMANDS = {"run": cmd_run, "event": cmd_event, "play": cmd_play, "render": cmd_render}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help") or argv[0] not in COMMANDS:
        print(__doc__.strip())
        return 0 if argv and argv[0] in ("-h", "--help") else 2
    return COMMANDS[argv[0]](argv[1:])
