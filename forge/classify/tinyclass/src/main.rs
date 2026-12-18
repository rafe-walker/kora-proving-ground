//! tinyclass train DATA MODEL      learn from `label<TAB>source<TAB>message` rows
//! tinyclass eval MODEL DATA       print one JSON line: accuracy, per class, confusions
use std::collections::BTreeMap;
use std::fs;

use tinyclass::{parse_rows, Model};

fn main() {
    let a: Vec<String> = std::env::args().collect();
    let r = match a.get(1).map(String::as_str) {
        Some("train") if a.len() == 4 => train(&a[2], &a[3]),
        Some("eval") if a.len() == 4 => eval(&a[2], &a[3]),
        _ => Err("usage: tinyclass train DATA MODEL | tinyclass eval MODEL DATA".to_string()),
    };
    if let Err(e) = r {
        eprintln!("tinyclass: {e}");
        std::process::exit(2);
    }
}

fn train(data: &str, model: &str) -> Result<(), String> {
    let rows = parse_rows(&fs::read_to_string(data).map_err(|e| e.to_string())?)?;
    if rows.is_empty() {
        return Err("no training rows".into());
    }
    let m = Model::train(&rows);
    fs::write(model, m.to_tsv()).map_err(|e| e.to_string())?;
    println!("trained on {} rows, {} classes", rows.len(), m.lines.len());
    Ok(())
}

fn eval(model: &str, data: &str) -> Result<(), String> {
    let m = Model::from_tsv(&fs::read_to_string(model).map_err(|e| e.to_string())?)?;
    let rows = parse_rows(&fs::read_to_string(data).map_err(|e| e.to_string())?)?;
    let mut per: BTreeMap<String, (u64, u64)> = BTreeMap::new();
    let mut conf: BTreeMap<String, u64> = BTreeMap::new();
    let (mut ok, mut n) = (0u64, 0u64);
    for (label, source, message) in &rows {
        let guess = m.classify(source, message).map(|x| x.0).unwrap_or_default();
        let e = per.entry(label.clone()).or_insert((0, 0));
        e.1 += 1;
        n += 1;
        if &guess == label {
            e.0 += 1;
            ok += 1;
        } else {
            *conf.entry(format!("{label}>{guess}")).or_insert(0) += 1;
        }
    }
    let per_s: Vec<String> = per.iter().map(|(k, (a, b))| format!("\"{k}\":[{a},{b}]")).collect();
    let conf_s: Vec<String> = conf.iter().map(|(k, v)| format!("\"{k}\":{v}")).collect();
    println!("{{\"n\":{n},\"correct\":{ok},\"per_class\":{{{}}},\"confusions\":{{{}}}}}", per_s.join(","), conf_s.join(","));
    Ok(())
}
