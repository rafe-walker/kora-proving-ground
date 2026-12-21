#!/usr/bin/env python3
"""Catalogue tooling for the Proving Ground (needs Python 3.11+ for tomllib).

Commands:
  check                      validate every scenarios/*.toml (used by lint.yml)
  get ID FIELD               print one scalar field (defaults applied)
  steps ID PHASE             print the steps of setup|inject|repair, NUL separated
  plan [--filter LIST] [--random N] [--seed S]
                             print the GitHub Actions matrix as JSON
  builds MATRIX_JSON         print the matrix of Tentacle builds (one per architecture) a plan needs
  bundle ID DIR              write truth.json and meta.json into DIR
                             (timestamps and status come from PG_* env vars)
  scrub DIR                  remove runner-environment details from the fetched
                             logs in DIR (see docs/bundle-format.md, "Scrubbing")
"""

import fnmatch
import json
import math
import os
import random
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCEN = ROOT / "scenarios"

BUNDLE_SCHEMA = 1
TARGETS = {
    "runner": {"runs_on": "ubuntu-24.04", "overhead_min": 8},
    "runner-arm": {"runs_on": "ubuntu-24.04-arm", "overhead_min": 8},
    "vm": {"runs_on": "ubuntu-24.04", "overhead_min": 15},
    "ha": {"runs_on": "ubuntu-24.04", "overhead_min": 20},
    "haos": {"runs_on": "ubuntu-24.04", "overhead_min": 50},
    # Other distros' cloud images under KVM (harness/target-vm-distro.sh).
    "vm-debian": {"runs_on": "ubuntu-24.04", "overhead_min": 18},
    "vm-fedora": {"runs_on": "ubuntu-24.04", "overhead_min": 20},
    "vm-arch": {"runs_on": "ubuntu-24.04", "overhead_min": 18},
    # A system container with its own init (harness/target-container.sh).
    "container-alpine": {"runs_on": "ubuntu-24.04", "overhead_min": 8},
    # The media stack (harness/target-media.sh): pulling and configuring ten containers.
    "media": {"runs_on": "ubuntu-24.04", "overhead_min": 20},
}
CATEGORIES = {"disk", "memory", "service", "network", "security", "hardware", "hostile"}
SOURCES = {"journal", "kernel", "docker", "file", "metrics"}
# An expected playbook is a real name from kora-core, "none" (no action may follow) or "gap".
# `python3 -m forge.lab_score names` checks the names against the flynnos commit under test.
PLAYBOOK_NAME = re.compile(r"[a-z][a-z0-9_]{1,63}")
# A plan step as kora-core prints it: verb, then :arg for each argument (* matches any one argument).
PLAN_STEP = re.compile(r"[a-z][a-z_]*(:[^\s:]+)*")
DEFAULTS = {"hold_seconds": 30, "baseline_seconds": 10, "time_limit_s": 300}

# Only documentation ranges and loopback may appear in the catalogue.
IPV4 = re.compile(r"\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b")
OK_V4 = ("127.", "0.0.0.0", "192.0.2.", "198.51.100.", "203.0.113.")


def load(path):
    with open(path, "rb") as fh:
        return tomllib.load(fh)


def tentacle_roles(sid, data):
    """The device roles the Tentacle is told it has (its `roles` setting), for playbooks that match on
    device_role: `tentacle_roles = [...]` in the scenario wins; else a PiKVM scenario is a pikvm and a
    media scenario is a media server with a media drive."""
    given = data.get("tentacle_roles")
    if isinstance(given, list):
        return [str(r) for r in given]
    if sid.startswith("pikvm-"):
        return ["pikvm"]
    if data.get("target") == "media":
        return ["media_server", "media_drive"]
    return []


def all_scenarios():
    return {p.stem: load(p) for p in sorted(SCEN.glob("*.toml"))}


def get_scenario(sid):
    path = SCEN / f"{sid}.toml"
    if not path.is_file():
        sys.exit(f"no such scenario: {sid}")
    data = load(path)
    for key, value in DEFAULTS.items():
        data.setdefault(key, value)
    return data


def steps_of(data, phase):
    return [x.strip() if isinstance(x, str) else x for x in data.get(phase, {}).get("steps", [])]


def check():
    errors = []
    seen = set()
    for path in sorted(SCEN.glob("*.toml")):
        where = path.name
        try:
            data = load(path)
        except tomllib.TOMLDecodeError as exc:
            errors.append(f"{where}: invalid TOML: {exc}")
            continue
        sid = data.get("id")
        if sid != path.stem:
            errors.append(f"{where}: id {sid!r} must equal the file name")
        if sid in seen:
            errors.append(f"{where}: duplicate id {sid!r}")
        seen.add(sid)
        for key in ("title", "target", "category"):
            if not isinstance(data.get(key), str) or not data[key]:
                errors.append(f"{where}: missing {key}")
        if data.get("target") not in TARGETS:
            errors.append(f"{where}: target must be one of {sorted(TARGETS)}")
        if data.get("category") not in CATEGORIES:
            errors.append(f"{where}: category must be one of {sorted(CATEGORIES)}")
        tl = data.get("time_limit_s", DEFAULTS["time_limit_s"])
        if not isinstance(tl, int) or not 30 <= tl <= 1200:
            errors.append(f"{where}: time_limit_s must be an integer 30..1200")
        for key in ("hold_seconds", "baseline_seconds"):
            val = data.get(key, DEFAULTS[key])
            if not isinstance(val, int) or not 0 <= val <= 300:
                errors.append(f"{where}: {key} must be an integer 0..300")
        for phase in ("inject", "repair"):
            steps = steps_of(data, phase)
            if not steps:
                errors.append(f"{where}: [{phase}] needs at least one step")
        for phase in ("setup", "inject", "repair"):
            for step in steps_of(data, phase):
                if not isinstance(step, str) or not step.strip():
                    errors.append(f"{where}: empty or non-string step in [{phase}]")
        expected = data.get("expected", {})
        pb = expected.get("playbook")
        if not isinstance(pb, str) or not pb:
            errors.append(f"{where}: [expected] playbook is required")
        elif pb == "gap":
            # Kora has no playbook for this fault. Said out loud, never a made-up name (FT-1379).
            want = expected.get("wanted_playbook")
            if not isinstance(want, str) or not PLAYBOOK_NAME.fullmatch(want):
                errors.append(f"{where}: playbook = \"gap\" needs wanted_playbook (the name Kora should have)")
            if "plan" in expected:
                errors.append(f"{where}: a gap has no expected plan")
        elif pb != "none" and not PLAYBOOK_NAME.fullmatch(pb):
            errors.append(f"{where}: expected playbook {pb!r} must be none, gap or a playbook name (lower case, digits, _)")
        if pb != "gap" and "wanted_playbook" in expected:
            errors.append(f"{where}: wanted_playbook only goes with playbook = \"gap\"")
        if "plan" in expected:
            plan = expected["plan"]
            if pb == "none":
                errors.append(f"{where}: expected plan must be absent when the playbook is none")
            if not isinstance(plan, list) or not plan or not all(isinstance(x, str) and PLAN_STEP.fullmatch(x) for x in plan):
                errors.append(f"{where}: expected plan is a list of steps like verb or verb:arg:arg (a * stands for any argument)")
        dets = expected.get("detection", [])
        if not dets:
            errors.append(f"{where}: at least one [[expected.detection]] is required")
        for det in dets:
            if det.get("source") not in SOURCES:
                errors.append(f"{where}: detection source must be one of {sorted(SOURCES)}")
            if not det.get("template_hint"):
                errors.append(f"{where}: detection needs a template_hint")
        blob = path.read_text(encoding="utf-8")
        for m in IPV4.finditer(blob):
            if not m.group(0).startswith(OK_V4):
                errors.append(f"{where}: IPv4 {m.group(0)} is not a documentation or loopback address")
    if not seen:
        errors.append("no scenarios found")
    for e in errors:
        print(f"error: {e}")
    if errors:
        sys.exit(1)
    print(f"ok: {len(seen)} scenarios")


def plan(filter_text, random_n, seed):
    pool = all_scenarios()
    ids = sorted(pool)
    if filter_text:
        pats = [p.strip() for p in filter_text.split(",") if p.strip()]
        ids = [i for i in ids if any(fnmatch.fnmatchcase(i, p) for p in pats)]
        if not ids:
            sys.exit(f"filter matched no scenario: {filter_text}")
    if random_n:
        rng = random.Random(seed)
        ids = sorted(rng.sample(ids, min(random_n, len(ids))))
    include = []
    for sid in ids:
        data = pool[sid]
        tgt = TARGETS[data["target"]]
        limit = data.get("time_limit_s", DEFAULTS["time_limit_s"])
        include.append(
            {
                "id": sid,
                "target": data["target"],
                "runs_on": tgt["runs_on"],
                "timeout": math.ceil(limit / 60) + tgt["overhead_min"],
            }
        )
    print(json.dumps({"include": include}))


def builds(matrix_text):
    """The Tentacle builds a plan needs: x86_64 for every target but runner-arm, aarch64 for runner-arm."""
    targets = {item["target"] for item in json.loads(matrix_text)["include"]}
    include = []
    if targets - {"runner-arm"}:
        include.append({"arch": "x86_64", "runs_on": TARGETS["runner"]["runs_on"]})
    if "runner-arm" in targets:
        include.append({"arch": "aarch64", "runs_on": TARGETS["runner-arm"]["runs_on"]})
    print(json.dumps({"include": include}))


def bundle(sid, outdir):
    data = get_scenario(sid)
    env = os.environ
    expected = data.get("expected", {})
    truth = {
        "schema": BUNDLE_SCHEMA,
        "scenario_id": sid,
        "title": data["title"],
        "category": data["category"],
        "target": data["target"],
        "inject_start_utc": env.get("PG_T_START", ""),
        "inject_end_utc": env.get("PG_T_END", ""),
        "repair_end_utc": env.get("PG_T_REPAIR_END", ""),
        "expected_detections": expected.get("detection", []),
        "expected_playbook": expected.get("playbook", ""),
        "expected_playbook_wanted": expected.get("wanted_playbook"),
        "expected_plan": expected.get("plan"),
        # Optional, for the scorer: playbooks that are about the same thing but a different fix
        # ("noticed, wrong fix"), a word every such plan must contain, who is at fault when she
        # misses (triage), and why the Tentacle cannot be tested here (untestable).
        "expected_related": expected.get("related_playbooks"),
        "expected_related_target": expected.get("related_target"),
        "expected_triage": expected.get("triage"),
        "expected_untestable": expected.get("untestable"),
        "runner_image": {
            "os": env.get("ImageOS", ""),
            "version": env.get("ImageVersion", ""),
            "arch": env.get("PG_ARCH", ""),
        },
        "target_image": json.loads(env.get("PG_TARGET_INFO", "{}") or "{}"),
        "result": {"status": env.get("PG_STATUS", "unknown"), "error": env.get("PG_ERROR", "")},
        "steps": {"inject": steps_of(data, "inject"), "repair": steps_of(data, "repair")},
    }
    meta = {
        "bundle_schema": BUNDLE_SCHEMA,
        "format": "kora-proving-ground-bundle",
        "created_utc": env.get("PG_T_BUNDLE", ""),
        "collector": env.get("PG_COLLECTOR", "stub"),
        "run": {
            "repository": env.get("GITHUB_REPOSITORY", ""),
            "workflow": env.get("GITHUB_WORKFLOW", ""),
            "run_id": env.get("GITHUB_RUN_ID", ""),
            "run_attempt": env.get("GITHUB_RUN_ATTEMPT", ""),
            "sha": env.get("GITHUB_SHA", ""),
        },
    }
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "truth.json").write_text(json.dumps(truth, indent=2) + "\n", encoding="utf-8")
    (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


# --- scrubbing -------------------------------------------------------------
# The logs of a hosted runner say things about the runner that a public bundle
# should not carry. Rules are applied to every file under the bundle except the
# JSON written by the harness itself. Each rule is (name, bytes regex, replacement).

PRIVATE_V4 = (
    rb"\b(?:10\.(?!0\.2\.)\d{1,3}\.\d{1,3}\.\d{1,3}"  # 10.0.2.x is qemu user networking: kept
    rb"|192\.168\.\d{1,3}\.\d{1,3}"
    rb"|169\.254\.\d{1,3}\.\d{1,3}"
    rb"|172\.(?:1[6]|1[89]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"  # 172.17.x (docker0) is kept
)
# Token shapes are built from pieces so secret scanning never sees a literal.
GH_TOKEN = rb"\b(?:gh[pousr]_|github_" + rb"pat_)[A-Za-z0-9_]{20,}"
SCRUB_RULES = [
    ("github-token", re.compile(GH_TOKEN), b"REDACTED-TOKEN"),
    (
        "token-env",
        re.compile(rb"\b(ACTIONS_[A-Z_]*TOKEN|GITHUB_TOKEN|RUNNER_[A-Z_]*TOKEN)=[^\s\"'\\]+"),
        rb"\1=REDACTED",
    ),
    ("bearer", re.compile(rb"(?i)\b(authorization: *(?:bearer|basic|token)) +[A-Za-z0-9._~+/=-]{8,}"), rb"\1 REDACTED"),
    ("private-ip", re.compile(PRIVATE_V4), b"REDACTED-IP"),
    (
        "hardware-name",
        re.compile(rb"Hardware name: (?!QEMU)[^\n\"\\]*"),
        b"Hardware name: REDACTED (hosted runner)",
    ),
    ("dmi-line", re.compile(rb"DMI: (?!QEMU)[^\n\"\\]*"), b"DMI: REDACTED (hosted runner)"),
    # Hyper-V: NIC GUIDs in hv_netvsc lines, any MAC except qemu's 52:54:00:*, the host build string.
    ("hyperv-guid", re.compile(rb"(?i)\b(hv_netvsc|hv_storvsc|hv_utils|hv_balloon) [0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"), rb"\1 REDACTED-GUID"),
    ("mac", re.compile(rb"(?i)\b(?!52:54:00:)(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b"), b"REDACTED-MAC"),
    ("hyperv-host-build", re.compile(rb"(?i)(Hyper-V:?\s+Host Build:?\s*)[\w.\-]+"), rb"\1REDACTED"),
    # Runner names and the host name seen before the harness renames the machine.
    ("runner-name", re.compile(rb"(?i)\b(?:fv-az[0-9a-z-]*|GitHub[ -]Actions[ -]\d+)"), b"REDACTED-RUNNER"),
    ("runner-name-field", re.compile(rb"(?i)\b(runner[ _]name[:=] *)[^\s\"\\,]+"), rb"\1REDACTED-RUNNER"),
    ("journal-hostname", re.compile(rb'("_HOSTNAME"\s*:\s*")(?!pg-runner"|pg-vm"|pg-ct"|homeassistant")[^"\\]*(")'), rb"\1REDACTED-HOST\2"),
    ("hostname-set", re.compile(rb'(?i)((?:Hostname set to|Set hostname to) <)(?!pg-runner>|pg-vm>|pg-ct>|homeassistant>)[^>"\\\n]*(>)'), rb"\1REDACTED-HOST\2"),
    ("workspace-path", re.compile(rb"/home/runner/work/[^/\s\"]+/[^/\s\"]+"), b"/home/runner/work/REPO/REPO"),
    ("runner-agent", re.compile(rb"hosted-compute-agent"), b"runner-agent"),
    ("cloud-kernel", re.compile(rb"(\d+\.\d+\.\d+-\d+)-(?:azure|aws|gcp|gke)\b"), rb"\1-cloud"),
    ("cloud-device", re.compile(rb"cloud-azure_resource"), b"cloud-resource"),
]
# Identifiers that name one particular machine or boot: replaced by a salted
# hash, stable inside one bundle (events still group) and not linkable across bundles.
ID_FIELDS = re.compile(rb'("_(?:MACHINE_ID|BOOT_ID)"\s*:\s*")([0-9a-fA-F]{32})(")')
ID_BARE = re.compile(rb"(?<![0-9a-fA-F])(?:MACHINE_ID|BOOT_ID|machine-id|boot_id)([=: ]+)([0-9a-fA-F]{32})\b")
SKIP = {"truth.json", "meta.json"}


def scrub_bytes(data, salt):
    import hashlib

    def pseudo(raw):
        return hashlib.sha256(salt + raw).hexdigest()[:32].encode()

    counts = {}
    data, n = ID_FIELDS.subn(lambda m: m.group(1) + pseudo(m.group(2)) + m.group(3), data)
    if n:
        counts["machine-or-boot-id"] = n
    data, n = ID_BARE.subn(lambda m: m.group(0).replace(m.group(2), pseudo(m.group(2))), data)
    if n:
        counts["machine-or-boot-id"] = counts.get("machine-or-boot-id", 0) + n
    for name, rx, repl in SCRUB_RULES:
        data, n = rx.subn(repl, data)
        if n:
            counts[name] = n
    return data, counts


def scrub(outdir):
    salt = os.urandom(16)
    total = {}
    root = Path(outdir)
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink() or path.name in SKIP and path.parent == root:
            continue
        raw = path.read_bytes()
        new, counts = scrub_bytes(raw, salt)
        if new != raw:
            path.write_bytes(new)
        for k, v in counts.items():
            total[k] = total.get(k, 0) + v
    note = {"scrubbed": total}
    (root / "extra").mkdir(exist_ok=True)
    (root / "extra" / "scrub.json").write_text(json.dumps(note, indent=2) + "\n", encoding="utf-8")
    print("scrub: " + (", ".join(f"{k} x{v}" for k, v in sorted(total.items())) or "nothing to scrub"))


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    cmd = argv[1]
    if cmd == "check":
        check()
    elif cmd == "get":
        if argv[3] == "tentacle_roles":
            print(",".join(tentacle_roles(argv[2], get_scenario(argv[2]))))
        else:
            print(get_scenario(argv[2])[argv[3]])
    elif cmd == "steps":
        for step in steps_of(get_scenario(argv[2]), argv[3]):
            sys.stdout.write(step + "\0")
    elif cmd == "plan":
        filt, rnd, seed = "", 0, None
        rest = argv[2:]
        while rest:
            flag, val = rest[0], rest[1]
            rest = rest[2:]
            if flag == "--filter":
                filt = val
            elif flag == "--random":
                rnd = int(val)
            elif flag == "--seed":
                seed = val
            else:
                sys.exit(f"unknown flag {flag}")
        plan(filt, rnd, seed)
    elif cmd == "builds":
        builds(argv[2])
    elif cmd == "bundle":
        bundle(argv[2], argv[3])
    elif cmd == "scrub":
        scrub(argv[2])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
