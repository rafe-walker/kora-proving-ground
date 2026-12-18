//! Checks repair sequences against tentacle-act's compiled-in allowlist.
//!
//! In (one JSON object per line):
//!   {"id": "...", "units": ["pg-x.service"], "steps": [{"verb": "restart_unit", "args": ["pg-x.service"]}]}
//! Out:
//!   {"id": "...", "ok": true, "actions": [{"kind": "exec", "argv": ["/usr/bin/systemctl", ...]},
//!                                         {"kind": "wait", "path": "...", "secs": 5},
//!                                         {"kind": "verify", "check": "unit_active", "arg": "..."}]}
//!   {"id": "...", "ok": false, "at": 0, "error": "unit is not on the allowed list"}
//!
//! Every step goes through `tentacle_act::allow::plan`, the same function the
//! root helper uses. Nothing is run here.

use std::io::{BufRead, Write};
use std::path::PathBuf;

use kora_core::Step;
use serde_json::{Value, json};
use tentacle_act::allow::{self, Action, Check};
use tentacle_act::ActConfig;

fn config(units: Vec<String>) -> ActConfig {
    ActConfig {
        device: "DV-13".into(),
        act_enabled: true,
        kora_public_key: [0u8; 32],
        mounts: Vec::new(),
        containers: Vec::new(),
        units,
        nonce_file: PathBuf::from("/dev/null"),
    }
}

fn describe(a: &Action) -> Value {
    match a {
        Action::Exec(argv) => json!({"kind": "exec", "argv": argv}),
        Action::WaitForPath(p, d) => json!({"kind": "wait", "path": p, "secs": d.as_secs()}),
        Action::Verify(c) => {
            let (name, arg) = match c {
                Check::MountPresent(x) => ("mount_present", x),
                Check::MountMissing(x) => ("mount_missing", x),
                Check::UnitActive(x) => ("unit_active", x),
                Check::ContainerRunning(x) => ("container_running", x),
                Check::ContainerStopped(x) => ("container_stopped", x),
                Check::ContainerHealthy(x) => ("container_healthy", x),
            };
            json!({"kind": "verify", "check": name, "arg": arg})
        }
    }
}

fn one(v: &Value) -> Value {
    let id = v["id"].clone();
    let units: Vec<String> = v["units"]
        .as_array()
        .map(|a| a.iter().filter_map(|x| x.as_str().map(String::from)).collect())
        .unwrap_or_default();
    let cfg = config(units);
    let Some(steps) = v["steps"].as_array() else {
        return json!({"id": id, "ok": false, "at": 0, "error": "no steps"});
    };
    if steps.is_empty() || steps.len() > 8 {
        return json!({"id": id, "ok": false, "at": 0, "error": "a sequence has 1 to 8 steps"});
    }
    let mut actions = Vec::new();
    for (i, s) in steps.iter().enumerate() {
        let Some(verb) = s["verb"].as_str() else {
            return json!({"id": id, "ok": false, "at": i, "error": "step has no verb"});
        };
        let args: Vec<String> = s["args"]
            .as_array()
            .map(|a| a.iter().map(|x| x.as_str().unwrap_or("\u{0}bad").to_string()).collect())
            .unwrap_or_default();
        let step = Step { verb: verb.to_string(), args };
        match allow::plan(&step, &cfg) {
            Ok(a) => actions.push(describe(&a)),
            Err(e) => return json!({"id": id, "ok": false, "at": i, "error": e}),
        }
    }
    json!({"id": id, "ok": true, "actions": actions})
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
            Ok(v) => one(&v),
            Err(e) => json!({"id": null, "ok": false, "at": 0, "error": e.to_string()}),
        };
        writeln!(out, "{reply}").expect("stdout");
    }
}
