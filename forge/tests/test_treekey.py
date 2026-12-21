"""Unit tests for the cargo-mutants shard cache key (synthetic crates only).

    python3 -m unittest discover -s forge/tests -t .
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge.mutants import treekey as T  # noqa: E402

FILES = ["crates/alpha/src/lib.rs"]


def write(root, rel, text):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def workspace(root):
    write(root, "Cargo.toml", '[workspace]\nmembers = ["crates/*"]\n[workspace.dependencies]\nbeta = { path = "crates/beta" }\n')
    write(root, "Cargo.lock", "version = 4\n")
    write(root, "crates/alpha/Cargo.toml",
          '[package]\nname = "alpha"\n[dependencies]\nbeta = { workspace = true }\nserde = "1"\n'
          '[dev-dependencies]\ngamma = { path = "../gamma" }\n')
    write(root, "crates/alpha/src/lib.rs", "pub fn a() {}\n")
    write(root, "crates/beta/Cargo.toml", '[package]\nname = "beta"\n')
    write(root, "crates/beta/src/lib.rs", "pub fn b() {}\n")
    write(root, "crates/gamma/Cargo.toml", '[package]\nname = "gamma"\n[target.\'cfg(unix)\'.dependencies]\ndelta = { path = "../delta" }\n')
    write(root, "crates/gamma/src/lib.rs", "pub fn g() {}\n")
    write(root, "crates/delta/Cargo.toml", '[package]\nname = "delta"\n')
    write(root, "crates/delta/src/lib.rs", "pub fn d() {}\n")
    write(root, "crates/other/Cargo.toml", '[package]\nname = "other"\n')
    write(root, "crates/other/src/lib.rs", "pub fn o() {}\n")


class TreeKeyTests(unittest.TestCase):
    def test_closure_follows_path_workspace_and_target_dependencies(self):
        with tempfile.TemporaryDirectory() as t:
            workspace(t)
            got = [d.as_posix() for d in T.closure(t, FILES)]
            self.assertEqual(got, ["crates/alpha", "crates/beta", "crates/delta", "crates/gamma"])

    def test_a_change_in_an_unrelated_crate_keeps_the_key(self):
        with tempfile.TemporaryDirectory() as t:
            workspace(t)
            before = T.key(t, FILES, "x")
            write(t, "crates/other/src/lib.rs", "pub fn o() { println!(); }\n")
            write(t, "crates/alpha/target/junk.bin", "build output")
            self.assertEqual(T.key(t, FILES, "x"), before)

    def test_a_change_in_the_code_under_test_or_what_it_builds_on_changes_the_key(self):
        for rel in ("crates/alpha/src/lib.rs", "crates/beta/src/lib.rs", "crates/delta/src/lib.rs",
                    "crates/alpha/Cargo.toml", "Cargo.lock", "Cargo.toml"):
            with tempfile.TemporaryDirectory() as t:
                workspace(t)
                before = T.key(t, FILES, "x")
                p = Path(t) / rel
                p.write_text(p.read_text(encoding="utf-8") + "\n# edit\n", encoding="utf-8")
                self.assertNotEqual(T.key(t, FILES, "x"), before, rel)

    def test_adding_or_changing_cargo_config_changes_the_key(self):
        for rel in (".cargo/config.toml", ".cargo/config"):
            with tempfile.TemporaryDirectory() as t:
                workspace(t)
                before = T.key(t, FILES, "x")
                write(t, rel, '[build]\nrustflags = ["--cfg", "x"]\n')
                added = T.key(t, FILES, "x")
                self.assertNotEqual(added, before, rel)
                write(t, rel, '[build]\nrustflags = ["--cfg", "y"]\n')
                self.assertNotEqual(T.key(t, FILES, "x"), added, rel)

    def test_the_extra_text_is_part_of_the_key(self):
        with tempfile.TemporaryDirectory() as t:
            workspace(t)
            self.assertNotEqual(T.key(t, FILES, "24"), T.key(t, FILES, "16"))

    def test_a_file_outside_a_crate_is_refused(self):
        with self.assertRaises(ValueError):
            T.crate_dir_of("README.md")


if __name__ == "__main__":
    unittest.main()
