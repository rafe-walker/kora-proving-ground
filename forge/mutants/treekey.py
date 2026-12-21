"""A cache key for the cargo-mutants shards that follows the code under test, not the flynnos sha.

    python3 -m forge.mutants.treekey --src flynnos-src --files crates/a/src/x.rs,crates/b/src/y.rs \
        --extra "<tool and toolchain parts>"

cargo-mutants is deterministic: the same crates under test, the same crates they build on, the same
lockfile, tool and toolchain give the same survivors. Flynnos main moves many times a day, mostly in
crates this job never reads, and a key made from the commit made every one of those a cold round (about
40 minutes of shards). This key is the sha256 of the content of

* the crate directory of every file under test (sources, tests, Cargo.toml; never target/ or .git/),
* every workspace crate those depend on by `path` (dependencies, dev-dependencies, build-dependencies,
  target-specific tables and `workspace = true` entries that resolve to a path), recursively,
* the workspace Cargo.toml, Cargo.lock and rust-toolchain file if present,
* and the `--extra` text (the shard layout, cargo-mutants version, toolchain and cap).

Anything else in the workspace cannot change which mutants the tests catch. Standard library only
(tomllib needs Python 3.11; the runner has 3.12).
"""
import argparse
import hashlib
import sys
import tomllib
from pathlib import Path

SKIP_DIRS = {"target", ".git"}
DEP_TABLES = ("dependencies", "dev-dependencies", "build-dependencies")
# .cargo/config* changes build flags and features, so a cached shard must not
# outlive a change there (review of #84).
ROOT_FILES = ("Cargo.toml", "Cargo.lock", "rust-toolchain", "rust-toolchain.toml",
              ".cargo/config.toml", ".cargo/config")


def crate_dir_of(file):
    """crates/NAME/src/x.rs -> crates/NAME"""
    parts = Path(file).parts
    if "src" not in parts or parts.index("src") < 1:
        raise ValueError(f"not a crate source file: {file}")
    return Path(*parts[:parts.index("src")])


def _path_deps(manifest, workspace_deps):
    """Dependency paths of one manifest as (path, relative_to_workspace_root); a `workspace = true`
    entry's path is relative to the workspace manifest, every other one to the crate."""
    out = []
    tables = [manifest.get(t, {}) for t in DEP_TABLES]
    for target in (manifest.get("target") or {}).values():
        tables += [target.get(t, {}) for t in DEP_TABLES]
    for table in tables:
        for spec in table.values():
            if not isinstance(spec, dict):
                continue
            if spec.get("path"):
                out.append((spec["path"], False))
            elif spec.get("workspace"):
                name = next((k for k, v in table.items() if v is spec), "")
                ws = workspace_deps.get(spec.get("package") or name, {})
                if isinstance(ws, dict) and ws.get("path"):
                    out.append((ws["path"], True))
    return out


def closure(src, files):
    """The workspace-relative crate directories the tested files depend on, themselves included."""
    src = Path(src).resolve()
    root_manifest = {}
    if (src / "Cargo.toml").is_file():
        root_manifest = tomllib.loads((src / "Cargo.toml").read_text(encoding="utf-8"))
    ws_deps = (root_manifest.get("workspace") or {}).get("dependencies") or {}
    todo = [crate_dir_of(f) for f in files]
    seen = set()
    while todo:
        d = todo.pop()
        if d in seen:
            continue
        seen.add(d)
        mf = src / d / "Cargo.toml"
        if not mf.is_file():
            continue
        manifest = tomllib.loads(mf.read_text(encoding="utf-8"))
        for rel, from_root in _path_deps(manifest, ws_deps):
            dep = ((src if from_root else src / d) / rel).resolve()
            try:
                dep = dep.relative_to(src)
            except ValueError:
                continue  # outside the checkout: not ours to key on
            todo.append(dep)
    return sorted(seen)


def _hash_tree(h, src, rel):
    base = src / rel
    for p in sorted(base.rglob("*")):
        if any(part in SKIP_DIRS for part in p.relative_to(base).parts) or not p.is_file():
            continue
        h.update(f"{p.relative_to(src).as_posix()}\0".encode())
        h.update(hashlib.sha256(p.read_bytes()).digest())


def key(src, files, extra=""):
    src = Path(src).resolve()
    h = hashlib.sha256()
    h.update(f"forge-treekey-1\0{extra}\0".encode())
    for d in closure(src, files):
        h.update(f"dir {d.as_posix()}\0".encode())
        if (src / d).is_dir():
            _hash_tree(h, src, d)
    for name in ROOT_FILES:
        f = src / name
        h.update(f"file {name}\0".encode())
        if f.is_file():
            h.update(hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()[:32]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--src", required=True)
    ap.add_argument("--files", required=True, help="comma-separated crates/NAME/src/FILE.rs")
    ap.add_argument("--extra", default="")
    a = ap.parse_args(argv)
    files = [f for f in a.files.split(",") if f]
    try:
        print(key(a.src, files, a.extra))
    except (ValueError, OSError) as exc:
        print(f"treekey: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
