//! One JSON object per line in, one per line out. Nothing is run but regex matching.
//!
//! {"op":"scrub","id":"x","lines":["..."]}
//!     -> {"id":"x","scrubbed":["..."]}               (kora-core's Scrubber, one scrubber for all lines)
//! {"op":"parse","id":"x","pattern":"...","groups":["a"],"examples":[{"line":"..","expect":{"a":"v"}}],
//!  "negatives":["..."],"fuzz_ms":250,"size_limit":2097152}
//!     -> {"id":"x","compiled":true,"examples":[{"ok":true,"why":""}],"negatives_matched":0,"fuzz":{"ok":true,"worst_ms":3}}
//! {"op":"rule","id":"x","pattern":"...","replacement":"...","examples":[{"line":"..","secret":".."}],
//!  "benign":["..."],"fuzz_ms":250,"size_limit":2097152}
//!     -> {"id":"x","compiled":true,"examples":[{"ok":true,"why":""}],"benign_changed":0,"fuzz":{...}}
//! A rule is applied AFTER kora-core's scrubber: a secret the scrubber already hides counts as hidden.

use std::io::{BufRead, Write};
use std::time::Instant;

use kora_core::Scrubber;
use regex::RegexBuilder;
use serde_json::{Value, json};

fn strs(v: &Value) -> Vec<String> {
    v.as_array().map(|a| a.iter().filter_map(|x| x.as_str().map(String::from)).collect()).unwrap_or_default()
}

fn build(v: &Value) -> Result<regex::Regex, String> {
    let pat = v["pattern"].as_str().ok_or("no pattern")?;
    if pat.len() > 2000 {
        return Err("the pattern is longer than 2000 bytes".into());
    }
    let limit = v["size_limit"].as_u64().unwrap_or(2_097_152) as usize;
    RegexBuilder::new(pat).size_limit(limit).dfa_size_limit(limit).build().map_err(|e| {
        let s = e.to_string();
        s.lines().last().unwrap_or("bad pattern").chars().take(160).collect()
    })
}

/// Adversarial inputs built from the examples; the worst time over all of them.
fn fuzz(re: &regex::Regex, seeds: &[String], budget_ms: u64, replace: Option<&str>) -> Value {
    let mut inputs: Vec<String> = vec!["a".repeat(65536), "ab".repeat(32768), " ".repeat(65536), "9".repeat(65536),
                                       "=".repeat(30000) + &"\"".repeat(30000), "-".repeat(65536)];
    for s in seeds {
        inputs.push(format!("{}{}", s, "x".repeat(60000)));
        inputs.push(format!("{}{}", "x".repeat(60000), s));
        inputs.push(s.repeat((65536 / s.len().max(1)).max(2)));
        inputs.push(s.replace(' ', &" ".repeat(200)));
    }
    let mut worst = 0u128;
    for i in &inputs {
        let t = Instant::now();
        match replace {
            Some(r) => {
                let _ = re.replace_all(i, r);
            }
            None => {
                let _ = re.captures_iter(i).count();
            }
        }
        worst = worst.max(t.elapsed().as_millis());
    }
    json!({"ok": worst <= budget_ms as u128, "worst_ms": worst as u64, "inputs": inputs.len()})
}

fn parse(v: &Value) -> Value {
    let id = v["id"].clone();
    let re = match build(v) {
        Ok(r) => r,
        Err(e) => return json!({"id": id, "compiled": false, "error": e}),
    };
    let groups = strs(&v["groups"]);
    let mut exs = Vec::new();
    let mut lines = Vec::new();
    for ex in v["examples"].as_array().map(|a| a.as_slice()).unwrap_or(&[]) {
        let line = ex["line"].as_str().unwrap_or("");
        lines.push(line.to_string());
        let (ok, why) = match re.captures(line) {
            None => (false, "no match".to_string()),
            Some(c) => {
                let mut bad = String::new();
                for g in &groups {
                    let want = ex["expect"][g].as_str().unwrap_or("");
                    let got = c.name(g).map(|m| m.as_str()).unwrap_or("<missing>");
                    if got != want {
                        bad = format!("group {g}: got {got:?}, want {want:?}");
                        break;
                    }
                }
                (bad.is_empty(), bad)
            }
        };
        exs.push(json!({"ok": ok, "why": why}));
    }
    let neg = strs(&v["negatives"]).iter().filter(|l| re.is_match(l)).count();
    let fz = fuzz(&re, &lines, v["fuzz_ms"].as_u64().unwrap_or(250), None);
    json!({"id": id, "compiled": true, "examples": exs, "negatives_matched": neg, "fuzz": fz})
}

fn rule(v: &Value) -> Value {
    let id = v["id"].clone();
    let re = match build(v) {
        Ok(r) => r,
        Err(e) => return json!({"id": id, "compiled": false, "error": e}),
    };
    let rep = v["replacement"].as_str().unwrap_or("<redacted>").to_string();
    let mut exs = Vec::new();
    let mut lines = Vec::new();
    for ex in v["examples"].as_array().map(|a| a.as_slice()).unwrap_or(&[]) {
        let line = ex["line"].as_str().unwrap_or("");
        let secret = ex["secret"].as_str().unwrap_or("");
        lines.push(line.to_string());
        let base = Scrubber::new().clean(line);
        let after = re.replace_all(&base, rep.as_str()).to_string();
        let (ok, why) = if after.contains(secret) {
            (false, "the secret is still there".to_string())
        } else if after.chars().count() < line.chars().count() / 2 {
            (false, "the rule removed more than half of the line".to_string())
        } else {
            (true, String::new())
        };
        exs.push(json!({"ok": ok, "why": why, "already_hidden": !base.contains(secret)}));
    }
    let mut changed = 0;
    let mut sc = Scrubber::new();
    for l in strs(&v["benign"]) {
        let base = sc.clean(&l);
        if re.replace_all(&base, rep.as_str()) != base.as_str() {
            changed += 1;
        }
    }
    let fz = fuzz(&re, &lines, v["fuzz_ms"].as_u64().unwrap_or(250), Some(&rep));
    json!({"id": id, "compiled": true, "examples": exs, "benign_changed": changed, "fuzz": fz})
}

fn main() {
    let stdin = std::io::stdin();
    let mut out = std::io::stdout().lock();
    for line in stdin.lock().lines() {
        let Ok(line) = line else { break };
        if line.trim().is_empty() {
            continue;
        }
        let reply = match serde_json::from_str::<Value>(&line) {
            Err(e) => json!({"id": null, "error": e.to_string()}),
            Ok(v) => match v["op"].as_str() {
                Some("scrub") => {
                    let mut sc = Scrubber::new();
                    let s: Vec<String> = strs(&v["lines"]).iter().map(|l| sc.clean(l)).collect();
                    json!({"id": v["id"], "scrubbed": s})
                }
                Some("parse") => parse(&v),
                Some("rule") => rule(&v),
                _ => json!({"id": v["id"], "error": "unknown op"}),
            },
        };
        writeln!(out, "{reply}").expect("stdout");
    }
}
