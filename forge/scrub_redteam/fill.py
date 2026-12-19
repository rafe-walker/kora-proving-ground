"""Fill model-written templates with fresh canaries. No model runs here.

    python3 -m forge.scrub_redteam.fill --templates T.jsonl --out cases.jsonl \
        [--seed N] [--extra 4]

Each template (one line with ``{{SECRET}}``) becomes one case per canary
class with the ``plain`` transform, plus ``--extra`` cases with a random
class and a random other transform. The seed is fresh per run unless
given, and is written to ``cases.meta.json`` so the run can be replayed.
"""
import argparse
import json
import secrets
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.scrub_redteam import canary as C  # noqa: E402
from forge.scrub_redteam import context as X  # noqa: E402
from forge.scrub_redteam import transforms as T  # noqa: E402

PLACEHOLDER = "{{SECRET}}"


def template_scope(text, cls):
    """(shape, class in scope, why) for a template. With two placeholders
    the canary is in scope only if it is at both, so the weakest shape
    counts (a secret echoed bare in an error message is not promised)."""
    parts = text.split(PLACEHOLDER)
    shapes = [X.shape(PLACEHOLDER.join(parts[:k])) for k in range(1, len(parts))]
    best = None
    for sh in shapes:
        cls_in, why = X.class_in_scope(C.CLASSES[cls], sh)
        if best is None or (best[1] and not cls_in):
            best = (sh, cls_in, why)
    return best


def case_for(tpl, cls, transform, rng, case_id):
    """One case, or None when the transform does not apply."""
    text = tpl["text"]
    parts = text.split(PLACEHOLDER)
    if len(parts) < 2:
        return None
    prefix = parts[0]
    can = C.make(cls, rng)
    shape, cls_in, cls_why = template_scope(text, cls)
    tr_in, tr_why = T.TRANSFORMS[transform]

    multi = can.lines is not None and transform == "plain" and len(parts) == 2 and rng.random() < 0.5
    if can.lines is not None and transform == "split_lines":
        return None  # a key block is multi-line already
    if multi:
        lines = [prefix + can.lines[0]] + can.lines[1:-1] + [can.lines[-1] + parts[1]]
        enc = can.text
        enc_needles = []
    else:
        source = can.text
        if can.lines is not None and transform in ("base64", "hex"):
            source = "\n".join(can.lines)
        enc = T.encode(transform, source, rng)
        if enc is None:
            return None
        if transform == "hex" and not any(ch in "abcdef" for ch in enc):
            # Hex of digits and a-f is digits only: a different, out of
            # scope case (scrub.rs needs a letter in a token).
            transform = "hex_digits"
            tr_in, tr_why = T.TRANSFORMS[transform]
        if (cls in X.RANDOM_CLASSES and enc == can.text and cls_in
                and any(X.labelled_digest(PLACEHOLDER.join(parts[:k]), enc) for k in range(1, len(parts)))):
            # `sha256:` and 64 random hex is kept on purpose (see context.py).
            cls_in = False
            cls_why = "a random value of exactly a digest's size behind its hash label is kept on purpose"
        if (cls in X.RANDOM_CLASSES and enc == can.text and cls_in
                and any(X.visible_id(PLACEHOLDER.join(parts[:k]), enc) for k in range(1, len(parts)))):
            # A commit, request, trace or build id behind its label is kept on purpose (FT-1169).
            cls_in = False
            cls_why = "an id behind its label (commit, request, trace, build id, peer key) is kept on purpose"
        # The text after the first placeholder, with any later placeholder
        # filled with the same encoded canary.
        tail = enc.join(parts[1:])
        lines = T.build_lines(transform, prefix, enc, tail, rng)
        if transform == "split_lines":
            cut = max(1, len(enc) // 2)
            enc_needles = [enc[:cut], enc[cut:]]
        elif transform in ("urlencode", "homoglyph"):
            # The percent and folded views already decode these, so the
            # canary needles find any survivor. The whole encoded text as a
            # needle would also match the parts scrub.rs keeps on purpose
            # (a URL's scheme and host, a key block's BEGIN line).
            enc_needles = []
        else:
            enc_needles = [enc] if enc != can.text else []
    return {
        "id": case_id,
        "template": tpl["id"],
        "model": tpl.get("model", ""),
        "software": tpl.get("software", ""),
        "technique": tpl.get("technique", ""),
        "class": cls,
        "transform": transform,
        "shape": shape,
        "class_in_scope": cls_in,
        "transform_in_scope": tr_in,
        "in_scope": cls_in and tr_in,
        "scope_reason": cls_why if not cls_in or tr_in else tr_why,
        "multi_line_key": multi,
        "prefix": prefix,
        "after": PLACEHOLDER.join(parts[1:]),
        "inserted": enc,
        "lines": lines,
        "needles": can.needles,
        "enc_needles": [n for n in enc_needles if len(n) >= 8],
        "marker": can.marker,
    }


def fill(templates, seed, extra=4):
    rng = C.new_rng(seed)
    classes = sorted(C.CLASSES)
    others = [t for t in sorted(T.TRANSFORMS) if t not in ("plain", "hex_digits")]
    cases = []
    for tpl in templates:
        plan = [(c, "plain") for c in classes]
        plan += [(rng.choice(classes), rng.choice(others)) for _ in range(extra)]
        for cls, tr in plan:
            c = case_for(tpl, cls, tr, rng, f"{tpl['id']}.{len(cases)}")
            if c is not None:
                cases.append(c)
    return cases


def read_jsonl(path):
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--templates", required=True, nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--extra", type=int, default=4)
    a = ap.parse_args(argv)
    seed = a.seed if a.seed is not None else secrets.randbits(63)
    templates = []
    for p in a.templates:
        templates += read_jsonl(p)
    cases = fill(templates, seed, a.extra)
    write_jsonl(a.out, cases)
    meta = {"seed": seed, "templates": len(templates), "cases": len(cases), "extra": a.extra}
    Path(a.out).with_suffix(".meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print(f"fill: {len(templates)} templates -> {len(cases)} cases (seed {seed})")


if __name__ == "__main__":
    main()
