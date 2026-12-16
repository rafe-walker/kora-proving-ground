#!/usr/bin/env python3
"""Replay a Raspberry Pi log timeline into a target, with real timing.

  replay.py FILE [FILE...] [--speed N] [--bg PIDFILE]

A timeline file has one event per line:

  <offset seconds> <channel> <message>

  channels:
    k<0-7>                kernel message, written to /dev/kmsg at that level
                          (so dmesg and the journal show it as the kernel's own)
    u<0-7>:<ident>[:pid]  a user-space line, sent to the syslog socket as
                          ident[pid]: message at that priority
    v                     set what the vcgencmd stand-in answers: name=value
                          (throttled, temp, arm_clock, volt); a line is also logged

Lines starting with # are comments. Several files are merged by offset.
--speed N plays N times faster than the offsets say (hours into minutes).
--bg PIDFILE detaches, writes the process id there and returns at once.
"""

import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

STATE = Path("/var/tmp/pg-vcgencmd")
FACILITY = {"cron": 9, "CRON": 9, "sshd": 10, "sudo": 10, "login": 10, "systemd-logind": 10}
CHAN = re.compile(r"^(k[0-7]|u[0-7]:[^:\s]+(?::\d+)?|v)$")


def parse(paths):
    events = []
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            for n, raw in enumerate(fh, 1):
                line = raw.rstrip("\n")
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                parts = line.split(" ", 2)
                if len(parts) < 3 or not CHAN.match(parts[1]):
                    sys.exit(f"{path}:{n}: bad timeline line: {line[:80]}")
                events.append((float(parts[0]), parts[1], parts[2]))
    events.sort(key=lambda e: e[0])
    return events


class Sink:
    def __init__(self):
        self.kmsg = os.open("/dev/kmsg", os.O_WRONLY)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.sock.connect("/dev/log")
        STATE.mkdir(parents=True, exist_ok=True)

    def kernel(self, level, text):
        os.write(self.kmsg, f"<{level}>{text}\n".encode())

    def user(self, level, ident, pid, text):
        pri = FACILITY.get(ident, 3) * 8 + level
        tag = f"{ident}[{pid}]" if pid else ident
        self.sock.send(f"<{pri}>{tag}: {text}".encode()[:7000])

    def vcgencmd(self, text):
        name, _, value = text.partition("=")
        (STATE / name).write_text(value + "\n")
        shown = {
            "throttled": f"throttled={value}",
            "temp": f"temp={value}'C",
            "arm_clock": f"frequency(48)={value}",
            "volt": f"volt={value}V",
        }.get(name, text)
        self.user(6, "vcgencmd", 0, shown)


def kmsg_unlimited():
    """The kernel rate-limits what user space writes to /dev/kmsg. Real hardware
    faults arrive in bursts (a register dump is 17 lines at once), so lift the
    limit while replaying. Returns what to put back."""
    path = "/proc/sys/kernel/printk_devkmsg"
    saved = STATE / "printk_devkmsg.orig"
    try:
        # Overlapping runs: only the first one records the original value, and
        # the last one out puts it back.
        STATE.mkdir(parents=True, exist_ok=True)
        users = STATE / "devkmsg.users"
        n = int(users.read_text()) if users.exists() else 0
        if n == 0 or not saved.exists():
            saved.write_text(Path(path).read_text().strip())
        users.write_text(str(n + 1))
        old = saved.read_text().strip()
        Path(path).write_text("on\n")
        return path, old
    except OSError:
        return None


def play(events, speed):
    sink = Sink()
    restore = kmsg_unlimited()
    try:
        _play(sink, events, speed)
    finally:
        if restore:
            try:
                users = STATE / "devkmsg.users"
                n = max(0, int(users.read_text()) - 1)
                users.write_text(str(n))
                if n == 0:
                    Path(restore[0]).write_text(restore[1] + "\n")
                    (STATE / "printk_devkmsg.orig").unlink(missing_ok=True)
            except (OSError, ValueError):
                pass


def _play(sink, events, speed):
    start = time.monotonic()
    first = events[0][0] if events else 0.0
    for offset, chan, text in events:
        due = start + (offset - first) / speed
        wait = due - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        if chan[0] == "k":
            sink.kernel(int(chan[1]), text)
        elif chan[0] == "v":
            sink.vcgencmd(text)
        else:
            parts = chan.split(":")
            sink.user(int(parts[0][1]), parts[1], int(parts[2]) if len(parts) > 2 else 0, text)
    span = (events[-1][0] - first) / speed if events else 0
    print(f"replayed {len(events)} lines over {span:.0f}s", file=sys.stderr)


def main(argv):
    args = argv[1:]
    speed = 1.0
    bg = None
    files = []
    while args:
        a = args.pop(0)
        if a == "--speed":
            speed = float(args.pop(0))
        elif a == "--bg":
            bg = args.pop(0)
        else:
            files.append(a)
    if not files:
        sys.exit(__doc__)
    events = parse(files)
    if bg:
        proc = subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), "--speed", str(speed), *files],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=open(bg + ".log", "ab"),
            start_new_session=True,
        )
        Path(bg).write_text(f"{proc.pid}\n")
        print(f"replay running in the background as {proc.pid} ({len(events)} lines)", file=sys.stderr)
        return 0
    play(events, speed)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
