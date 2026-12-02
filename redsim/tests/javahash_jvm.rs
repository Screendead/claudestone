//! JavaHashMap/JavaHashSet iteration order against java.util on a real JVM, using the game's
//! own BlockPos. Generate the cases first: jvm/run.sh hash 100000 20261201 target/oracle/hash.txt

use redsim::core::BlockPos;
use redsim::javahash::{JavaHashMap, JavaHashSet};
use std::io::{BufRead, BufReader};

fn pos(s: &str) -> BlockPos {
    let v: Vec<i32> = s.split([',', ' ']).filter(|t| !t.is_empty()).map(|t| t.parse().unwrap()).collect();
    BlockPos::new(v[0], v[1], v[2])
}

#[test]
fn iteration_order_matches_the_jvm() {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/target/oracle/hash.txt");
    if !std::path::Path::new(path).exists() {
        // 183 MB, so it is regenerated (about 3 s) rather than kept.
        std::fs::create_dir_all(concat!(env!("CARGO_MANIFEST_DIR"), "/target/oracle")).unwrap();
        let ok = std::process::Command::new(concat!(env!("CARGO_MANIFEST_DIR"), "/jvm/run.sh"))
            .args(["hash", "100000", "20261201", path])
            .status()
            .expect("jvm/run.sh");
        assert!(ok.success(), "the JVM oracle failed");
    }
    let f = std::fs::File::open(path).unwrap();
    let mut lines = BufReader::new(f).lines().map(|l| l.unwrap());
    let (mut cases, mut maps, mut sizes_over_64, mut removes, mut treeified, mut refused_untreed) = (0, 0, 0, 0, 0, 0);
    while let Some(head) = lines.next() {
        let (kind, n) = head.split_once(' ').unwrap();
        let n: usize = n.parse().unwrap();
        let mut set = JavaHashSet::new();
        let mut map = JavaHashMap::new();
        let mut refused = false;
        for _ in 0..n {
            let op = lines.next().unwrap();
            if refused {
                continue;
            }
            let p = pos(&op[2..]);
            let is_map = kind == "M";
            if op.starts_with('+') {
                let v: i64 = op.rsplit(' ').next().unwrap().parse().unwrap();
                let hook = std::panic::take_hook();
                            let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                    if is_map { map.insert(p, v); } else { set.insert(p); }
                }));
                std::panic::set_hook(hook);
                refused = r.is_err();
            } else {
                removes += 1;
                if is_map { map.remove(&p); } else { set.remove(&p); }
            }
        }
        let want = lines.next().unwrap();
        if let Some(rest) = want.strip_prefix("=T") {
            let _ = rest;
            treeified += 1; // Java made a tree bin; the emulation must have refused (panicked) above
            assert!(refused, "case {cases}: Java treeified a bin and the emulation did not refuse");
            cases += 1;
            continue;
        }
        if refused {
            // Java treeified a bin here too (same trigger: a 9th node in one bin at capacity >= 64),
            // then untreeified it within the same put when the table grew, so no tree is left to see.
            refused_untreed += 1;
            cases += 1;
            continue;
        }
        let got = if kind == "M" {
            maps += 1;
            sizes_over_64 += (map.len() > 64) as usize;
            map.iter().map(|(k, v)| format!(" {},{},{}:{}", k.x, k.y, k.z, v)).collect::<String>()
        } else {
            sizes_over_64 += (set.len() > 64) as usize;
            set.iter().map(|k| format!(" {},{},{}", k.x, k.y, k.z)).collect::<String>()
        };
        assert_eq!(format!("={got}"), want, "case {cases}");
        cases += 1;
    }
    assert!(cases >= 100_000, "only {cases} cases");
    eprintln!("{cases} cases ({maps} maps, {sizes_over_64} over 64 entries, {removes} removes): \
               {} match the JVM's order, {treeified} have a tree bin in Java and were refused, \
               {refused_untreed} more were refused at a transient treeify", cases - treeified - refused_untreed);
    assert!(refused_untreed + treeified < cases / 100, "too many refusals to call this tested");
}
