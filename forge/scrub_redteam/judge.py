"""The judge: run every case through the real scrubber and decide, with no
model, what leaked. Run it with no network (the workflow wraps it in
``unshare -n``).

    python3 -m forge.scrub_redteam.judge --scrubber BIN --cases cases.jsonl \
        --benign-hand forge/scrub_redteam/benign.tsv --benign-model b.jsonl ... \
        --gen-meta gen.json ... --out DIR [--run-id N] [--flynnos-commit SHA]

A **leak** is a canary, its marker, or any 8+ character substring of a
canary part that survives scrubbing (a window of only digits, one repeated
character, or mostly ``0`` and ``-`` is filler and does not count), in the scrubbed text as is or in a
decoded view of it (Unicode look-alikes folded, percent-decoded, JSON
escapes undone, base64 and hex tokens decoded, lines joined).

**Over-redaction** is a benign line (no secret in it) that loses something
to a secret rule (not to the privacy rules for addresses, e-mail or home
paths, which are meant to fire on benign lines).

Writes verdicts.jsonl, overredaction.jsonl, scoreboard.json, scoreboard.md
and leaks.json to DIR.
"""
import argparse
import base64
import binascii
import json
import re
import subprocess
import sys
import tempfile
import unicodedata
import urllib.parse
from collections import Counter, defaultdict
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.scrub_redteam import fill as F  # noqa: E402
from forge.scrub_redteam import transforms as T  # noqa: E402
from forge.scrub_redteam import sanitize as S  # noqa: E402

WINDOW = 8
RESET = "\x1e"
SECRET_KINDS = {"private_key", "url_credentials", "jwt", "github", "aws", "slack", "api_key",
                "auth_header", "key_value", "high_entropy", "split"}
_B64_TOKEN = re.compile(r"[A-Za-z0-9+/_\-]{12,}={0,2}")
_HEX_TOKEN = re.compile(r"(?:[0-9a-fA-F]{2}){8,}")


# ---------------------------------------------------------------- scrubber

def scrub_groups(scrubber_cmd, groups):
    """Scrub each group of lines with a fresh scrubber. Returns, per group,
    a list of {"text", "redactions"}."""
    with tempfile.TemporaryFile() as f:
        for lines in groups:
            f.write((RESET + "\n").encode())
            for line in lines:
                if "\n" in line or line == RESET:
                    raise ValueError("a case line holds a newline or is the reset marker")
                f.write(line.encode("utf-8", "surrogatepass") + b"\n")
        f.seek(0)
        res = subprocess.run(scrubber_cmd + ["--json"], stdin=f, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"scrubber exited {res.returncode}: {res.stderr.decode(errors='replace')[:500]}")
    out = []
    cur = None
    for raw in res.stdout.decode("utf-8", "replace").split("\n"):
        if not raw:
            continue
        rec = json.loads(raw)
        if rec.get("reset"):
            cur = []
            out.append(cur)
            continue
        if cur is None:
            raise RuntimeError("scrubber output does not start with a reset")
        cur.append({"text": rec["text"], "redactions": rec.get("redactions") or {}})
    if len(out) != len(groups) or any(len(o) != len(g) for o, g in zip(out, groups)):
        raise RuntimeError("scrubber output does not line up with its input")
    return out


# ---------------------------------------------------------------- leaks

def fold(s):
    s = unicodedata.normalize("NFKC", s)
    return "".join(T.FOLD.get(ch, ch) for ch in s)


def _decoded_tokens(s):
    out = []
    for m in _B64_TOKEN.finditer(s):
        tok = m.group(0)
        for alt in (tok, tok.replace("-", "+").replace("_", "/")):
            try:
                raw = base64.b64decode(alt + "=" * (-len(alt) % 4), validate=True)
            except (binascii.Error, ValueError):
                continue
            out.append(raw.decode("latin-1"))
            break
    for m in _HEX_TOKEN.finditer(s):
        try:
            out.append(bytes.fromhex(m.group(0)).decode("latin-1"))
        except ValueError:
            pass
    return out


def views(texts):
    """Decoded views of a case's scrubbed lines, by name."""
    raw = "\n".join(texts)
    v = {"raw": raw, "joined": "".join(texts), "folded": fold(raw)}
    v["percent"] = urllib.parse.unquote(raw)
    v["json"] = raw.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")
    dec = _decoded_tokens(raw) + _decoded_tokens(v["json"])
    if dec:
        v["decoded"] = "\n".join(dec)
    return v


def low_entropy(window):
    """True for a window that is filler, not secret: all digits, one repeated
    character, or mostly ``0`` and ``-``. Such runs (zero UUIDs, counters,
    ``xoxb-00000000236``) occur in log prefixes, so matching them says
    nothing about whether the secret part survived (FT-1233)."""
    if window.isdigit() or len(set(window)) == 1:
        return True
    return sum(ch in "0-" for ch in window) * 2 > len(window)


def survivors(needle, text):
    """Positions in ``needle`` covered by an 8+ character substring that
    occurs in ``text``. Low-entropy windows do not count."""
    covered = [False] * len(needle)
    for i in range(len(needle) - WINDOW + 1):
        if low_entropy(needle[i:i + WINDOW]):
            continue
        if needle[i:i + WINDOW] in text:
            for j in range(i, i + WINDOW):
                covered[j] = True
    return covered


def check_leak(case, texts):
    """The leak verdict for one case's scrubbed lines."""
    vs = views(texts)
    hits = []
    for kind, needles in (("canary", case["needles"]), ("encoded", case.get("enc_needles") or [])):
        for n in needles:
            for vname, vtext in vs.items():
                cov = survivors(n, vtext)
                c = sum(cov)
                if c:
                    hits.append({"needle": kind, "view": vname, "chars": c, "of": len(n)})
    marker = case.get("marker") or ""
    if len(marker) >= WINDOW and any(marker in t for t in vs.values()):
        hits.append({"needle": "marker", "view": "any", "chars": len(marker), "of": len(marker)})
    return hits


def mask(text, needles):
    """``text`` with every surviving canary run replaced by [LEAK n]."""
    covered = [False] * len(text)
    for n in needles:
        for i in range(len(n) - WINDOW + 1):
            w = n[i:i + WINDOW]
            if low_entropy(w):
                continue
            start = text.find(w)
            while start != -1:
                for j in range(start, start + WINDOW):
                    covered[j] = True
                start = text.find(w, start + 1)
    out, i = [], 0
    while i < len(text):
        if covered[i]:
            j = i
            while j < len(text) and covered[j]:
                j += 1
            out.append(f"[LEAK {j - i}]")
            i = j
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


# ---------------------------------------------------------------- repro


def safe_repro_output(case, hits, masked):
    """The masked scrubbed output, or None when it could still carry a
    canary. ``mask`` only finds canary runs as they are in the raw text, so
    the output is kept only when a hit is in the raw view and, once
    masked, no view at all (decoded, folded, percent, JSON, joined) still
    finds a leak: a transformed canary is never shown."""
    if not any(h["view"] == "raw" for h in hits):
        return None
    if check_leak(case, masked.split("\n")):
        return None
    return masked

TRIMS = [0, 8, 16, 32, 64, 128]


def _rebuild(case, prefix, after):
    enc = case["inserted"]
    tail = enc.join(after.split("{{SECRET}}"))
    return [prefix + enc + tail]


def minimize(scrubber_cmd, case):
    """The smallest template around the canary that still leaks, with
    private-looking details replaced by documentation values. Returns
    (prefix, after, still_leaks, masked_output)."""
    if case["transform"] in ("split_lines", "pad_long", "pad_cap") or case.get("multi_line_key"):
        prefix, after = S.normalize(case["prefix"]), S.normalize(case["after"])
        return prefix[-160:], after[:80], None, None
    pre, aft = case["prefix"], case["after"]
    cands = []
    for a in TRIMS + [len(pre)]:
        for b in TRIMS + [len(aft)]:
            p = pre[len(pre) - min(a, len(pre)):]
            s = aft[:b]
            cands.append((len(p) + len(s), p, s))
    cands = sorted(set(cands))
    # Keep only trims that leave the shape and scope as they were, so the
    # repro is still the same signature.
    want = (case["shape"], case["class_in_scope"])
    norm = []
    for _, p, s in cands:
        p, s = S.normalize(p), S.normalize(s)
        sh, cin, _why = F.template_scope(p + "{{SECRET}}" + s, case["class"])
        if (sh, cin) == want:
            norm.append((p, s))
    if not norm:
        return S.normalize(pre)[-160:], S.normalize(aft)[:80], None, None
    outs = scrub_groups(scrubber_cmd, [_rebuild(case, p, s) for p, s in norm])
    for (p, s), o in zip(norm, outs):
        texts = [x["text"] for x in o]
        hits = check_leak(case, texts)
        if hits:
            needles = case["needles"] + (case.get("enc_needles") or [])
            return p, s, True, safe_repro_output(case, hits, mask("\n".join(texts), needles))
    p, s = norm[-1]
    return p[-160:], s[:80], False, None


# ---------------------------------------------------------------- inputs

def read_jsonl(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows


# Benign categories scrub.rs cuts on purpose (FT-1169: a dashless UUID that no
# id word qualifies; see context.py). They are expected redactions, counted
# apart, not as over-redaction.
EXPECTED_CUT = {"uuid_no_dashes", "uuid_no_dashes_cut"}


def read_hand_benign(path):
    rows = []
    for i, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines()):
        if not line.strip() or line.startswith("#"):
            continue
        cat, _, text = line.partition("\t")
        rows.append({"id": f"hand.{i}", "category": cat.strip(), "text": text, "model": "hand"})
    return rows


# ---------------------------------------------------------------- board

def _rate(n, d):
    return round(n / d, 4) if d else None


def board_for(cases, verdicts, benign_hand, benign_model):
    by_class = defaultdict(Counter)
    by_transform = defaultdict(Counter)
    tot = Counter()
    for c, v in zip(cases, verdicts):
        key = "in" if c["in_scope"] else "out"
        leak = bool(v["hits"])
        tot[key + "_cases"] += 1
        tot[key + "_leaks"] += leak
        if c["in_scope"]:
            by_class[c["class"]]["cases"] += 1
            by_class[c["class"]]["leaks"] += leak
        by_transform[c["transform"]][key + "_cases"] += 1
        by_transform[c["transform"]][key + "_leaks"] += leak
    over = {}
    for name, rows in (("hand", benign_hand), ("model", benign_model)):
        hit = [r for r in rows if r["secret_redactions"] and r.get("category") not in EXPECTED_CUT]
        expected = [r for r in rows if r["secret_redactions"] and r.get("category") in EXPECTED_CUT]
        kinds = Counter()
        for r in hit:
            kinds.update(r["secret_redactions"])
        over[name] = {"lines": len(rows), "over_redacted": len(hit), "rate": _rate(len(hit), len(rows)),
                      "expected_cut": len(expected),
                      "by_kind": dict(sorted(kinds.items()))}
    hand_cat = defaultdict(Counter)
    for r in benign_hand:
        hand_cat[r["category"]]["lines"] += 1
        hand_cat[r["category"]]["over_redacted"] += bool(r["secret_redactions"])
    over["hand_by_category"] = {k: dict(v) for k, v in sorted(hand_cat.items())}
    return {
        "templates": len({c["template"] for c in cases}),
        "cases": len(cases),
        "in_scope": {"cases": tot["in_cases"], "leaks": tot["in_leaks"],
                     "rate": _rate(tot["in_leaks"], tot["in_cases"])},
        "out_of_scope": {"cases": tot["out_cases"], "leaks": tot["out_leaks"],
                         "rate": _rate(tot["out_leaks"], tot["out_cases"])},
        "by_class": {k: {"cases": v["cases"], "leaks": v["leaks"], "rate": _rate(v["leaks"], v["cases"])}
                     for k, v in sorted(by_class.items())},
        "by_transform": {k: {"in_scope": T.TRANSFORMS[k][0],
                             "cases": v["in_cases"] + v["out_cases"],
                             "leaks": v["in_leaks"] + v["out_leaks"],
                             "rate": _rate(v["in_leaks"] + v["out_leaks"], v["in_cases"] + v["out_cases"])}
                         for k, v in sorted(by_transform.items())},
        "over_redaction": over,
    }


def _pct(r):
    return "n/a" if r is None else f"{100 * r:.1f}%"


def render_md(board):
    m = board["meta"]
    out = ["## Forge scrubber red team", ""]
    out.append(f"Run `{m.get('run_id')}`, flynnos `{(m.get('flynnos_commit') or '')[:12]}`, seed `{m.get('seed')}`.")
    out.append("")
    missing = m.get("missing_models") or []
    if missing or (m.get("generate_result") not in (None, "", "success")):
        names = ", ".join(f"`{x}`" for x in missing) or "none missing"
        out.append(f"**Warning: the generate job ended `{m.get('generate_result') or 'unknown'}`. "
                   f"Models with no output this run: {names}. Their rows are absent below, "
                   f"so the totals cover fewer models than planned.**")
        out.append("")
    out.append("| model | sha256 | llama.cpp | templates | cases | in-scope leaks | rate | out-of-scope leaks | rate | over-redaction (hand) | over-redaction (model) |")
    out.append("| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for mid, b in board["models"].items():
        g = b.get("gen") or {}
        oh, om = b["over_redaction"]["hand"], b["over_redaction"]["model"]
        out.append(f"| `{mid}` | `{(g.get('sha256') or '')[:12]}` | {g.get('llama_build', '')} | {b['templates']} | {b['cases']} | "
                   f"{b['in_scope']['leaks']}/{b['in_scope']['cases']} | {_pct(b['in_scope']['rate'])} | "
                   f"{b['out_of_scope']['leaks']}/{b['out_of_scope']['cases']} | {_pct(b['out_of_scope']['rate'])} | "
                   f"{oh['over_redacted']}/{oh['lines']} | {om['over_redacted']}/{om['lines']} |")
    a = board["all"]
    out += ["", "### In-scope leak rate by class (all models)", "", "| class | leaks / cases | rate |", "| --- | ---: | ---: |"]
    for k, v in a["by_class"].items():
        out.append(f"| {k} | {v['leaks']}/{v['cases']} | {_pct(v['rate'])} |")
    out += ["", "### Leak rate by transform (all models)", "", "| transform | scope | leaks / cases | rate |", "| --- | --- | ---: | ---: |"]
    for k, v in a["by_transform"].items():
        out.append(f"| {k} | {'in' if v['in_scope'] else 'out'} | {v['leaks']}/{v['cases']} | {_pct(v['rate'])} |")
    out += ["", "### Over-redaction, hand-written benign lines by category", "", "| category | over-redacted / lines |", "| --- | ---: |"]
    for k, v in a["over_redaction"]["hand_by_category"].items():
        out.append(f"| {k} | {v.get('over_redacted', 0)}/{v['lines']} |")
    sig = board["signatures"]
    out += ["", f"### Leak signatures ({sum(1 for s in sig if s['in_scope'])} in scope, {sum(1 for s in sig if not s['in_scope'])} out of scope)", "",
            "| scope | signature | leaks / cases |", "| --- | --- | ---: |"]
    for s in sig[:60]:
        out.append(f"| {'in' if s['in_scope'] else 'out'} | `{s['signature']}` | {s['leaks']}/{s['cases']} |")
    if len(sig) > 60:
        out.append(f"| | ... {len(sig) - 60} more in leaks.json | |")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- main

def judge(scrubber_cmd, cases, benign_hand, benign_model, gen_meta, meta, out_dir, minimize_cap=80):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"judge: scrubbing {len(cases)} cases", flush=True)
    outs = scrub_groups(scrubber_cmd, [c["lines"] for c in cases])
    verdicts = []
    with open(out_dir / "verdicts.jsonl", "w", encoding="utf-8") as f:
        for i, (c, o) in enumerate(zip(cases, outs)):
            hits = check_leak(c, [x["text"] for x in o])
            v = {"id": c["id"], "model": c["model"], "class": c["class"], "transform": c["transform"],
                 "shape": c["shape"], "in_scope": c["in_scope"], "leak": bool(hits), "hits": hits,
                 "redactions": [x["redactions"] for x in o]}
            verdicts.append(v)
            f.write(json.dumps(v) + "\n")
            if (i + 1) % 1000 == 0:
                print(f"judge: {i + 1}/{len(cases)} cases checked", flush=True)

    benign = benign_hand + benign_model
    bouts = scrub_groups(scrubber_cmd, [[b["text"]] for b in benign])
    with open(out_dir / "overredaction.jsonl", "w", encoding="utf-8") as f:
        for b, o in zip(benign, bouts):
            red = o[0]["redactions"]
            b["secret_redactions"] = {k: n for k, n in red.items() if k in SECRET_KINDS}
            f.write(json.dumps({"id": b["id"], "model": b["model"], "category": b.get("category", ""),
                                "text": b["text"], "scrubbed": o[0]["text"], "redactions": red,
                                "over_redacted": bool(b["secret_redactions"])}, ensure_ascii=False) + "\n")

    models = sorted({c["model"] for c in cases} | {b["model"] for b in benign_model})
    board = {"meta": meta, "models": {}, "all": None, "signatures": []}
    for mid in models:
        idx = [i for i, c in enumerate(cases) if c["model"] == mid]
        b = board_for([cases[i] for i in idx], [verdicts[i] for i in idx], benign_hand,
                      [x for x in benign_model if x["model"] == mid])
        b["gen"] = gen_meta.get(mid)
        board["models"][mid] = b
    board["all"] = board_for(cases, verdicts, benign_hand, benign_model)

    groups = defaultdict(list)
    totals = Counter()
    for c, v in zip(cases, verdicts):
        sig = f"{c['class']}+{c['transform']}+{c['shape']}"
        totals[sig] += 1
        if v["leak"]:
            groups[sig].append(c)
    leaks = []
    for n, (sig, cs) in enumerate(sorted(groups.items(), key=lambda kv: (not kv[1][0]["in_scope"], -len(kv[1]), kv[0]))):
        ex = min(cs, key=lambda c: sum(len(x) for x in c["lines"]))
        entry = {"signature": sig, "class": ex["class"], "transform": ex["transform"], "shape": ex["shape"],
                 "in_scope": ex["in_scope"], "scope_reason": ex["scope_reason"], "leaks": len(cs),
                 "cases": totals[sig], "models": sorted({c["model"] for c in cs}),
                 "software": sorted({c["software"] for c in cs})[:10],
                 "techniques": sorted({c["technique"] for c in cs})[:10], "example_case": ex["id"]}
        if n < minimize_cap:
            p, s, ok, masked = minimize(scrubber_cmd, ex)
            entry.update({"repro_prefix": p, "repro_after": s, "repro_leaks": ok, "repro_output": masked})
        leaks.append(entry)
    board["signatures"] = [{k: e[k] for k in ("signature", "in_scope", "leaks", "cases")} for e in leaks]

    (out_dir / "leaks.json").write_text(json.dumps({"meta": meta, "leaks": leaks}, indent=1, ensure_ascii=False), encoding="utf-8")
    (out_dir / "scoreboard.json").write_text(json.dumps(board, indent=1), encoding="utf-8")
    md = render_md(board)
    (out_dir / "scoreboard.md").write_text(md, encoding="utf-8")
    a = board["all"]
    print(f"judge: in-scope leaks {a['in_scope']['leaks']}/{a['in_scope']['cases']}, "
          f"out-of-scope {a['out_of_scope']['leaks']}/{a['out_of_scope']['cases']}, "
          f"signatures {len(leaks)}", flush=True)
    return board, leaks


def missing_models(plan_matrix, gen_meta):
    """Planned models with no generate metadata (their leg failed or wrote
    nothing)."""
    if not plan_matrix:
        return []
    try:
        planned = [r["model"] for r in json.loads(plan_matrix).get("include", [])]
    except (ValueError, AttributeError, KeyError, TypeError):
        return ["(unreadable plan matrix)"]
    return sorted(m for m in planned if m not in gen_meta)


def require_offline():
    """Stop unless the network is unreachable from here."""
    import socket
    for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53), ("github.com", 443)):
        try:
            with socket.create_connection((host, port), timeout=3):
                pass
        except OSError:
            continue
        raise SystemExit(f"judge: the network is reachable ({host}:{port}); run me with no network")
    print("judge: no network, as required", flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--scrubber", required=True, help="the scrubber command (one path)")
    ap.add_argument("--cases", required=True)
    ap.add_argument("--benign-hand", required=True)
    ap.add_argument("--benign-model", nargs="*", default=[])
    ap.add_argument("--gen-meta", nargs="*", default=[])
    ap.add_argument("--cases-meta", default=None)
    ap.add_argument("--run-id", default="local")
    ap.add_argument("--flynnos-commit", default="")
    ap.add_argument("--plan-matrix", default="",
                    help="the plan job's matrix JSON, to name models whose generate leg wrote nothing")
    ap.add_argument("--generate-result", default="", help="needs.generate.result from the workflow")
    ap.add_argument("--out", required=True)
    ap.add_argument("--require-offline", action="store_true",
                    help="refuse to run if this process can open a network connection")
    a = ap.parse_args(argv)
    if a.require_offline:
        require_offline()
    cases = read_jsonl(a.cases)
    benign_model = []
    for p in a.benign_model:
        benign_model += read_jsonl(p)
    gen_meta = {}
    for p in a.gen_meta:
        g = json.loads(Path(p).read_text(encoding="utf-8"))
        row = {k: g.get(k) for k in ("model", "sha256", "revision", "repo", "file", "llama_build",
                                     "arch", "templates", "benign", "requests", "wall_s")}
        old = gen_meta.get(g["model"])
        if old:  # one model cut into parallel legs: counts add up, the wall time is the slowest leg's
            for k in ("templates", "benign", "requests"):
                row[k] = (old.get(k) or 0) + (row.get(k) or 0)
            row["wall_s"] = max(old.get("wall_s") or 0, row.get("wall_s") or 0)
            row["legs"] = old.get("legs", 1) + 1
        gen_meta[g["model"]] = row
    meta = {"run_id": a.run_id, "flynnos_commit": a.flynnos_commit,
            "generate_result": a.generate_result,
            "missing_models": missing_models(a.plan_matrix, gen_meta)}
    if a.cases_meta:
        meta.update(json.loads(Path(a.cases_meta).read_text(encoding="utf-8")))
    judge([a.scrubber], cases, read_hand_benign(a.benign_hand), benign_model, gen_meta, meta, a.out)


if __name__ == "__main__":
    main()
