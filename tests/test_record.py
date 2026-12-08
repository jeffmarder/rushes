import io
import json
import shutil
import subprocess
import sys
import time

import pytest

from rushes import session as sessions
from rushes.cli import main
from rushes.record import LineEnds, run


def test_typescript_appends_across_writers_and_keeps_times(tmp_path):
    a = sessions.Typescript(tmp_path)
    t = time.time()
    a.write(b"one\r\n", t=t)
    a.write(b"y\n", "I", t=t + 0.5)
    b = sessions.Typescript(tmp_path)              # a second command, a new process
    b.write(b"two\r\n", t=t + 2)
    got = sessions.chunks(tmp_path)
    assert [(s, d) for _, s, d in got] == [("O", b"one\r\n"), ("I", b"y\n"), ("O", b"two\r\n")]
    assert got[2][0] - got[0][0] == pytest.approx(2, abs=0.01)
    assert [e["type"] for e in sessions.events(tmp_path)] == ["terminal"]


@pytest.mark.skipif(not shutil.which("scriptreplay"), reason="needs util-linux scriptreplay")
def test_scriptreplay_plays_the_output(tmp_path):
    ts = sessions.Typescript(tmp_path)
    ts.write(b"$ echo hi\r\n")
    ts.write(b"y\n", "I")
    ts.write(b"hi\r\n")
    out = subprocess.run(["scriptreplay", "-B", tmp_path / "terminal.log", "-T", tmp_path / "terminal.timing",
                          "-d", "100"], capture_output=True, check=True).stdout
    assert out == b"$ echo hi\r\nhi\r\n" + b"\n"      # scriptreplay ends with a newline of its own


def test_run_is_a_terminal_of_the_size_asked(tmp_path):
    out = io.BytesIO()
    status = run('[ -t 0 ] && [ -t 1 ] && stty size', cols=90, rows=20, out=out)
    assert status == 0
    assert out.getvalue() == b"20 90\n"


def test_run_answers_only_when_asked_and_exits_with_the_status(tmp_path):
    out = io.BytesIO()
    status = run('printf "go? [y/N]: "; read a; printf "again? "; read b; echo "$a$b"; exit 3',
                 [("go? [y/N]: ", "y"), ("again? ", "n")], out=out)
    assert status == 3
    assert out.getvalue().splitlines()[-1] == b"yn"


def test_run_kills_a_question_nobody_answers():
    out = io.BytesIO()
    start = time.monotonic()
    assert run('printf "name? "; read n', idle=1, out=out) == 124
    assert time.monotonic() - start < 5
    assert b"nothing printed for 1 s" in out.getvalue()


def test_line_ends_are_plain_even_split_across_reads():
    out = io.BytesIO()
    plain = LineEnds(out)
    for piece in (b"a\r", b"\nb\r\n", b"c\r"):
        plain.write(piece)
    plain.close()
    assert out.getvalue() == b"a\nb\nc\r"


def test_a_reader_that_stops_stops_only_the_copy(tmp_path):
    code = (f"import sys; sys.path.insert(0, {sys.path[0]!r}); from rushes.cli import main; "
            f"sys.exit(main(['run', '--session', {str(tmp_path)!r}, 'seq 1 50000; exit 4']))")
    r = subprocess.run(f"{sys.executable} -c \"{code}\" | head -1; echo ${{PIPESTATUS[0]}}", shell=True,
                       executable="/bin/bash", capture_output=True, text=True)
    assert r.stdout.split() == ["1", "4"]
    assert r.stderr == ""
    assert b"50000\r\n" in (tmp_path / "terminal.log").read_bytes()


def test_a_session_records_the_command_line_output_answers_and_status(tmp_path):
    out = io.BytesIO()
    run('printf "ok? "; read a; echo done', [("ok? ", "y")], show="the command", prompt="me$ ",
        session=tmp_path, out=out)
    ev = sessions.events(tmp_path)
    assert [e["type"] for e in ev] == ["terminal", "cmd", "exit"]
    assert ev[1]["text"] == "the command" and ev[2]["status"] == 0
    got = sessions.chunks(tmp_path)
    assert got[0][1:] == ("O", b"me$ the command\r\n")
    assert got[0][0] == ev[1]["t"]                    # the cmd event and its line: one moment
    assert ("I", b"y\n") in [c[1:] for c in got]
    assert b"done\r\n" in b"".join(d for _, s, d in got if s == "O")


def test_without_a_session_nothing_is_recorded(tmp_path, monkeypatch):
    monkeypatch.delenv("RUSHES_SESSION", raising=False)
    monkeypatch.chdir(tmp_path)
    assert main(["event", "caption", "text=hi"]) == 0
    assert list(tmp_path.iterdir()) == []


def test_event_text_and_json_values(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_SESSION", str(tmp_path))
    main(["event", "check", "text=a=b", "ok:=true", "n:=3", "sub=line one\nline two"])
    (e,) = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert e["type"] == "check" and e["text"] == "a=b" and e["ok"] is True and e["n"] == 3
    assert e["sub"] == "line one\nline two"


def test_run_answers_only_the_line_it_waits_on(tmp_path):
    (tmp_path / "changelog").write_text("Do you want to continue? (quoted in a changelog)\n")
    out = io.BytesIO()
    status = run(f'cat {tmp_path}/changelog; printf "Upgrade? Do you want to continue? [Y/n] "; read a; echo "got:$a"',
                 [("Do you want to continue?", "y")], out=out)
    assert status == 0
    assert out.getvalue().splitlines()[-1] == b"got:y"
    assert b"[Y/n] y\n" in out.getvalue() and b"changelog)\ny" not in out.getvalue()


def test_text_like_a_prompt_in_printed_lines_is_not_answered():
    out = io.BytesIO()
    run('printf "Continue? (only quoted)\\n"; printf "real? "; read a; echo "got:$a"',
        [("Continue?", "y"), ("real? ", "n")], out=out)
    assert out.getvalue().splitlines()[-1] == b"got:n"


def test_a_prompt_of_several_lines_ends_on_the_line_it_waits_on():
    """The same question about two items: each prompt names its item on the line above."""
    out = io.BytesIO()
    run('printf "figlet  keep? (quoted)\\n"; for i in figlet jq; do printf "%s\\n  keep? " $i; read a; echo "$i:$a"; done',
        [("figlet\r\n  keep? ", "s"), ("jq\r\n  keep? ", "u")], out=out, idle=5)
    lines = out.getvalue().splitlines()
    assert b"figlet:s" in lines and b"jq:u" in lines


def test_a_session_is_private(tmp_path):
    session = tmp_path / "take"
    run("echo hi", session=session, out=io.BytesIO())
    assert session.stat().st_mode & 0o777 == 0o700
    for f in ("events.jsonl", "terminal.log", "terminal.timing"):
        assert (session / f).stat().st_mode & 0o777 == 0o600


def test_a_session_is_never_written_through_a_link(tmp_path):
    session = tmp_path / "take"
    session.mkdir(mode=0o700)
    victim = tmp_path / "victim"
    victim.write_text("precious\n")
    (session / "terminal.log").symlink_to(victim)
    with pytest.raises(SystemExit, match="symbolic link"):
        run("echo hi", session=session, out=io.BytesIO())
    assert victim.read_text() == "precious\n"


def test_a_session_of_someone_elses_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions.os, "geteuid", lambda: 4242)
    with pytest.raises(SystemExit, match="not to you"):
        sessions.emit(tmp_path, "caption", text="hi")
    assert not (tmp_path / "events.jsonl").exists()
