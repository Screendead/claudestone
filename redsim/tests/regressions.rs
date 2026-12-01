//! Replays every case in oracle/regressions/ (written by scripts.converge's `bank`) and
//! compares the simulator's trace, every cell of every tick, with the server's trace stored
//! beside the case. A case in oracle/orders/ (`events --write`) holds instead the order of
//! every update as the microscope logged it on a server, for a difference no frame shows.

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

/// The lines `scripts.converge events` compares: those at a position in the case's box grown by
/// one, without the simulator's own notes and without a scheduled tick's sub-tick counter.
fn compared(lines: &Value, lo: &[i64], hi: &[i64]) -> Vec<String> {
    let mut out = Vec::new();
    for line in lines.as_array().unwrap() {
        let word: Vec<&str> = line.as_str().unwrap().split(' ').collect();
        if word[0] == "#" || !(0..3).all(|a| (lo[a]..=hi[a]).contains(&word[a + 1].parse::<i64>().unwrap())) {
            continue;
        }
        out.push(if word[0] == "P" { word[..word.len() - 1].join(" ") } else { word.join(" ") });
    }
    out
}

#[test]
fn banked_update_orders_match_the_server() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../oracle/orders");
    let mut files: Vec<_> = fs::read_dir(&root).expect("oracle/orders").map(|f| f.unwrap().path()).collect();
    files.sort();
    assert!(!files.is_empty(), "no banked orders in {}", root.display());
    for path in &files {
        let held: Value = serde_json::from_str(&fs::read_to_string(path).unwrap()).unwrap();
        let mut case = held["case"].clone();
        case["commands"] = held["commands"].clone();
        case["journal"] = Value::Bool(true);
        let int = |v: &Value| v.as_i64().unwrap();
        let lo: Vec<i64> = (0..3).map(|a| int(&case["origin"][a]) + int(&case["box"][0][a]) - 1).collect();
        let hi: Vec<i64> = (0..3).map(|a| int(&case["origin"][a]) + int(&case["box"][1][a]) + 1).collect();
        let trace = redsim::case::run(&case).unwrap();
        let (mine, theirs) = (trace["journal"].as_array().unwrap(), held["events"].as_array().unwrap());
        assert_eq!(mine.len(), theirs.len(), "{}", path.display());
        for (a, b) in mine.iter().zip(theirs) {
            let ours = compared(&a[1], &lo, &hi);
            let server: Vec<String> = b[1].as_array().unwrap().iter().map(|l| l.as_str().unwrap().to_string()).collect();
            if let Some(i) = (0..ours.len().max(server.len())).find(|&i| ours.get(i) != server.get(i)) {
                panic!("{}: tick {}, event {i}: {:?} for the server's {:?}", path.display(), b[0], ours.get(i), server.get(i));
            }
        }
    }
}
