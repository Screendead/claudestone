//! Replays every case in oracle/regressions/ (written by scripts.converge's `bank`) and
//! compares the simulator's trace, every cell of every tick, with the server's trace stored
//! beside the case.

use serde_json::Value;
use std::fs;
use std::path::Path;

#[test]
fn banked_cases_match_the_server() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../oracle/regressions");
    let mut files: Vec<_> = fs::read_dir(&root)
        .expect("oracle/regressions")
        .flat_map(|d| fs::read_dir(d.unwrap().path()).into_iter().flatten())
        .map(|f| f.unwrap().path())
        .filter(|p| p.extension().is_some_and(|e| e == "json"))
        .collect();
    files.sort();
    assert!(!files.is_empty(), "no banked cases in {}", root.display());
    let mut failed = Vec::new();
    let mut cases = 0;
    for path in &files {
        let file: Value = serde_json::from_str(&fs::read_to_string(path).unwrap()).unwrap();
        // One banked case, or a set of them with a name each.
        let entries = match file {
            Value::Array(entries) => entries,
            one => vec![one],
        };
        for held in &entries {
        let mut case = held["case"].clone();
        case["commands"] = held["commands"].clone();
        let name = format!("{} {}", path.strip_prefix(&root).unwrap().display(), held["name"].as_str().unwrap_or(""));
        cases += 1;
        match redsim::case::run(&case) {
            Err(block) => failed.push(format!("{name}: {block} is not ported")),
            Ok(trace) => {
                if trace["first"] != held["server"]["first"] {
                    let i = (0..).find(|&i| trace["first"][i] != held["server"]["first"][i]).unwrap();
                    failed.push(format!("{name}: frame 0, cell {i}: {} for the server's {}", trace["first"][i], held["server"]["first"][i]));
                } else if trace["changes"] != held["server"]["changes"] {
                    let i = (0..).find(|&i| trace["changes"][i] != held["server"]["changes"][i]).unwrap();
                    failed.push(format!("{name}: change {i} [tick, cell, value]: {} for the server's {}", trace["changes"][i], held["server"]["changes"][i]));
                }
            }
        }
        }
    }
    assert!(failed.is_empty(), "{} of {} banked cases differ:\n{}", failed.len(), cases, failed.join("\n"));
}
