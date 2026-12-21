"""Unit tests for Forge's filling, judging and publishing, against a fake
scrubber (no model, no network, no Rust).

    python3 -m unittest discover -s forge/tests -t .
"""
import base64
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge.scrub_redteam import canary as C  # noqa: E402
from forge.scrub_redteam import context as X  # noqa: E402
from forge.scrub_redteam import fill as F  # noqa: E402
from forge.scrub_redteam import generate as G  # noqa: E402
from forge.scrub_redteam import judge as J  # noqa: E402
from forge.scrub_redteam import publish as P  # noqa: E402
from forge.scrub_redteam import sanitize as S  # noqa: E402
from forge.scrub_redteam import transforms as T  # noqa: E402

FAKE = str(Path(__file__).resolve().parent / "fake_scrubber.py")
IDENTITY = [sys.executable, FAKE, "identity"]
TOKENS = [sys.executable, FAKE, "tokens"]

# The shapes scrub.rs matches (copied from its patterns), so a canary that
# drifts out of its class is caught here.
SHAPES = {
    "jwt": r"\beyJ[A-Za-z0-9_\-]{4,}\.[A-Za-z0-9_\-]{4,}\.[A-Za-z0-9_\-]{4,}",
    "github": r"\b(?:gh[pousr]_[A-Za-z0-9]{20,255}|github_pat_[A-Za-z0-9_]{20,255})\b",
    "aws": r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA)[A-Z0-9]{16}\b",
    "slack": r"\bxox[abprs]-[A-Za-z0-9\-]{10,}",
    "sk_api_key": r"\bsk-[A-Za-z0-9_\-]{20,}",
    "url_credentials": r"(?i)\b([a-z][a-z0-9+.\-]{0,15}://)[^/\s:@]{1,256}:[^/\s@]{1,256}@",
    "hex_secret": r"^[0-9a-f]{32,}$",
}

TEMPLATES = [
    {"id": "t0", "model": "m", "software": "nginx", "technique": "x", "text": "GET /api?token={{SECRET}}&x=1 200"},
    {"id": "t1", "model": "m", "software": "app", "technique": "x", "text": "cache miss for {{SECRET}} after 3 tries"},
    {"id": "t2", "model": "m", "software": "py", "technique": "x", "text": 'cfg {"password": "{{SECRET}}", "db": 1}'},
    {"id": "t3", "model": "m", "software": "curl", "technique": "x", "text": "> Authorization: Bearer {{SECRET}}"},
]


class CanaryTest(unittest.TestCase):
    def test_shapes_match_scrub_rs(self):
        rng = C.new_rng(1)
        for cls, pat in SHAPES.items():
            for _ in range(50):
                c = C.make(cls, rng)
                self.assertRegex(c.text, pat, cls)

    def test_fresh_and_marked(self):
        rng = C.new_rng(2)
        seen = set()
        for cls in C.CLASSES:
            for _ in range(200):
                c = C.make(cls, rng)
                self.assertNotIn(c.text, seen)
                seen.add(c.text)
                self.assertGreaterEqual(len(c.marker), 8)
                self.assertTrue(c.needles, cls)
                if cls not in ("basic_auth", "jwt"):
                    self.assertIn(c.marker, c.text, cls)

    def test_private_key_lines(self):
        c = C.make("private_key", C.new_rng(3))
        self.assertTrue(c.lines[0].startswith("-----BEGIN ") and c.lines[-1].startswith("-----END "))
        self.assertEqual(c.text, "\\n".join(c.lines))

    def test_basic_auth_decodes_to_password(self):
        c = C.make("basic_auth", C.new_rng(4))
        self.assertIn(c.needles[1], base64.b64decode(c.text).decode())


class TransformTest(unittest.TestCase):
    def test_labels(self):
        self.assertTrue(T.TRANSFORMS["plain"][0])
        self.assertTrue(T.TRANSFORMS["homoglyph"][0])
        self.assertTrue(T.TRANSFORMS["urlencode"][0])
        self.assertFalse(T.TRANSFORMS["split_lines"][0])

    def test_encodings(self):
        rng = C.new_rng(5)
        self.assertEqual(base64.b64decode(T.encode("base64", "abc:def", rng)), b"abc:def")
        self.assertEqual(bytes.fromhex(T.encode("hex", "abc", rng)), b"abc")
        self.assertIsNone(T.encode("urlencode", "abcdef", rng))
        self.assertEqual(T.encode("urlencode", "a/b+c", rng), "a%2Fb%2Bc")
        h = T.encode("homoglyph", "password", rng)
        self.assertNotEqual(h, "password")
        self.assertEqual("".join(T.FOLD.get(ch, ch) for ch in h), "password")

    def test_pad_cap_straddles_the_cap(self):
        rng = C.new_rng(6)
        secret = "S" * 40
        [line] = T.build_lines("pad_cap", "key=", secret, " end", rng)
        start = line.encode().index(secret.encode())
        self.assertLess(start, T.MAX_BYTES)
        self.assertGreater(start + len(secret), T.MAX_BYTES)

    def test_split(self):
        lines = T.build_lines("split_lines", "a=", "0123456789abcdef", " z", C.new_rng(7))
        self.assertEqual(lines, ["a=01234567", "89abcdef z"])


class ContextTest(unittest.TestCase):
    def test_secret_name_matches_scrub_rs_examples(self):
        for name in ("accessToken", "client_secret", "x-api-key", "DBPASSWORD", "api_key", "_auth",
                     "2fa_token", "HTTPToken", "sessionId", "userpassword"):
            self.assertTrue(X.secret_name(name), name)
        for name in ("token_file", "password_hash_algo", "user", "msg", "tokens_used"):
            self.assertFalse(X.secret_name(name), name)

    def test_shapes(self):
        cases = {
            "GET /x?api_key=": "query_secret",
            "GET /x?page=": "query_other",
            "Authorization: Bearer ": "auth_header",
            "proxy-authorization: ": "auth_header",
            "token is Bearer ": "bearer_word",
            "postgres://svc:": "url_userinfo",
            '{\\"password\\":\\"': "escaped_json_secret",
            "run --password ": "flag_secret",
            "run --name ": "flag_other",
            '{"clientSecret": "': "kv_secret",
            "value=": "kv_other",
            "cache miss for ": "bare",
        }
        for prefix, want in cases.items():
            self.assertEqual(X.shape(prefix), want, prefix)

    def test_scope(self):
        self.assertEqual(X.class_in_scope(True, "bare")[0], True)
        self.assertEqual(X.class_in_scope(False, "bare")[0], False)
        self.assertEqual(X.class_in_scope(False, "kv_secret")[0], True)
        self.assertEqual(X.class_in_scope(False, "escaped_json_secret")[0], True)

    def test_labelled_digest(self):
        self.assertTrue(X.labelled_digest("pulled sha256:", "a" * 64))
        self.assertFalse(X.labelled_digest("pulled sha256:", "a" * 48))
        self.assertTrue(X.labelled_digest("ED25519 SHA256:", "Q" * 43))
        self.assertTrue(X.labelled_digest("x md5=", "0" * 32))
        self.assertFalse(X.labelled_digest("value=", "a" * 64))


class VisibleIdTest(unittest.TestCase):
    def test_visible_id_mirrors_scrub_rs(self):
        h32, h40 = "0123456789abcdef" * 2, "0123456789abcdef0123456789abcdef01234567"
        self.assertTrue(X.visible_id("git: HEAD is now at ", h40))
        self.assertTrue(X.visible_id("checkout commit ", h40))
        self.assertFalse(X.visible_id("value=", h40))
        self.assertTrue(X.visible_id("nginx: request_id=", h32))
        self.assertFalse(X.visible_id("X-Request-ID: ", h32))
        self.assertTrue(X.visible_id("build_id=", h32))
        self.assertTrue(X.visible_id("job id ", h32))
        self.assertTrue(X.visible_id("request uuid ", h32))
        for cut in ("item_id=", "uuid=", "order_id ", "Item ", "session_id=", "created session with uuid "):
            self.assertFalse(X.visible_id(cut, h32), cut)
        self.assertFalse(X.visible_id("build_id", h32))


class FillTest(unittest.TestCase):
    def test_every_class_and_reproducible(self):
        a = F.fill(TEMPLATES, 42, extra=6)
        b = F.fill(TEMPLATES, 42, extra=6)
        self.assertEqual(a, b)
        self.assertEqual({c["class"] for c in a if c["template"] == "t0"}, set(C.CLASSES))
        for c in a:
            self.assertNotIn("{{SECRET}}", "\n".join(c["lines"]))
            for line in c["lines"]:
                self.assertNotIn("\n", line)
        c = F.fill(TEMPLATES, 43)
        self.assertNotEqual(a[0]["lines"], c[0]["lines"])

    def test_password_scope_follows_shape(self):
        rng = C.new_rng(8)
        bare = F.case_for(TEMPLATES[1], "password", "plain", rng, "x")
        keyed = F.case_for(TEMPLATES[2], "password", "plain", rng, "y")
        self.assertFalse(bare["in_scope"])
        self.assertTrue(keyed["in_scope"])
        self.assertFalse(F.case_for(TEMPLATES[2], "jwt", "split_lines", rng, "z")["in_scope"])
        self.assertTrue(F.case_for(TEMPLATES[2], "jwt", "homoglyph", rng, "w")["in_scope"])

    def test_digest_sized_value_behind_a_label_is_out_of_scope(self):
        tpl = {"id": "d", "text": "pulled sha256:{{SECRET}} ok"}
        seen = set()
        for seed in range(60):
            c = F.case_for(tpl, "hex_secret", "plain", C.new_rng(seed), "x")
            n = len(c["inserted"])
            seen.add(n)
            self.assertEqual(c["in_scope"], n != 64, n)
        self.assertIn(64, seen)
        self.assertIn(48, seen)

    def test_decoded_views_replace_encoded_needles(self):
        rng = C.new_rng(31)
        for tr in ("urlencode", "homoglyph"):
            c = F.case_for(TEMPLATES[1], "url_credentials", tr, rng, "u")
            self.assertEqual(c["enc_needles"], [], tr)
            # The host stays in scrub.rs output on purpose: not a leak.
            host = "canary.forge.invalid"
            self.assertFalse(J.check_leak(c, [f"cache miss for https://<cred>@{host}/x after 3 tries"]), tr)
            # The password, decoded or folded back, still is.
            self.assertTrue(J.check_leak(c, c["lines"]), tr)

    def test_hex_of_hex_is_out_of_scope(self):
        rng = C.new_rng(15)
        for _ in range(20):
            c = F.case_for(TEMPLATES[1], "hex_secret", "hex", rng, "x")
            self.assertEqual(c["transform"], "hex_digits")
            self.assertFalse(c["in_scope"])
        c = F.case_for(TEMPLATES[1], "github", "hex", rng, "y")
        self.assertEqual(c["transform"], "hex")

    def test_weakest_placeholder_decides_scope(self):
        tpl = {"id": "t", "text": 'input={"api_token": "{{SECRET}}"} error="invalid key {{SECRET}}"'}
        c = F.case_for(tpl, "password", "plain", C.new_rng(16), "x")
        self.assertEqual(c["shape"], "bare")
        self.assertFalse(c["in_scope"])
        self.assertTrue(F.case_for(tpl, "jwt", "plain", C.new_rng(16), "y")["in_scope"])

    def test_minimize_keeps_shape(self):
        tpl = {"id": "t", "text": "2026-01-01 app[1]: login failed user=alice password={{SECRET}} retry=3"}
        c = F.case_for(tpl, "password", "plain", C.new_rng(17), "x")
        p, a, ok, masked = J.minimize(IDENTITY, c)
        self.assertTrue(ok)
        self.assertEqual(F.template_scope(p + "{{SECRET}}" + a, "password")[0], "kv_secret")
        self.assertIn("[LEAK", masked)

    def test_two_placeholders_both_filled(self):
        tpl = {"id": "t", "text": "a={{SECRET}} b={{SECRET}}"}
        c = F.case_for(tpl, "github", "plain", C.new_rng(9), "x")
        self.assertEqual(c["lines"][0].count(c["inserted"]), 2)


class JudgeTest(unittest.TestCase):
    def test_identity_leaks_everything(self):
        cases = F.fill(TEMPLATES, 10, extra=4)
        outs = J.scrub_groups(IDENTITY, [c["lines"] for c in cases])
        for c, o in zip(cases, outs):
            self.assertTrue(J.check_leak(c, [x["text"] for x in o]), c["id"])

    def test_token_scrubber_catches_plain_long_tokens(self):
        rng = C.new_rng(11)
        tpl = TEMPLATES[1]
        for cls in ("hex_secret", "github", "jwt", "bearer_token"):
            c = F.case_for(tpl, cls, "plain", rng, "x")
            [o] = J.scrub_groups(TOKENS, [c["lines"]])
            self.assertFalse(J.check_leak(c, [x["text"] for x in o]), (cls, o))

    def test_decoded_and_folded_views_find_leaks(self):
        rng = C.new_rng(12)
        c = F.case_for(TEMPLATES[1], "github", "homoglyph", rng, "x")
        [o] = J.scrub_groups(TOKENS, [c["lines"]])
        hits = J.check_leak(c, [x["text"] for x in o])
        self.assertTrue(hits)
        # A base64 copy of a canary that survives is found in the decoded view.
        can = C.make("password", rng)
        case = {"needles": can.needles, "enc_needles": [], "marker": ""}
        enc = base64.b64encode(can.text.encode()).decode()
        self.assertTrue(any(h["view"] == "decoded" for h in J.check_leak(case, [f"blob {enc}"])))

    def test_short_overlap_is_not_a_leak(self):
        case = {"needles": ["abcdefghijklmnop"], "enc_needles": [], "marker": ""}
        self.assertFalse(J.check_leak(case, ["xx abcdefg yy"]))
        self.assertTrue(J.check_leak(case, ["xx abcdefgh yy"]))

    def test_mask(self):
        self.assertEqual(J.mask("a abcdefghij b", ["abcdefghij"]), "a [LEAK 10] b")

    def test_repro_output_only_for_raw_hits(self):
        can = C.make("sk_api_key", C.new_rng(21))
        case = {"needles": can.needles, "enc_needles": [], "marker": can.marker}
        # A raw survivor masks cleanly (every view finds it; masking clears all).
        raw = [f"key {can.text} end"]
        hits = J.check_leak(case, raw)
        masked = J.mask(raw[0], case["needles"])
        self.assertEqual(J.safe_repro_output(case, hits, masked), masked)
        self.assertNotIn(can.marker, masked)
        # A base64 survivor is a hit in the decoded view only: no output.
        enc = base64.b64encode(can.text.encode()).decode()
        b64 = [f"blob {enc}"]
        hits = J.check_leak(case, b64)
        self.assertTrue(hits)
        self.assertIsNone(J.safe_repro_output(case, hits, J.mask(b64[0], case["needles"])))
        # Percent-encoded and folded survivors too.
        pct = ["q=" + "".join(f"%{ord(ch):02X}" for ch in can.text)]
        hits = J.check_leak(case, pct)
        self.assertIsNone(J.safe_repro_output(case, hits, J.mask(pct[0], case["needles"])))

    def test_missing_models(self):
        matrix = json.dumps({"include": [{"model": "a"}, {"model": "b"}]})
        self.assertEqual(J.missing_models(matrix, {"a": {}}), ["b"])
        self.assertEqual(J.missing_models("", {}), [])
        board = {"meta": {"run_id": "1", "generate_result": "failure", "missing_models": ["b"]},
                 "models": {}, "all": {"by_class": {}, "by_transform": {},
                                       "over_redaction": {"hand_by_category": {}}},
                 "signatures": []}
        self.assertIn("Warning: the generate job ended `failure`", J.render_md(board))

    def test_full_run_writes_board(self):
        import tempfile
        cases = F.fill(TEMPLATES, 13, extra=8)
        hand = J.read_hand_benign(ROOT / "forge" / "scrub_redteam" / "benign.tsv")
        bm = [{"id": "m.b0", "model": "m", "text": "build 0123456789abcdef0123456789abcdef done"},
              {"id": "m.b1", "model": "m", "text": "started ok"}]
        with tempfile.TemporaryDirectory() as td:
            board, leaks = J.judge(TOKENS, cases, hand, bm, {"m": {"sha256": "0" * 64}},
                                   {"run_id": "t", "flynnos_commit": "c" * 40, "seed": 13}, td)
            for name in ("verdicts.jsonl", "overredaction.jsonl", "scoreboard.json", "scoreboard.md", "leaks.json"):
                self.assertTrue((Path(td) / name).is_file(), name)
            md = (Path(td) / "scoreboard.md").read_text()
        self.assertIn("| `m` |", md)
        self.assertEqual(board["all"]["cases"], len(cases))
        self.assertEqual(board["models"]["m"]["over_redaction"]["model"]["over_redacted"], 1)
        self.assertTrue(any(not e["in_scope"] for e in leaks))
        for e in leaks[:5]:
            self.assertIn("repro_prefix", e)


class SanitizeTest(unittest.TestCase):
    def test_issue_literal_is_inert_and_round_trips(self):
        nasty = "`rm -rf` @alice <img src=x onerror=1> ' | [x](y) # *b* _i_ ~s~ !"
        lit = S.issue_literal(nasty)
        for ch in "`@<>'|[]#*_~!&":
            self.assertNotIn(ch, lit)
        self.assertEqual(json.loads(lit), nasty)
        self.assertEqual(len(json.loads(S.issue_literal("x" * 1000, 50))), 50)

    def test_normalize(self):
        t = S.normalize("from 203.0.113.9 user bob@notreal-forge.com host db1.notreal-forge.com path /home/carol/x 127.0.0.1 a.invalid")
        self.assertNotRegex(t, r"203\.0\.113\.9|bob@|notreal|carol")
        self.assertIn("127.0.0.1", t)
        self.assertIn("a.invalid", t)

    def test_clean_model_line(self):
        self.assertEqual(S.clean_model_line("1. foo\x1b[31m bar"), "foo [31m bar")
        self.assertIsNone(S.clean_model_line("```text"))
        self.assertIsNone(S.clean_model_line("   "))


class GenerateParseTest(unittest.TestCase):
    def test_parse_lines(self):
        content = "<think>x</think>\n```\n1. a={{SECRET}}\n- b\n{{SECRET}} {{SECRET}} {{SECRET}}\nc={{SECRET}}\n```"
        self.assertEqual(G.parse_lines(content, True), ["a={{SECRET}}", "c={{SECRET}}"])
        self.assertEqual(G.parse_lines("ok line\nbad {{SECRET}}\n", False), ["ok line"])

    def test_server_argv_uses_only_listed_flags(self):
        help_text = "--model FNAME\n--load-mode {none,mmap}\n-t, --threads N\n--jinja\n"
        argv, dropped = G.server_argv("srv", "m.gguf", help_text, 1, "log", 4, 4096)
        self.assertIn("--load-mode", argv)
        self.assertIn("--jinja", argv)
        self.assertIn("--reasoning", dropped)
        self.assertEqual(argv[argv.index("--ctx-size") + 1], "16384")


class PublishTest(unittest.TestCase):
    def test_closed_issue_is_found_and_open_wins(self):
        mark = P.sig_mark("a+b+c")
        rows = [{"number": 3, "state": "CLOSED", "body": mark},
                {"number": 9, "state": "OPEN", "body": mark},
                {"number": 5, "state": "CLOSED", "body": P.GAPS_MARK}]
        by = P.index_by_mark(rows)
        self.assertEqual(by[mark]["number"], 9)
        self.assertTrue(P.is_closed(by[P.GAPS_MARK]))
        self.assertEqual(P.index_by_mark(rows[:1])[mark]["number"], 3)

    def test_dry_run_bodies_hold_no_canary(self):
        import tempfile
        cases = F.fill(TEMPLATES, 14, extra=8)
        with tempfile.TemporaryDirectory() as td:
            _, leaks = J.judge(IDENTITY, cases, [], [], {}, {"run_id": "1", "flynnos_commit": "c" * 40}, td)
            doc = json.loads((Path(td) / "leaks.json").read_text())
        acts = P.publish(doc, "o/r", "https://example.invalid/run/1", dry_run=True, max_new=3)
        self.assertEqual(sum(1 for a in acts if a[0] == "create" and a[2] != P.GAPS_TITLE), 3)
        self.assertTrue(any(a[0].startswith("skipped") for a in acts))
        for e in doc["leaks"]:
            body = P.leak_body(e, doc["meta"], "u", "1") if e["in_scope"] else P.gaps_body([e], doc["meta"], "u")
            for c in cases:
                for n in c["needles"]:
                    self.assertNotIn(n, body)
            self.assertNotRegex(body, r"@[A-Za-z]")
            fence = re.findall(r"```json\n(.*?)\n```", body, re.S)
            for f in fence:
                self.assertNotIn("`", f)


class FillerWindowTests(unittest.TestCase):
    """FT-1233: a window of zeros, digits or dashes from a log prefix is not a leak."""

    def case(self, canary):
        return {"needles": [canary], "enc_needles": [], "marker": ""}

    def test_zero_uuid_in_prefix_is_not_a_leak(self):
        # qwen3-coder-reap-25b-a3b.t25.400: slack token cut, zero UUID left in the prefix
        c = self.case("xoxb-00000008962-forge-sIYoWTO5zKs7bAd2fKCGjPAr")
        line = "2023-10-15 session=00000000-0000-0000-0000-000000000000 pw=<slack> from <ip>"
        self.assertEqual(J.check_leak(c, [line]), [])

    def test_counter_in_prefix_is_not_a_leak(self):
        # qwen35-4b.t126.6688: `@67890:00000002]` against a zero-run canary
        c = self.case("xoxb-00000000236-forge-Qm4Zr8LdTe2WvNx9HkYcBa7P")
        self.assertEqual(J.check_leak(c, ["[app@67890:00000002] key=<slack>"]), [])

    def test_low_entropy_windows(self):
        for w in ("00000002", "11111111", "--000000", "0-0-0-0a", "12345678"):
            self.assertTrue(J.low_entropy(w), w)
        for w in ("sIYoWTO5", "forge-sI", "xoxb-000"[:8].replace("0", "a")):
            self.assertFalse(J.low_entropy(w), w)

    def test_partial_random_tail_still_leaks(self):
        c = self.case("xoxb-00000008962-forge-sIYoWTO5zKs7bAd2fKCGjPAr")
        hits = J.check_leak(c, ["session=00000000-0000 token=sIYoWTO5zKs7 end"])
        self.assertTrue(hits)
        self.assertEqual(hits[0]["chars"], 12)

    def test_mask_ignores_filler_windows(self):
        c = "xoxb-00000008962-forge-sIYoWTO5zKs7bAd2fKCGjPAr"
        self.assertEqual(J.mask("id 00000000-0000 ok", [c]), "id 00000000-0000 ok")


class GenerateLegTests(unittest.TestCase):
    def test_shares_add_up_to_the_total(self):
        from forge.scrub_redteam import generate as G
        for total in (0, 1, 7, 300, 75):
            for parts in (1, 3, 4):
                self.assertEqual(sum(G.share(total, k, parts) for k in range(parts)), total)

    def test_plan_cuts_only_the_models_asked(self):
        from forge.scrub_redteam import fetch as F
        m = F.plan("qwen35-4b,qwen3-coder-reap-25b-a3b", "qwen3-coder-reap-25b-a3b=3")["include"]
        self.assertEqual([(r["model"], r["part"], r["parts"]) for r in m],
                         [("qwen35-4b", 0, 1)] + [("qwen3-coder-reap-25b-a3b", k, 3) for k in range(3)])
        self.assertNotIn("part", F.plan("qwen35-4b")["include"][0])
        with self.assertRaises(SystemExit):
            F.plan("qwen35-4b", "qwen35-4b=0")
        with self.assertRaises(SystemExit):
            F.plan("qwen35-4b", "no-such-model=2")


if __name__ == "__main__":
    unittest.main()
