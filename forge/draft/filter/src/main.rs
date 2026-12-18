//! Loads a drafted playbook with kora-core's own parser and replays lines over
//! the starter pack plus the draft. One JSON object per line in and out.
//!
//! In:  {"op": "info"}
//!      {"op": "replay", "id": "...", "draft": "<toml text or null>",
//!       "lines": [{"id": "...", "source": "journal", "message": "...", "unit": null}]}
//! Out: {"op": "info", "verbs": [...], "checks": [...], "starter": ["id", ...]}
//!      {"op": "replay", "id": "...", "loaded": true, "playbook": "new_id", "mode": "Warn",
//!       "verbs": ["restart_unit"], "matches": {"line-id": ["pb", ...]}}
//!      {"op": "replay", "id": "...", "loaded": false, "error": "..."}
//!
//! `draft: null` replays the starter pack alone (the baseline). The playbook
//! parser applies the verb allowlist and checks; nothing is run here.

use std::collections::{BTreeMap, BTreeSet};
use std::io::{BufRead, Write};

use kora_core::pack;
use kora_core::planner::PlanContext;
use kora_core::playbook::{self, ACTION_VERBS, CHECKS};
use kora_core::wire::{Event, Severity, Source};
use kora_core::Planner;
use serde_json::{Value, json};

fn event(l: &Value) -> Result<Event, String> {
    let source = Source::parse(l["source"].as_str().ok_or("no source")?).ok_or("unknown source")?;
    let msg = l["message"].as_str().ok_or("no message")?;
    let mut e = Event::new("DV-13", source, 1_797_000_000_000, Severity::Error, msg);
    if let Some(u) = l["unit"].as_str() {
        e = e.with_unit(u);
    }
    e.check().map_err(|x| x.to_string())?;
    Ok(e)
}

fn replay(v: &Value) -> Value {
    let id = v["id"].clone();
    let starter = match pack::playbooks() {
        Ok(p) => p,
        Err(e) => return json!({"op": "replay", "id": id, "loaded": false, "error": e.to_string()}),
    };
    let mut all = starter.clone();
    let mut meta = json!({});
    if let Some(text) = v["draft"].as_str() {
        let drafted = match playbook::parse(text) {
            Ok(d) => d,
            Err(e) => return json!({"op": "replay", "id": id, "loaded": false, "error": e.to_string()}),
        };
        if drafted.len() != 1 {
            return json!({"op": "replay", "id": id, "loaded": false,
                          "error": format!("a draft holds exactly one playbook, this one holds {}", drafted.len())});
        }
        let d = &drafted[0];
        if starter.iter().any(|p| p.id == d.id) {
            return json!({"op": "replay", "id": id, "loaded": false, "error": "the id is already in the starter pack"});
        }
        meta = json!({"playbook": d.id, "mode": format!("{:?}", d.mode),
                      "verbs": d.verbs().into_iter().collect::<Vec<_>>()});
        all.push(d.clone());
    }
    let flows = pack::flows().unwrap_or_default();
    let planner = Planner::new(all, flows);
    let mut matches: BTreeMap<String, Vec<String>> = BTreeMap::new();
    let mut bad = BTreeSet::new();
    for l in v["lines"].as_array().map(|a| a.as_slice()).unwrap_or(&[]) {
        let lid = l["id"].as_str().unwrap_or("").to_string();
        match event(l) {
            Ok(e) => {
                let ctx = PlanContext { now_ms: e.time_ms, ..PlanContext::default() };
                let m: Vec<String> = planner.matching(&e, &ctx).into_iter().map(String::from).collect();
                matches.insert(lid, m);
            }
            Err(_) => {
                bad.insert(lid);
            }
        }
    }
    let mut out = json!({"op": "replay", "id": id, "loaded": true, "matches": matches,
                         "unbuildable": bad.into_iter().collect::<Vec<_>>()});
    if let (Some(o), Some(m)) = (out.as_object_mut(), meta.as_object()) {
        for (k, x) in m {
            o.insert(k.clone(), x.clone());
        }
    }
    out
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
            Err(e) => json!({"op": "error", "error": e.to_string()}),
            Ok(v) if v["op"] == "info" => {
                let starter: Vec<String> = pack::playbooks().unwrap_or_default().into_iter().map(|p| p.id).collect();
                json!({"op": "info", "verbs": ACTION_VERBS, "checks": CHECKS, "starter": starter})
            }
            Ok(v) => replay(&v),
        };
        writeln!(out, "{reply}").expect("stdout");
    }
}
