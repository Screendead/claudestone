//! The simulator as the differential harness's subject: a case as one line of JSON on stdin,
//! its trace as one line on stdout ({"first", "changes"}), or {"unsupported": block} or
//! {"panic": message}. It runs until stdin closes.

use std::io::{BufRead, Write};
use std::panic;

fn main() {
    panic::set_hook(Box::new(|_| {}));
    let stdin = std::io::stdin();
    let mut out = std::io::stdout().lock();
    for line in stdin.lock().lines() {
        let line = line.expect("stdin");
        if line.trim().is_empty() {
            continue;
        }
        let reply = panic::catch_unwind(|| {
            let case: serde_json::Value = serde_json::from_str(&line).expect("a case as JSON");
            match redsim::case::run(&case) {
                Ok(trace) => trace,
                Err(block) => serde_json::json!({ "unsupported": block }),
            }
        })
        .unwrap_or_else(|e| {
            let message = e.downcast_ref::<String>().cloned().or_else(|| e.downcast_ref::<&str>().map(|s| s.to_string())).unwrap_or_default();
            serde_json::json!({ "panic": message })
        });
        writeln!(out, "{reply}").expect("stdout");
        out.flush().expect("stdout");
    }
}
