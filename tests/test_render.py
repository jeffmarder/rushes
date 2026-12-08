import shutil

import pytest

from rushes import session as sessions
from rushes.render import CUT, HOLD, plan


def ev(t, type_, **kw):
    return {"t": t, "type": type_, **kw}


def test_plan_cuts_a_long_pause_and_says_so():
    chunks = [(0.0, "O", b"a"), (100.0, "O", b"b")]
    frames = list(plan([], chunks, max_gap=1.5, fps=10))
    assert len(frames) == int(CUT * 10)
    assert frames[0][1] == "skipped 1m 40s"


def test_plan_plays_short_pauses_in_real_time():
    chunks = [(0.0, "O", b"a"), (1.0, "O", b"b")]
    frames = list(plan([], chunks, max_gap=1.5, fps=10))
    assert len(frames) == 10 and all(note == "" for _, note, _ in frames)


def test_plan_fast_forwards_the_rest_of_a_long_command():
    events = [ev(0.0, "cmd", text="x"), ev(24.0, "exit", status=0)]
    chunks = [(float(t), "O", b".") for t in range(25)]
    frames = [f for f in plan(events, chunks, max_gap=1.5, fps=10) if f[2] is None]
    assert len(frames) == pytest.approx(80, abs=2)          # 4 s real time, then 20 s in 4 s
    assert frames[-1][1] == "fast-forward 5×"


def test_plan_holds_commands_checks_and_cards():
    events = [ev(0.0, "card", title="T", seconds=2), ev(1.0, "cmd", text="x"), ev(1.0, "check", text="c", ok=True)]
    holds = [h for _, _, h in plan(events, [(1.0, "O", b"$ x\r\n")], max_gap=1.5, fps=10) if h]
    assert sum(isinstance(h, dict) for h in holds) == 20
    assert holds.count("cmd") == int(HOLD["cmd"] * 10) and holds.count("check") == int(HOLD["check"] * 10)


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("fc-match")), reason="needs ffmpeg and fontconfig")
def test_render_makes_a_video_and_a_still_per_command(tmp_path):
    from rushes.record import run
    sessions.emit(tmp_path, "card", title="A test", sub="one\ntwo", seconds=1)
    with open("/dev/null", "wb") as devnull:
        run("printf '\\033[1;32mgreen\\033[0m\\n'", session=tmp_path, out=devnull)
    sessions.emit(tmp_path, "check", text="it was green", ok=True)
    from rushes.render import render
    out = render(tmp_path)
    assert out.exists() and out.stat().st_size > 0
    assert [p.name for p in (tmp_path / "stills").iterdir()] == ["01-printf-033-1-32mgreen-033-0m-n.png"]
    assert not (tmp_path / "frames").exists()
    render(tmp_path, keep_frames=True)
    assert len(list((tmp_path / "frames").iterdir())) > 10
