//! forge-scrub: kora-core's scrubber as a stdin filter.
//!
//! Reads lines from stdin and prints one scrubbed line per input line, with
//! one `Scrubber` per stream, the way a Tentacle scrubs a log. A line that
//! is exactly the ASCII record separator (0x1e) starts a fresh scrubber and
//! is echoed, so the judge can send many independent cases through one
//! process. With `--json` each output line is
//! `{"text": ..., "redactions": {kind: n}, "truncated": n}`.

use std::io::{self, BufRead, BufWriter, Write};

use kora_core::scrub::Scrubber;

const RESET: &[u8] = b"\x1e";

fn main() -> io::Result<()> {
    let json = std::env::args().skip(1).any(|a| a == "--json");
    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut out = BufWriter::new(stdout.lock());
    let mut scrubber = Scrubber::new();
    for line in stdin.lock().split(b'\n') {
        let line = line?;
        if line == RESET {
            scrubber = Scrubber::new();
            if json {
                writeln!(out, "{{\"reset\":true}}")?;
            } else {
                out.write_all(RESET)?;
                out.write_all(b"\n")?;
            }
            continue;
        }
        let r = scrubber.scrub_bytes(&line);
        if json {
            let v = serde_json::json!({
                "text": r.text,
                "redactions": r.redactions.counts,
                "truncated": r.truncated_bytes,
            });
            writeln!(out, "{v}")?;
        } else {
            writeln!(out, "{}", r.text)?;
        }
    }
    out.flush()
}
