//! Kora's explain prompt and answer check (`kora::explain`) as a stdin filter,
//! so the lab exercises the real code and not a copy of it. One JSON object per
//! line in and out. Nothing here calls a model or the network.
//!
//! In:  {"op": "prompt" | "finish", "id": "...", "title": "...",
//!       "machines": ["DV-91"], "failing": "media_drive" | null,
//!       "affected": ["jellyfin"], "lines": ["..."],
//!       "known": [{"kind": "device" | "user", "names": ["tv-box", "DV-91"]}],
//!       "raw": "<model reply, finish only>"}
//! Out: {"op": "prompt", "id": "...", "ok": true, "system": "...", "user": "...", "swapped": 3}
//!      {"op": "finish", "id": "...", "ok": true, "text": "What: ... Likely cause: ... Check: ..."}
//!      {"op": "finish", "id": "...", "ok": false, "reject": "answer not in the fixed format", "class": "format"}
//!      {"op": ..., "ok": false, "refused": "..."}  (nothing would be sent)

use std::io::{BufRead, Write};

use kora::explain::{Input, Kind, Known, Refused, prepare};
use serde_json::{Value, json};

fn strings(v: &Value) -> Vec<String> {
    v.as_array()
        .map(|a| {
            a.iter()
                .filter_map(|x| x.as_str().map(str::to_string))
                .collect()
        })
        .unwrap_or_default()
}

fn input(v: &Value) -> Result<Input, String> {
    let mut known = Vec::new();
    for k in v["known"].as_array().map(|a| a.as_slice()).unwrap_or(&[]) {
        let kind = match k["kind"].as_str() {
            Some("device") => Kind::Device,
            Some("user") => Kind::User,
            _ => return Err("unknown kind".into()),
        };
        let names = strings(&k["names"]);
        let refs: Vec<&str> = names.iter().map(String::as_str).collect();
        known.push(Known::new(kind, &refs));
    }
    Ok(Input {
        title: v["title"].as_str().ok_or("no title")?.to_string(),
        lines: strings(&v["lines"]),
        known,
        machines: strings(&v["machines"]),
        failing: v["failing"].as_str().map(str::to_string),
        affected: strings(&v["affected"]),
    })
}

fn handle(v: &Value) -> Value {
    let id = v["id"].clone();
    let op = v["op"].as_str().unwrap_or("").to_string();
    let inp = match input(v) {
        Ok(i) => i,
        Err(e) => return json!({"op": op, "id": id, "ok": false, "refused": e}),
    };
    let prepared = match prepare(&inp) {
        Ok(p) => p,
        Err(Refused::Leak(w)) => {
            return json!({"op": op, "id": id, "ok": false, "refused": format!("leak check: {w}")});
        }
        Err(Refused::Empty) => {
            return json!({"op": op, "id": id, "ok": false, "refused": "nothing to explain"});
        }
    };
    match op.as_str() {
        "prompt" => json!({"op": op, "id": id, "ok": true,
            "system": prepared.prompt.system, "user": prepared.prompt.user,
            "swapped": prepared.swapped()}),
        "finish" => match prepared.finish(v["raw"].as_str().unwrap_or("")) {
            Ok(text) => json!({"op": op, "id": id, "ok": true, "text": text}),
            Err(r) => json!({"op": op, "id": id, "ok": false, "reject": r.as_str(), "class": r.class()}),
        },
        _ => json!({"op": op, "id": id, "ok": false, "refused": "unknown op"}),
    }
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
            Ok(v) => handle(&v),
            Err(e) => json!({"op": "error", "ok": false, "refused": e.to_string()}),
        };
        writeln!(out, "{reply}").expect("stdout");
    }
}
