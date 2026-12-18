//! Reads one JSON object per line on stdin, prints one JSON object per line.
//!
//! In:  {"id": "...", "source": "kmsg", "message": "...", "roles": ["..."],
//!       "unit": null, "fields": {"k": "v"}}
//! Out: {"id": "...", "valid": true, "playbooks": ["fs_readonly"]}
//!
//! "playbooks" are the ids of the starter-pack playbooks whose match rule
//! accepts the event (`Planner::matching`): detection and playbook choice,
//! with no state, no clock and no action. Anything it cannot build is
//! reported as {"valid": false, "error": "..."}.

use std::collections::BTreeSet;
use std::io::{BufRead, Write};

use kora_core::planner::PlanContext;
use kora_core::wire::{Event, Severity, Source};
use kora_core::Planner;
use serde_json::{Value, json};

fn build(v: &Value) -> Result<(Event, BTreeSet<String>), String> {
    let source = Source::parse(v["source"].as_str().ok_or("no source")?).ok_or("unknown source")?;
    let message = v["message"].as_str().ok_or("no message")?;
    let mut e = Event::new("DV-13", source, 1_797_000_000_000, Severity::Error, message);
    if let Some(u) = v["unit"].as_str() {
        e = e.with_unit(u);
    }
    if let Some(m) = v["fields"].as_object() {
        for (k, val) in m {
            e = e.with_field(k.as_str(), val.as_str().unwrap_or(""));
        }
    }
    e.check().map_err(|err| err.to_string())?;
    let roles = v["roles"]
        .as_array()
        .map(|a| a.iter().filter_map(|x| x.as_str().map(String::from)).collect())
        .unwrap_or_default();
    Ok((e, roles))
}

fn main() {
    let planner = Planner::starter().expect("the starter pack loads");
    let stdin = std::io::stdin();
    let mut out = std::io::stdout().lock();
    for line in stdin.lock().lines() {
        let Ok(line) = line else { break };
        if line.trim().is_empty() {
            continue;
        }
        let reply = match serde_json::from_str::<Value>(&line) {
            Err(e) => json!({"id": null, "valid": false, "error": e.to_string()}),
            Ok(v) => {
                let id = v["id"].clone();
                match build(&v) {
                    Err(e) => json!({"id": id, "valid": false, "error": e}),
                    Ok((event, roles)) => {
                        let ctx = PlanContext {
                            now_ms: event.time_ms,
                            roles,
                            ..PlanContext::default()
                        };
                        let m: Vec<&str> = planner.matching(&event, &ctx);
                        json!({"id": id, "valid": true, "playbooks": m})
                    }
                }
            }
        };
        writeln!(out, "{reply}").expect("stdout");
    }
}
