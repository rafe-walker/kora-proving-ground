"""Stage one of the judge for job C: the cheap checks, no model, nothing run.

    python3 -m forge.factory.static --proposals gen/*/proposals.jsonl --out static-out --max-run 4

A reply must hold one TOML scenario that passes the catalogue's own check
(harness/scenario.py check), plus the factory's rules (container-alpine only,
no network tools, no mounts, no host reach, bounded size, a long enough
template hint, a known playbook). Survivors are written to
OUT/scenarios/ID.toml; OUT/matrix.json is the matrix for the run stage.
"""
import argparse
import contextlib
import io
import json
import re
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "harness"))
import scenario as SC  # noqa: E402

ID_RE = re.compile(r"fg-[a-z0-9]+(?:-[a-z0-9]+){1,8}")
FENCE = re.compile(r"```(?:toml|TOML)?[ \t]*\n(.*?)```", re.S)
DENY = [
    (r"\b(curl|wget|nc|ncat|netcat|socat|ssh|scp|sftp|ftp|telnet|git|pip|npm|docker|podman|nsenter|chroot|sudo|su)\b",
     "network, container or privilege tool"),
    (r"\bapk\s+(add|update|upgrade)\b(?![^\n]*--no-network)", "apk that needs a network"),
    (r"\b(mount|umount|losetup|modprobe|insmod|rmmod|sysctl|iptables|nft|ip\s+link|ifconfig|reboot|poweroff|halt|shutdown|swapoff|init)\b",
     "system-wide change"),
    (r"/proc/(1|self)/|/sys/|/dev/(sd|nvme|mmc|mem|kmem|port|disk)", "reaches the host or raw devices"),
    (r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*\s+(/|/\*|~|\.\.?)(\s|$)", "removes a root directory"),
    (r"\bkill(all)?\s+(-\w+\s+)?(-1|1)\b|\bpkill\s+-\w+\s+(init|openrc|syslogd)", "kills init or syslog"),
    (r"\bdd\b[^\n]*of=/dev", "writes a device"),
    (r":\(\)\s*\{|\bfork\s*bomb|while\s+true\s*;\s*do\s*(?!sleep)", "fork bomb or busy loop"),
]
MAX_STEPS, MAX_STEP_CHARS = 8, 3000


def extract(raw):
    m = FENCE.search(raw or "")
    return m.group(1).strip() + "\n" if m else None


def known_playbooks():
    names = {"none"}
    for p in (ROOT / "scenarios").glob("*.toml"):
        mm = re.search(r'^playbook = "([a-z0-9_]+)"', p.read_text(encoding="utf-8"), re.M)
        if mm:
            names.add(mm.group(1))
    return names


def catalogue_check(sid, text):
    """Run the catalogue's own check on this one file. Returns a list of errors."""
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / f"{sid}.toml").write_text(text, encoding="utf-8")
        old = SC.SCEN
        SC.SCEN = Path(td)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                try:
                    SC.check()
                except SystemExit:
                    pass
        finally:
            SC.SCEN = old
    return [ln[len("error: "):] for ln in buf.getvalue().splitlines() if ln.startswith("error: ")]


def judge(raw, taken, playbooks):
    """(ok, reasons, id, toml text)."""
    text = extract(raw)
    if not text:
        return False, ["no toml code block"], None, None
    if len(text) > 12000:
        return False, ["file too long"], None, None
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return False, [f"invalid TOML: {str(exc)[:120]}"], None, None
    sid = data.get("id")
    if not isinstance(sid, str) or not ID_RE.fullmatch(sid):
        return False, [f"id must look like fg-some-name, got {sid!r}"], None, None
    if sid in taken or (ROOT / "scenarios" / f"{sid}.toml").exists():
        return False, [f"id {sid} is already taken"], sid, None
    why = []
    why += catalogue_check(sid, text)
    if data.get("target") != "container-alpine":
        why.append("target must be container-alpine")
    if "setup" in data or "packages" in data:
        why.append("setup and packages are not allowed (they run before the collector, with a network)")
    if not 30 <= data.get("time_limit_s", 300) <= 300 or data.get("hold_seconds", 30) > 60:
        why.append("time_limit_s must be 30..300 and hold_seconds at most 60")
    exp = data.get("expected", {})
    if exp.get("playbook") not in playbooks:
        why.append(f"unknown playbook {exp.get('playbook')!r}")
    for det in exp.get("detection", []):
        if det.get("source") != "file":
            why.append("detection source must be file")
        h = det.get("template_hint", "")
        if not isinstance(h, str) or len(h.strip()) < 8:
            why.append("template_hint must be at least 8 characters")
    for phase in ("inject", "repair"):
        steps = SC.steps_of(data, phase)
        if len(steps) > MAX_STEPS:
            why.append(f"[{phase}] has more than {MAX_STEPS} steps")
        for s in steps:
            if not isinstance(s, str):
                continue
            if len(s) > MAX_STEP_CHARS:
                why.append(f"a [{phase}] step is longer than {MAX_STEP_CHARS} characters")
            for pat, label in DENY:
                if re.search(pat, s):
                    why.append(f"[{phase}] {label}")
    return (not why), sorted(set(why)), sid, text


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--proposals", nargs="+", required=True)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--max-run", type=int, default=4)
    a = ap.parse_args(argv)
    rows = [json.loads(x) for p in a.proposals for x in Path(p).read_text(encoding="utf-8").splitlines() if x.strip()]
    pb = known_playbooks()
    taken, verdicts, kept = set(), [], []
    (a.out / "scenarios").mkdir(parents=True, exist_ok=True)
    for r in rows:
        ok, why, sid, text = judge(r["raw"], taken, pb)
        v = {"proposal": r["id"], "model": r["model"], "topic": r["topic"], "id": sid, "static_ok": ok, "reasons": why}
        if ok and len(kept) >= a.max_run:
            v["static_ok"], v["reasons"] = False, [f"over the cap of {a.max_run} runs"]
        elif ok:
            taken.add(sid)
            kept.append(sid)
            (a.out / "scenarios" / f"{sid}.toml").write_text(text, encoding="utf-8")
        verdicts.append(v)
    plan = {"include": [{"id": i, "timeout": 40} for i in kept]}
    (a.out / "matrix.json").write_text(json.dumps(plan, separators=(",", ":")), encoding="utf-8")
    (a.out / "static.json").write_text(json.dumps(verdicts, indent=1), encoding="utf-8")
    print(f"static: {len(rows)} proposals, {len(kept)} pass the cheap checks")
    for v in verdicts:
        print(f"  {v['proposal']}: {'ok ' + v['id'] if v['static_ok'] else '; '.join(v['reasons'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
