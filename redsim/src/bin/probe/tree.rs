//! probe's tree walk (`--walk tree`) and support legality (`--support`); the semantics are in
//! docs/research/door_compose.md, "The refill tree walk".
//!
//! A draw's holes start pending. The walk runs the build from the start, one step at a time (a
//! step is the input's setblock, if this step drives it, then one tick, then the doorway check
//! if the step has a row), saving the whole Level before each step. A step that reads or writes
//! a pending hole is undone, and the walk branches on the first pending hole it touched: one
//! child per letter in index order, each resuming from that saved Level with the letter placed.
//! A verdict reached with holes still pending holds for every completion of them.

use super::{place, Case};
use redsim::commands::{setblock, BlockInput};
use redsim::core::BlockPos;
use redsim::level::{HoleWatch, Level, TouchLog};
use redsim::state::Block;
use std::panic::{catch_unwind, AssertUnwindSafe};

pub type Bits = u128;

fn bit(l: usize) -> Bits {
    1 << l
}

fn all(a: usize) -> Bits {
    if a == 128 { Bits::MAX } else { (1 << a) - 1 }
}

/// Splitmix64 of a candidate's index and verdict, summed over candidates: equal sums for two
/// walks mean (with overwhelming odds) the same verdict for every candidate.
pub fn verdict_hash(idx: u128, code: u64) -> u64 {
    let mut z = (idx as u64) ^ ((idx >> 64) as u64).rotate_left(17) ^ code.wrapping_mul(0xD6E8FEB86659FD93);
    z = z.wrapping_add(0x9E3779B97F4A7C15);
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58476D1CE4E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D049BB133111EB);
    z ^ (z >> 31)
}

pub const PASS: u64 = 1 << 32;
pub const REFUSED: u64 = 2 << 32;

// ---- support legality ------------------------------------------------------------------------

/// The cells `blocks::can_survive` reads for the block at `pos`, and its answer.
fn survive_reads(level: &mut Level, pos: BlockPos, lo: BlockPos, hi: BlockPos) -> (bool, Vec<BlockPos>) {
    let state = level.peek(pos);
    level.touch = Some(Box::new(TouchLog::new(lo, hi, level.game_time)));
    let ok = redsim::blocks::can_survive(level, state, pos);
    let log = level.touch.take().unwrap();
    let mut reads = vec![];
    for y in lo.y..=hi.y {
        for z in lo.z..=hi.z {
            for x in lo.x..=hi.x {
                let p = BlockPos::new(x, y, z);
                if p != pos && log.first(p).is_some() {
                    reads.push(p);
                }
            }
        }
    }
    (ok, reads)
}

/// Pair constraint: the block in hole `dep` survives only on these letters of hole `sup`.
pub struct Pair {
    pub dep: usize,
    pub sup: usize,
    /// Per letter of `dep`: the letters of `sup` it survives with.
    pub ok: Vec<Bits>,
}

/// Which assignments of a draw's holes a player could build: every block whose class has a
/// canSurvive survives where the build puts it, judged by redsim's own canSurvive on the whole
/// placed build. Holes hold letters; every other cell is the original build's.
pub struct Support {
    pub a: usize,
    /// Per hole: the letters allowed by fixed cells (its own survival on them, and theirs on it).
    pub unary: Vec<Bits>,
    pub pairs: Vec<Pair>,
}

/// What the whole build needs, computed once: the box survival reads are logged in, and every
/// fixed cell's survival read set on the original build.
pub struct SupportBase {
    pub built: Level,
    lo: BlockPos,
    hi: BlockPos,
    /// Per build command: the cells its block's survival reads in the original build.
    reads: Vec<Vec<BlockPos>>,
}

impl SupportBase {
    pub fn new(case: &Case, ground: &Level) -> SupportBase {
        let mut built = ground.clone();
        for (p, b, strict, _) in &case.cmds {
            place(&mut built, case.abs(*p), b, *strict);
        }
        let cells: Vec<BlockPos> = case.cmds.iter().map(|c| case.abs(c.0)).collect();
        let lo = BlockPos::new(cells.iter().map(|c| c.x).min().unwrap() - 2, cells.iter().map(|c| c.y).min().unwrap() - 2, cells.iter().map(|c| c.z).min().unwrap() - 2);
        let hi = BlockPos::new(cells.iter().map(|c| c.x).max().unwrap() + 2, cells.iter().map(|c| c.y).max().unwrap() + 2, cells.iter().map(|c| c.z).max().unwrap() + 2);
        let mut reads = vec![];
        for (i, p) in cells.iter().enumerate() {
            let (ok, r) = survive_reads(&mut built.clone(), *p, lo, hi);
            assert!(ok, "the original build is not legal: {} at {:?} does not survive", case.cmds[i].3, case.cmds[i].0);
            reads.push(r);
        }
        SupportBase { built, lo, hi, reads }
    }

    /// The constraints of the draw whose holes are build commands `holes`.
    pub fn draw(&self, case: &Case, holes: &[usize]) -> Support {
        let a = case.alpha.len();
        assert!(a <= 128, "support: at most 128 letters");
        let pos: Vec<BlockPos> = holes.iter().map(|&i| case.abs(case.cmds[i].0)).collect();
        let hole_at = |p: BlockPos| pos.iter().position(|q| *q == p);
        let mut unary = vec![all(a); holes.len()];
        let mut pairs: Vec<Pair> = vec![];
        // Each hole's own letter on its neighbours.
        for (h, &hp) in pos.iter().enumerate() {
            for l in 0..a {
                let mut lvl = self.built.clone();
                place(&mut lvl, hp, &case.alpha[l].1, true);
                let (ok, reads) = survive_reads(&mut lvl.clone(), hp, self.lo, self.hi);
                let on: Vec<usize> = reads.iter().filter_map(|r| hole_at(*r)).collect();
                match on[..] {
                    [] => {
                        if !ok {
                            unary[h] &= !bit(l);
                        }
                    }
                    [j] => {
                        let mut row: Bits = 0;
                        for m in 0..a {
                            let mut l2 = lvl.clone();
                            place(&mut l2, pos[j], &case.alpha[m].1, true);
                            let (ok2, reads2) = survive_reads(&mut l2, hp, self.lo, self.hi);
                            assert_eq!(reads2, reads, "support of {} reads other cells when its support changes", case.alpha[l].0);
                            if ok2 {
                                row |= bit(m);
                            }
                        }
                        let pair = match pairs.iter().position(|p| p.dep == h && p.sup == j) {
                            Some(i) => &mut pairs[i],
                            None => {
                                pairs.push(Pair { dep: h, sup: j, ok: vec![all(a); a] });
                                pairs.last_mut().unwrap()
                            }
                        };
                        pair.ok[l] = row;
                    }
                    _ => panic!("support of {} at {:?} reads two holes", case.alpha[l].0, hp),
                }
            }
        }
        // Fixed blocks resting on a hole.
        for (c, reads) in self.reads.iter().enumerate() {
            if holes.contains(&c) {
                continue;
            }
            let on: Vec<usize> = reads.iter().filter_map(|r| hole_at(*r)).collect();
            match on[..] {
                [] => {}
                [h] => {
                    for l in 0..a {
                        let mut lvl = self.built.clone();
                        place(&mut lvl, pos[h], &case.alpha[l].1, true);
                        let (ok, reads2) = survive_reads(&mut lvl, case.abs(case.cmds[c].0), self.lo, self.hi);
                        assert_eq!(&reads2, reads, "support of {} reads other cells when its support changes", case.cmds[c].3);
                        if !ok {
                            unary[h] &= !bit(l);
                        }
                    }
                }
                _ => panic!("support of {} at {:?} reads two holes", case.cmds[c].3, case.cmds[c].0),
            }
        }
        Support { a, unary, pairs }
    }
}

impl Support {
    /// Letter l in hole h, against the fixed cells and the holes assigned so far.
    pub fn allowed(&self, h: usize, l: usize, assign: &[Option<usize>]) -> bool {
        if self.unary[h] & bit(l) == 0 {
            return false;
        }
        self.pairs.iter().all(|p| {
            if p.dep == h {
                assign[p.sup].is_none_or(|m| p.ok[l] & bit(m) != 0)
            } else if p.sup == h {
                assign[p.dep].is_none_or(|d| p.ok[d] & bit(l) != 0)
            } else {
                true
            }
        })
    }

    pub fn legal(&self, letters: &[usize]) -> bool {
        letters.iter().enumerate().all(|(h, &l)| self.unary[h] & bit(l) != 0) && self.pairs.iter().all(|p| p.ok[letters[p.dep]] & bit(letters[p.sup]) != 0)
    }

    /// Per hole: its letters allowed by the fixed cells and the assigned holes (pending ones only).
    fn domains(&self, pending: u64, assign: &[Option<usize>]) -> Vec<Bits> {
        (0..assign.len())
            .map(|h| {
                if pending >> h & 1 == 0 {
                    return 0;
                }
                let mut d = self.unary[h];
                for p in &self.pairs {
                    if p.dep == h {
                        if let Some(m) = assign[p.sup] {
                            d &= (0..self.a).filter(|&l| p.ok[l] & bit(m) != 0).fold(0, |x, l| x | bit(l));
                        }
                    } else if p.sup == h {
                        if let Some(dl) = assign[p.dep] {
                            d &= p.ok[dl];
                        }
                    }
                }
                d
            })
            .collect()
    }

    /// The pairs between two pending holes.
    fn open_pairs(&self, pending: u64) -> Vec<&Pair> {
        self.pairs.iter().filter(|p| pending >> p.dep & 1 == 1 && pending >> p.sup & 1 == 1).collect()
    }

    /// The legal completions of the pending holes, given the assigned ones.
    pub fn count(&self, pending: u64, assign: &[Option<usize>]) -> u128 {
        let dom = self.domains(pending, assign);
        let open = self.open_pairs(pending);
        let linked: Vec<usize> = (0..assign.len()).filter(|&h| open.iter().any(|p| p.dep == h || p.sup == h)).collect();
        let mut n: u128 = 1;
        for h in 0..assign.len() {
            if pending >> h & 1 == 1 && !linked.contains(&h) {
                n *= dom[h].count_ones() as u128;
            }
        }
        if linked.is_empty() || n == 0 {
            return n;
        }
        // Letters of a linked hole with the same allowed sets towards every open pair partner
        // count alike: enumerate one per class, weighted by its size.
        let classes: Vec<Vec<(usize, u128)>> = linked
            .iter()
            .map(|&h| {
                let mut sig: Vec<(Vec<Bits>, usize, u128)> = vec![];
                for l in (0..self.a).filter(|&l| dom[h] & bit(l) != 0) {
                    let s: Vec<Bits> = open
                        .iter()
                        .map(|p| {
                            if p.dep == h {
                                p.ok[l] & dom[p.sup]
                            } else if p.sup == h {
                                (0..self.a).filter(|&d| dom[p.dep] & bit(d) != 0 && p.ok[d] & bit(l) != 0).fold(0, |x, d| x | bit(d))
                            } else {
                                0
                            }
                        })
                        .collect();
                    match sig.iter_mut().find(|x| x.0 == s) {
                        Some(x) => x.2 += 1,
                        None => sig.push((s, l, 1)),
                    }
                }
                sig.into_iter().map(|(_, l, w)| (l, w)).collect()
            })
            .collect();
        let mut letters = assign.to_vec();
        fn go(s: &Support, open: &[&Pair], linked: &[usize], classes: &[Vec<(usize, u128)>], i: usize, letters: &mut Vec<Option<usize>>) -> u128 {
            if i == linked.len() {
                return 1;
            }
            let h = linked[i];
            let mut n = 0;
            for &(l, w) in &classes[i] {
                let ok = open.iter().all(|p| {
                    if p.dep == h {
                        letters[p.sup].is_none_or(|m| p.ok[l] & bit(m) != 0)
                    } else if p.sup == h {
                        letters[p.dep].is_none_or(|d| p.ok[d] & bit(l) != 0)
                    } else {
                        true
                    }
                });
                if ok {
                    letters[h] = Some(l);
                    n += w * go(s, open, linked, classes, i + 1, letters);
                    letters[h] = None;
                }
            }
            n
        }
        n * go(self, &open, &linked, &classes, 0, &mut letters)
    }

    /// Calls f with every legal completion of the pending holes, in index order.
    pub fn each(&self, pending: u64, assign: &[Option<usize>], f: &mut dyn FnMut(&[usize])) {
        let dom = self.domains(pending, assign);
        let mut letters = assign.to_vec();
        fn go(s: &Support, dom: &[Bits], h: usize, letters: &mut Vec<Option<usize>>, f: &mut dyn FnMut(&[usize])) {
            if h == letters.len() {
                let full: Vec<usize> = letters.iter().map(|l| l.unwrap()).collect();
                if s.legal(&full) {
                    f(&full);
                }
                return;
            }
            if letters[h].is_some() {
                return go(s, dom, h + 1, letters, f);
            }
            for l in (0..s.a).filter(|&l| dom[h] & bit(l) != 0) {
                letters[h] = Some(l);
                go(s, dom, h + 1, letters, f);
            }
            letters[h] = None;
        }
        go(self, &dom, 0, &mut letters, f);
    }

    /// The completion of the pending holes with the most air, as `fewer` reports it: air where the
    /// hole allows it, else the original letter, else the first allowed. None if that is not legal.
    pub fn most_air(&self, pending: u64, assign: &[Option<usize>], air: Option<usize>, original: &[usize]) -> Option<Vec<usize>> {
        let dom = self.domains(pending, assign);
        let full: Vec<usize> = (0..assign.len())
            .map(|h| match assign[h] {
                Some(l) => Some(l),
                None => match air {
                    Some(x) if dom[h] & bit(x) != 0 => Some(x),
                    _ if dom[h] & bit(original[h]) != 0 => Some(original[h]),
                    _ => (0..self.a).find(|&l| dom[h] & bit(l) != 0),
                },
            })
            .collect::<Option<Vec<usize>>>()?;
        self.legal(&full).then_some(full)
    }
}

// ---- the walk --------------------------------------------------------------------------------

#[derive(Clone, Copy)]
enum Verdict {
    Fail(usize),
    Pass,
    Refused,
}

/// A hit as the walk found it: per hole a letter, or None for a pending hole (a wildcard over
/// its allowed letters, with the pair constraints between pending holes).
pub struct Hit {
    pub letters: Vec<Option<usize>>,
    pub count: u128,
}

pub struct Walk<'a> {
    case: &'a Case,
    reference: &'a [Vec<Block>],
    sup: &'a Support,
    holes: Vec<BlockPos>,
    /// Per watched doorway cell: the hole it is, if any.
    watch_hole: Vec<Option<usize>>,
    watch_abs: Vec<BlockPos>,
    input: BlockPos,
    on: BlockInput,
    off: BlockInput,
    steps: usize,
    a: usize,
    pub hash: Option<u64>,
    pub expand: bool,
    pub keep_hits: usize,
    /// Stop before starting a child once this many steps are simulated.
    pub cap: u64,
    /// The letters along the path to continue from (an earlier chunk's `resume`).
    pub resume: Vec<usize>,
    resuming: bool,
    path: Vec<usize>,
    pub stopped: Option<Vec<usize>>,
    pub simulated: u64,
    pub leaves: u64,
    pub branches: u64,
    pub covered: u128,
    pub filtered: u128,
    pub hits: u128,
    pub refused: u128,
    pub fail: Vec<u128>,
    pub hit_list: Vec<Hit>,
    pub hit_patterns: u64,
    /// Full legal hits, for --expand.
    pub expanded: Vec<Vec<usize>>,
}

impl<'a> Walk<'a> {
    pub fn new(case: &'a Case, reference: &'a [Vec<Block>], sup: &'a Support, holes: &[usize]) -> Walk<'a> {
        let hole_abs: Vec<BlockPos> = holes.iter().map(|&i| case.abs(case.cmds[i].0)).collect();
        let watch_abs: Vec<BlockPos> = case.watch.iter().map(|w| case.abs(*w)).collect();
        let watch_hole = watch_abs.iter().map(|w| hole_abs.iter().position(|h| h == w)).collect();
        Walk {
            case,
            reference,
            sup,
            holes: hole_abs,
            watch_hole,
            watch_abs,
            input: case.abs(case.input),
            on: BlockInput::parse("redstone_block").unwrap(),
            off: BlockInput::parse("air").unwrap(),
            steps: case.settle as usize + (case.cycles * 2 * case.half) as usize,
            a: case.alpha.len(),
            hash: None,
            expand: false,
            keep_hits: 200,
            cap: u64::MAX,
            resume: vec![],
            resuming: false,
            path: vec![],
            stopped: None,
            simulated: 0,
            leaves: 0,
            branches: 0,
            covered: 0,
            filtered: 0,
            hits: 0,
            refused: 0,
            fail: vec![0; reference.len() + 1],
            hit_list: vec![],
            hit_patterns: 0,
            expanded: vec![],
        }
    }

    /// The level at the start of step 0: the ground and every build command but the holes'.
    pub fn start(&self, ground: &Level, holes: &[usize]) -> Level {
        let mut level = ground.clone();
        for (i, (p, b, strict, _)) in self.case.cmds.iter().enumerate() {
            if !holes.contains(&i) {
                place(&mut level, self.case.abs(*p), b, *strict);
            }
        }
        level.holes = Some(Box::new(HoleWatch::new(self.holes.clone())));
        level
    }

    pub fn run(&mut self, level: Level) {
        let k = self.holes.len();
        self.resuming = !self.resume.is_empty();
        self.walk(level, 0, &mut vec![None; k]);
    }

    /// Step s: the input's setblock if this step drives it, then one tick.
    fn step(&self, level: &mut Level, s: usize) {
        let settle = self.case.settle as usize;
        let half = self.case.half as usize;
        if s >= settle && (s - settle) % half == 0 {
            let drive = if (s - settle) / half % 2 == 0 { &self.on } else { &self.off };
            setblock(level, self.input, drive, false);
        }
        level.tick();
    }

    fn walk(&mut self, mut level: Level, mut s: usize, assign: &mut Vec<Option<usize>>) {
        let settle = self.case.settle as usize;
        loop {
            let pending = level.holes.as_ref().map_or(0, |h| h.pending());
            if s == self.steps {
                return self.leaf(Verdict::Pass, pending, assign);
            }
            if pending == 0 {
                level.holes = None;
            }
            let snap = (pending != 0).then(|| level.clone());
            let r = catch_unwind(AssertUnwindSafe(|| self.step(&mut level, s)));
            self.simulated += 1;
            if let Some(i) = level.holes.as_ref().and_then(|h| h.first()) {
                return self.branch(snap.unwrap(), s, i, assign);
            }
            if r.is_err() {
                return self.leaf(Verdict::Refused, pending, assign);
            }
            if s >= settle {
                let row = s - settle;
                let mut need = None;
                for (w, cell) in self.watch_abs.iter().enumerate() {
                    match self.watch_hole[w] {
                        Some(h) if pending >> h & 1 == 1 => {
                            need = need.or(Some(h));
                        }
                        _ => {
                            if level.peek(*cell).block() != self.reference[row][w] {
                                return self.leaf(Verdict::Fail(row), pending, assign);
                            }
                        }
                    }
                }
                if let Some(h) = need {
                    return self.branch(snap.unwrap(), s, h, assign);
                }
            }
            s += 1;
        }
    }

    fn branch(&mut self, snap: Level, s: usize, h: usize, assign: &mut Vec<Option<usize>>) {
        self.branches += 1;
        let pending = snap.holes.as_ref().unwrap().pending();
        let rest = (self.a as u128).pow(pending.count_ones() - 1);
        let depth = self.path.len();
        let from = if self.resuming && depth < self.resume.len() { self.resume[depth] } else { 0 };
        if self.resuming && depth + 1 >= self.resume.len() {
            self.resuming = false;
        }
        for l in from..self.a {
            if self.stopped.is_some() {
                return;
            }
            if self.simulated >= self.cap && !self.resuming {
                let mut at = self.path.clone();
                at.push(l);
                self.stopped = Some(at);
                return;
            }
            let resume_child = self.resuming && l == from;
            if !self.sup.allowed(h, l, assign) {
                self.filtered += rest;
                continue;
            }
            let mut child = snap.clone();
            {
                let w = child.holes.as_ref().unwrap();
                w.decide(h);
            }
            assign[h] = Some(l);
            self.path.push(l);
            let placed = catch_unwind(AssertUnwindSafe(|| place(&mut child, self.holes[h], &self.case.alpha[l].1, true)));
            let p = {
                let w = child.holes.as_ref().unwrap();
                assert!(w.first().is_none(), "placing {} touched another hole", self.case.alpha[l].0);
                w.clear();
                w.pending()
            };
            match placed {
                Ok(()) => self.walk(child, s, assign),
                Err(_) => self.leaf(Verdict::Refused, p, assign),
            }
            self.path.pop();
            assign[h] = None;
            if !resume_child {
                self.resuming = false;
            }
        }
    }

    fn leaf(&mut self, v: Verdict, pending: u64, assign: &[Option<usize>]) {
        self.leaves += 1;
        let legal = self.sup.count(pending, assign);
        let total = (self.a as u128).pow(pending.count_ones());
        self.covered += legal;
        self.filtered += total - legal;
        match v {
            Verdict::Fail(r) => self.fail[r] += legal,
            Verdict::Refused => self.refused += legal,
            Verdict::Pass => {
                self.hits += legal;
                if legal > 0 {
                    self.hit_patterns += 1;
                    if self.hit_list.len() < self.keep_hits {
                        self.hit_list.push(Hit { letters: assign.to_vec(), count: legal });
                    }
                }
            }
        }
        if self.hash.is_some() || (self.expand && matches!(v, Verdict::Pass)) {
            let code = match v {
                Verdict::Fail(r) => r as u64,
                Verdict::Pass => PASS,
                Verdict::Refused => REFUSED,
            };
            let a = self.a as u128;
            let mut h = self.hash.unwrap_or(0);
            let mut out = vec![];
            let expand = self.expand && matches!(v, Verdict::Pass);
            self.sup.each(pending, assign, &mut |full| {
                let idx = full.iter().rev().fold(0u128, |x, &l| x * a + l as u128);
                h = h.wrapping_add(verdict_hash(idx, code));
                if expand {
                    out.push(full.to_vec());
                }
            });
            if self.hash.is_some() {
                self.hash = Some(h);
            }
            self.expanded.extend(out);
        }
    }
}

/// --metamorphic: random full candidates, each run once with every hole watched; a hole no step
/// touched up to the verdict (the doorway check counts as touching a watched hole) gets another
/// letter, and the candidate must keep its verdict. (tried, with an untouched hole, mismatches)
pub fn metamorphic(case: &Case, ground: &Level, reference: &[Vec<Block>], k: usize, n: u64, seed: u64) -> (u64, u64, u64, Vec<u64>) {
    let a = case.alpha.len();
    let mut rng = super::Rng(seed ^ 0x6D65_7461);
    let (mut tried, mut untouched, mut bad) = (0, 0, 0);
    // Verdicts of the candidates with an untouched hole: failed in rows 0-9, 10-39, 40 on, passed, refused.
    let mut when = vec![0u64; 5];
    let steps = case.settle as usize + (case.cycles * 2 * case.half) as usize;
    let settle = case.settle as usize;
    let verdict = |sub: &[(usize, usize)]| -> u64 {
        let mut base = ground.clone();
        let from = sub.iter().map(|s| s.0).min().unwrap();
        for (p, b, strict, _) in &case.cmds[..from] {
            place(&mut base, case.abs(*p), b, *strict);
        }
        match catch_unwind(AssertUnwindSafe(|| case.run(base, from, sub, Some(reference)))) {
            Ok(Ok(_)) => PASS,
            Ok(Err(t)) => t as u64,
            Err(_) => REFUSED,
        }
    };
    for i in 0..n {
        let d = super::Draw::new(case, k, i, seed, false);
        // A quarter of the candidates each keep none, a quarter, half and three quarters of the
        // original letters on average, so that verdicts come late as well as early.
        let keep = i % 4;
        let letters: Vec<usize> = (0..k).map(|j| if rng.below(4) < keep { d.original[j] } else { rng.below(a as u64) as usize }).collect();
        let sub: Vec<(usize, usize)> = d.cmd_of.iter().copied().zip(letters.iter().copied()).collect();
        // The watched run: built with the letters, every hole watched from step 0.
        let holes: Vec<BlockPos> = d.cmd_of.iter().map(|&c| case.abs(case.cmds[c].0)).collect();
        let mut level = ground.clone();
        for (c, (p, b, strict, _)) in case.cmds.iter().enumerate() {
            let b = sub.iter().find(|s| s.0 == c).map(|s| &case.alpha[s.1].1).unwrap_or(b);
            place(&mut level, case.abs(*p), b, *strict);
        }
        level.holes = Some(Box::new(HoleWatch::new(holes.clone())));
        let mut first_step = vec![usize::MAX; k];
        let watch_abs: Vec<BlockPos> = case.watch.iter().map(|w| case.abs(*w)).collect();
        let (on, off) = (BlockInput::parse("redstone_block").unwrap(), BlockInput::parse("air").unwrap());
        let mut v = PASS;
        for s in 0..steps {
            let r = catch_unwind(AssertUnwindSafe(|| {
                if s >= settle && (s - settle) % case.half as usize == 0 {
                    let drive = if (s - settle) / case.half as usize % 2 == 0 { &on } else { &off };
                    setblock(&mut level, case.abs(case.input), drive, false);
                }
                level.tick();
            }));
            let w = level.holes.as_ref().unwrap();
            let mut t = w.touched();
            if s >= settle {
                for (j, h) in holes.iter().enumerate() {
                    if watch_abs.contains(h) && w.pending() >> j & 1 == 1 {
                        t |= 1 << j;
                    }
                }
            }
            for j in 0..k {
                if t >> j & 1 == 1 {
                    first_step[j] = first_step[j].min(s);
                    w.decide(j);
                }
            }
            w.clear();
            if r.is_err() {
                v = REFUSED;
                break;
            }
            if s >= settle {
                let row = s - settle;
                let got: Vec<Block> = watch_abs.iter().map(|p| level.peek(*p).block()).collect();
                if got != reference[row] {
                    v = row as u64;
                    break;
                }
            }
            if level.holes.as_ref().unwrap().pending() == 0 {
                // Every hole touched: the rest of the run cannot have an untouched one.
                level.holes = None;
                let rest = catch_unwind(AssertUnwindSafe(|| {
                    let mut lvl = level;
                    for s2 in s + 1..steps {
                        if s2 >= settle && (s2 - settle) % case.half as usize == 0 {
                            let drive = if (s2 - settle) / case.half as usize % 2 == 0 { &on } else { &off };
                            setblock(&mut lvl, case.abs(case.input), drive, false);
                        }
                        lvl.tick();
                        if s2 >= settle {
                            let row = s2 - settle;
                            let got: Vec<Block> = watch_abs.iter().map(|p| lvl.peek(*p).block()).collect();
                            if got != reference[row] {
                                return row as u64;
                            }
                        }
                    }
                    PASS
                }));
                v = rest.unwrap_or(REFUSED);
                break;
            }
        }
        let plain = verdict(&sub);
        assert_eq!(plain, v, "the watched run's verdict differs from the plain run's");
        let verdict_step = match v {
            PASS | REFUSED => steps,
            r => settle + r as usize,
        };
        tried += 1;
        let free: Vec<usize> = (0..k).filter(|&j| first_step[j] > verdict_step || (v == REFUSED && first_step[j] == usize::MAX)).collect();
        if free.is_empty() {
            continue;
        }
        untouched += 1;
        when[match v {
            PASS => 3,
            REFUSED => 4,
            r if r < 10 => 0,
            r if r < 40 => 1,
            _ => 2,
        }] += 1;
        let j = free[rng.below(free.len() as u64) as usize];
        let mut other = rng.below(a as u64 - 1) as usize;
        if other >= letters[j] {
            other += 1;
        }
        let mut sub2 = sub.clone();
        sub2[j].1 = other;
        let v2 = verdict(&sub2);
        if v2 != v {
            bad += 1;
            eprintln!("metamorphic: draw {i} hole {j} {} -> {}: verdict {v} became {v2}", case.alpha[letters[j]].0, case.alpha[other].0);
        }
    }
    (tried, untouched, bad, when)
}

/// Asserts what placing a letter late relies on: a strict setblock of any letter in any slot
/// touches that cell only, and no letter has a block-entity ticker (whose order in the ticker
/// list would follow when it was placed).
pub fn check_late_placement(case: &Case, base: &SupportBase) {
    for (name, b) in &case.alpha {
        let s = b.input.state;
        assert!(!redsim::blocks::has_ticker(s), "letter {name} has a block-entity ticker: the tree walk cannot place it late");
    }
    for &(p, _) in &case.slots {
        let at = case.abs(p);
        for (name, b) in &case.alpha {
            let mut lvl = base.built.clone();
            setblock(&mut lvl, at, &BlockInput::parse("air").unwrap(), true);
            lvl.touch = Some(Box::new(TouchLog::new(base.lo, base.hi, lvl.game_time)));
            place(&mut lvl, at, b, true);
            let log = lvl.touch.take().unwrap();
            for y in base.lo.y..=base.hi.y {
                for z in base.lo.z..=base.hi.z {
                    for x in base.lo.x..=base.hi.x {
                        let q = BlockPos::new(x, y, z);
                        assert!(q == at || log.first(q).is_none(), "placing {name} at {p:?} touched {q:?}");
                    }
                }
            }
        }
    }
}

