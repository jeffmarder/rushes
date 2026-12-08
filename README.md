# rushes

Record what your tests do, then watch it: every command as a person would see it in a
terminal, with its timing, the questions it asked and the answers typed, and your test's own
checks as captions. Render a session to a video (one 1920×1080 MP4) with a still after each
command, to peek at or to watch in a player.

In film, the *rushes* are the day's raw footage, watched to see how the takes came out.

Why: I usually let a coding agent drive VMs and test software, with rushes recording, so I can
watch the video afterwards instead of reading a transcript. It shows what the agent saw, the
questions it answered and the checks it made, with the waiting cut out. The agent needs one
line in its instructions: run commands on the VM as `rushes run 'ssh -tq vm ...'`, with
`RUSHES_SESSION` set to where the recording goes. Or it writes a test script that runs inside
the VM, as in [A headless VM](#a-headless-vm).

![A rendered frame: a header with the title and step, the terminal after three commands, one of
them a question rushes answered, and the test's two checks in the bottom bar](docs/take.jpg)

That frame is the last of a ten-second video, recorded and rendered like this:

```sh
mkdir -p demo/build demo/src && cd demo
echo old >notes.txt && touch README.md src/main.c && printf '#!/bin/sh\n' >run.sh && chmod +x run.sh

export RUSHES_SESSION=~/rushes/take
rushes event title text='rushes · a short take'
rushes event caption text='Remove the old notes: rm asks first, and rushes types the answer.' step='1 · tidy up'
rushes run --size 100x22 'ls --color'
rushes run --size 100x22 'rm -i notes.txt' 'rm: remove' y    # types y when rm asks
rushes run --size 100x22 'ls --color'
rushes event check text='notes.txt is gone' ok:=true
rushes event check text='build/ and src/ are kept' ok:=true

rushes render --keep-frames ~/rushes/take    # take.mp4 in it; the frame is the last in its frames/
```

A longer take, 52 seconds: a Gentoo VM updating atomically via emerge. It was recorded inside the VM, across
three boots: each reboot is a pause the video cuts short, and the checks and captions run along the bottom.
[A headless VM](#a-headless-vm) shows how it was run.

[![A frame of the video: emerge installing a package into a staged copy of the system, and
the check that it was staged](docs/rushes-poster.jpg)](docs/rushes.mp4)

## Install

```sh
uv tool install git+https://github.com/jeffmarder/rushes
```

## Record

```sh
export RUSHES_SESSION=~/rushes/take1        # a directory; without one, nothing is recorded
rushes run 'ssh -tq vm sudo apt upgrade' 'Do you want to continue?' y
rushes event check text='the upgrade finished' ok:=true
```

It records from the host: to record a machine, wrap the ssh command, with nothing installed on
the machine. Give ssh `-t`, so the remote command has a terminal too; without it the command
sees none (no colour, and sudo can't ask for a password), as it would for a person typing the
same line. `-q` leaves out ssh's "Connection to vm closed." at the end.

`rushes run COMMAND [PROMPT ANSWER]...` runs COMMAND (a shell command line) in a
pseudo-terminal of a fixed size (`--size 120x34`), so programs behave as they do for a person:
those that check for a terminal ask their questions. When the command stops at PROMPT (the line
it is on holds PROMPT, and nothing more is printed for 0.3 s), ANSWER and a newline are typed:
only when asked, never ahead. PROMPT can be any part of that line, such as
`'Do you want to continue?'`; the same text in a line that was printed and ended (a file's
contents, a changelog) is never answered. Everything the command prints
goes to stdout as it arrives, with plain line ends, so a test can capture and grep it; the
recording keeps the bytes exactly as the terminal printed them. It exits with the command's
status, or 124 when `--timeout` or `--idle` (seconds with nothing printed: a question nobody
answered) killed it. `--as USER` runs it through `su - USER -c`; `--show` and `--prompt` set how
the command line is recorded.

`rushes event TYPE KEY=TEXT KEY:=JSON...` appends an event: `caption`, `step`, `check`
(`text`, `ok`), `card` (`title`, `sub`, `seconds`), `title`.

Recording needs only Python's standard library, so it can also run inside a container or
machine, when that's simpler than ssh: mount this repository and run
`PYTHONPATH=/rushes/src python3 -m rushes`.

## Watch

```sh
rushes render ~/rushes/take1    # ~/rushes/take1/take1.mp4 and stills/
rushes play ~/rushes/take1      # in this terminal, with scriptreplay
```

The video plays in real time, except that a pause longer than `--max-gap` (1.5 s) is cut short
and the header says how much was skipped, and a command running longer than 8 s plays its first
4 s in real time and the rest in 4. It holds on each command line, at the end of each command,
and on checks and captions, long enough to read them. Rendering needs `pyte`, `pillow`,
`ffmpeg` and the Noto fonts (found through fontconfig). The frames are deleted once the video
is encoded; `--keep-frames` keeps them in `SESSION/frames/`.

## In a test suite

One way to use it: each test scenario is a shell script that runs as root in a fresh container,
with this repository mounted read-only at `/rushes` and an empty directory at `/rec` for its
recording. The scenario sets up plainly (unrecorded), runs through rushes only what a person
would type, as that person, and states its checks. A small library, sourced first, makes that
read naturally:

```sh
# lib.sh: sourced by every scenario, as ". ./lib.sh NAME"
set -eu
rushes() { PYTHONPATH=/rushes/src python3 -m rushes "$@"; }
[ -d /rec ] && export RUSHES_SESSION=/rec
name=$1 failed=0

# as_user USER COMMAND [PROMPT ANSWER]...: what that person would type; recorded.
as_user() { u=$1 c=$2; shift 2; rushes run --as "$u" --idle 180 --timeout 1200 "$c" "$@"; }

# check DESCRIPTION COMMAND: ok or FAIL, in the log and in the video's bottom bar.
check() {
	if eval "$2"; then echo "  ok    $1"; rushes event check text="$1" ok:=true
	else echo "  FAIL  $1"; failed=1; rushes event check text="$1" ok:=false; fi
}

# The video opens on the scenario's header comment and closes on its result.
rushes event card title="$name" sub="$(sed -n '/^#/!q; s/^# \{0,1\}//p' "scenarios/$name.sh")"
trap 's=$?; r=$([ $failed = 0 ] && [ $s = 0 ] && echo ok || echo FAIL)
      rushes event card title="$name: $r" seconds:=3; exit $((failed || s))' EXIT
```

```sh
# scenarios/tidy.sh
# Tidying up: rm asks before it removes a file, and the answer decides.
useradd -m sam && echo old >/home/sam/notes.txt && chown sam /home/sam/notes.txt
as_user sam 'rm -i notes.txt' 'rm: remove' y
check "the notes are gone" '[ ! -e /home/sam/notes.txt ]'
```

The runner starts one container per scenario and gives each its own recording directory,
which must belong to the container's root (rushes won't record into someone else's directory:
with rootless podman, a directory of yours is root's inside);
a failed check fails the scenario, and its log shows the ok and FAIL lines. Afterwards one
command renders them all, a video and stills per scenario:

```sh
podman run --rm -v "$PWD:/test:ro" -v "$RUSHES:/rushes:ro" -v "$out/$name:/rec" IMAGE \
	bash -c 'cd /test && . ./lib.sh "$1" && . "scenarios/$1.sh"' scenario "$name"
rushes render "$out"/*
```

## A headless VM

The longer take above was made this way: a VM in QEMU with no display, reached over ssh with a
key, its user allowed sudo without a password. A test script runs in the VM as root, one step
per boot, and the host reboots the VM between steps. Nothing is installed in the VM: before
each step the host copies rushes' source into `/run`, and sends the test script with a few
helpers ahead of it. The recording is kept in `/var/lib`, so it lasts across the reboots and
reads as one terminal; at the end the host copies it back and renders it.

```sh
#!/bin/bash
# vm-test.sh STEP...: on the host. Boots the VM headless, runs test.sh in it as root once per
# STEP with a reboot between, copies the recording back and renders it.
set -euo pipefail
RUSHES=${RUSHES:?a rushes checkout}
port=2222 out=results/$(date +%Y%m%d-%H%M%S)
qemu-system-x86_64 -machine q35,accel=kvm -cpu host -smp 4 -m 4G \
	-drive if=virtio,format=qcow2,file=vm/disk.qcow2 \
	-nic "user,model=virtio-net-pci,hostfwd=tcp:127.0.0.1:$port-:22" \
	-display none -serial file:vm/serial.log -daemonize -pidfile vm/qemu.pid

vm() { ssh -i vm/id_ed25519 -p "$port" -o BatchMode=yes -o ConnectTimeout=5 -o LogLevel=ERROR \
	-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null user@127.0.0.1 "$@"; }
up() { for _ in {1..120}; do vm true 2>/dev/null && return; sleep 3; done; echo "no ssh" >&2; exit 1; }
boot_id() { vm cat /proc/sys/kernel/random/boot_id; }

up
status=0
for step in "$@"; do
	if [[ $step != "$1" ]]; then
		before=$(boot_id)
		vm sudo -n systemctl reboot || true
		sleep 5
		up
		[[ $(boot_id) != "$before" ]] || { echo "the VM didn't reboot" >&2; exit 1; }
	fi
	# rushes' source, into /run (gone at each boot): nothing is installed in the VM
	tar -C "$RUSHES" --exclude=__pycache__ -c src | vm 'sudo -n mkdir -p /run/rushes && sudo -n tar -x -C /run/rushes'
	cat rec.sh test.sh | vm sudo -n bash -s -- "$step" || { status=1; break; }
done
mkdir -p "$out"
vm 'sudo -n tar -C /var/lib/vm-test -c rushes' | tar -x -C "$out"
vm sudo -n systemctl poweroff || true
rushes render "$out/rushes"         # a video and stills, in results/TIME/rushes
exit $status
```

```sh
# rec.sh: sent ahead of test.sh; helpers that record with rushes (copied to /run/rushes).
rushes() { PYTHONPATH=/run/rushes/src python3 -m rushes "$@"; }
export RUSHES_SESSION=/var/lib/vm-test/rushes     # in /var: it lasts across the reboots
fail=0
step() { rushes event step text="$*"; }
caption() { echo "-- $*"; rushes event caption text="$*"; }
# rec COMMAND [PROMPT ANSWER]...: run it in a terminal, recorded; its output on stdout.
rec() { rushes run --idle 600 "$@"; }
# check WHAT TEST: ok or FAIL, in the log and the video. TEST sees $?, the command before's.
check() {
	local status=$? ok=false
	if (exit "$status"); eval "$2" >/dev/null 2>&1; then ok=true; echo "ok: $1"; else echo "FAIL: $1"; fail=1; fi
	rushes event check text="$1" ok:=$ok
}
```

```sh
# test.sh STEP: runs in the VM as root, after rec.sh, once per boot.
case $1 in
update)
	step "Boot 1: update everything"
	caption "apt asks before it upgrades, and rushes answers"
	rec 'apt-get update && apt-get upgrade' 'Do you want to continue?' y
	check "the upgrade finished" '[ $? = 0 ]'
	;;
booted)
	step "Boot 2: the updated system"
	rec 'uname -r; systemctl is-system-running'
	check "nothing failed" '[ "$(systemctl is-system-running)" = running ]'
	;;
esac
exit $fail
```

`RUSHES=~/src/rushes ./vm-test.sh update booted` runs both steps and leaves the video in
`results/TIME/rushes/`. A step whose checks fail stops the run there; the recording up to it is
still copied back and rendered.

## Screens (planned)

Only terminals for now. A layout that shows the machine's screen, to watch a VM reboot into
something new, is planned. Until then a reboot shows up as a pause, which the video cuts short.

## Careful

- A session keeps everything typed, answers included, even those the terminal didn't show,
  such as a password. Don't pass secrets as answers: they are also visible in `ps` and in shell
  history, as arguments. rushes makes the session directory 0700 and its files 0600, refuses a
  directory that belongs to someone else, and never writes through a symbolic link.
- A video shows everything printed. Look before you share one.
- `rushes play` sends the recorded bytes to your terminal, escape sequences and all, as `cat`
  would. Play only recordings you trust; `rushes render` draws them as pictures instead.

## A session, underneath

A session is a directory of plain files, rendered later; captions can be retuned without
running anything again. It can be any directory, such as a test run's results, next to its
other logs.

| File | What |
|---|---|
| `events.jsonl` | one JSON object per line: `{"t": unix time, "type": ..., ...}` |
| `terminal.log`, `terminal.timing` | the terminal, in util-linux `script`'s advanced format: `scriptreplay -B terminal.log -T terminal.timing` plays it, with nothing of rushes installed |

Each `rushes run` appends to the same terminal recording, so a session reads as one terminal
where the commands were typed one after another.

## About

This is a tool I wrote for myself, shared as it is. I'm open to pull requests, but please open an
issue to talk it over before starting one. It's MIT licensed so that it's easy to fork and make your own.

It was developed with substantial use of AI, and contributions that use AI are fine. Whoever
commits a change is responsible for it, though, and must be able to explain and defend its
design and its code.

## Develop

```sh
uv run pytest
uv run ruff check
```
