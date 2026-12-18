//! Multinomial naive Bayes over word tokens, std only.
//!
//! Training data and the model are plain TSV so a person can read them:
//!   data:   `label<TAB>source<TAB>message`
//!   model:  `C<TAB>class<TAB>lines`  and  `W<TAB>class<TAB>word<TAB>count`

use std::collections::{BTreeMap, BTreeSet};

/// Lowercase words of at least 3 letters (digits and punctuation split words and
/// are dropped), plus the source as a word of its own, `src:<source>`.
pub fn tokens(source: &str, message: &str) -> Vec<String> {
    let mut out = vec![format!("src:{}", source.trim().to_lowercase())];
    let mut cur = String::new();
    for ch in message.chars().chain(std::iter::once(' ')) {
        if ch.is_alphabetic() {
            cur.extend(ch.to_lowercase());
        } else {
            if cur.chars().count() >= 3 {
                out.push(std::mem::take(&mut cur));
            }
            cur.clear();
        }
    }
    out
}

#[derive(Debug, Default, Clone, PartialEq)]
pub struct Model {
    pub lines: BTreeMap<String, u64>,
    pub words: BTreeMap<String, BTreeMap<String, u64>>,
}

impl Model {
    pub fn train(rows: &[(String, String, String)]) -> Model {
        let mut m = Model::default();
        for (label, source, message) in rows {
            *m.lines.entry(label.clone()).or_insert(0) += 1;
            let w = m.words.entry(label.clone()).or_default();
            for t in tokens(source, message) {
                *w.entry(t).or_insert(0) += 1;
            }
        }
        m
    }

    fn vocab(&self) -> usize {
        let mut s: BTreeSet<&str> = BTreeSet::new();
        for w in self.words.values() {
            s.extend(w.keys().map(String::as_str));
        }
        s.len().max(1)
    }

    /// The best class and its log score for each class (ties go to the class that sorts first).
    pub fn classify(&self, source: &str, message: &str) -> Option<(String, Vec<(String, f64)>)> {
        let total: u64 = self.lines.values().sum();
        if total == 0 {
            return None;
        }
        let v = self.vocab() as f64;
        let toks = tokens(source, message);
        let mut scores = Vec::new();
        for (class, n) in &self.lines {
            let w = &self.words[class];
            let denom = w.values().sum::<u64>() as f64 + v;
            let mut s = (*n as f64 / total as f64).ln();
            for t in &toks {
                s += ((*w.get(t).unwrap_or(&0) as f64 + 1.0) / denom).ln();
            }
            scores.push((class.clone(), s));
        }
        let best = scores
            .iter()
            .fold(None::<&(String, f64)>, |b, x| match b {
                Some(y) if y.1 >= x.1 => Some(y),
                _ => Some(x),
            })?
            .0
            .clone();
        Some((best, scores))
    }

    pub fn to_tsv(&self) -> String {
        let mut s = String::new();
        for (c, n) in &self.lines {
            s.push_str(&format!("C\t{c}\t{n}\n"));
        }
        for (c, w) in &self.words {
            for (word, n) in w {
                s.push_str(&format!("W\t{c}\t{word}\t{n}\n"));
            }
        }
        s
    }

    pub fn from_tsv(text: &str) -> Result<Model, String> {
        let mut m = Model::default();
        for (i, line) in text.lines().enumerate() {
            let f: Vec<&str> = line.split('\t').collect();
            match f.as_slice() {
                ["C", c, n] => {
                    m.lines.insert((*c).into(), n.parse().map_err(|_| format!("line {}: bad count", i + 1))?);
                }
                ["W", c, w, n] => {
                    m.words
                        .entry((*c).into())
                        .or_default()
                        .insert((*w).into(), n.parse().map_err(|_| format!("line {}: bad count", i + 1))?);
                }
                [""] => {}
                _ => return Err(format!("line {}: not a model line", i + 1)),
            }
        }
        for c in m.lines.keys() {
            m.words.entry(c.clone()).or_default();
        }
        Ok(m)
    }
}

/// Parse `label<TAB>source<TAB>message` rows; the message may hold tabs.
pub fn parse_rows(text: &str) -> Result<Vec<(String, String, String)>, String> {
    let mut out = Vec::new();
    for (i, line) in text.lines().enumerate() {
        if line.trim().is_empty() {
            continue;
        }
        let mut p = line.splitn(3, '\t');
        match (p.next(), p.next(), p.next()) {
            (Some(l), Some(s), Some(m)) if !l.is_empty() => out.push((l.into(), s.into(), m.into())),
            _ => return Err(format!("line {}: expected label, source, message", i + 1)),
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rows() -> Vec<(String, String, String)> {
        parse_rows(
            "disk\tkmsg\tI/O error on sector 100 of sdb\ndisk\tkmsg\tEXT4-fs error on sdb1\n\
             network\tjournal\tconnection refused to upstream\nnetwork\tjournal\tdns lookup failed upstream\n",
        )
        .unwrap()
    }

    #[test]
    fn tokens_are_words() {
        let t = tokens("Kmsg", "I/O error, sector 123 of sdb1");
        assert_eq!(t, vec!["src:kmsg", "error", "sector", "sdb"]);
    }

    #[test]
    fn learns_and_classifies() {
        let m = Model::train(&rows());
        assert_eq!(m.classify("kmsg", "new error on sdc sector").unwrap().0, "disk");
        assert_eq!(m.classify("journal", "dns failed for upstream").unwrap().0, "network");
    }

    #[test]
    fn model_round_trips() {
        let m = Model::train(&rows());
        assert_eq!(Model::from_tsv(&m.to_tsv()).unwrap(), m);
    }

    #[test]
    fn empty_model_says_nothing() {
        assert!(Model::default().classify("kmsg", "x").is_none());
    }

    #[test]
    fn bad_input_is_an_error() {
        assert!(parse_rows("only-one-field").is_err());
        assert!(Model::from_tsv("W\tx\ty\tnotanumber").is_err());
    }
}
