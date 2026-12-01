//! java.util.HashMap / HashSet, ported from JDK 27 `HashMap.java` (putVal, resize, treeifyBin,
//! removeNode) so that iteration order is bit-exact. A bin that Java would treeify (8+ nodes at
//! capacity >= 64) panics: tree bins order equal hashes by identity hash, which cannot be
//! reproduced.

pub trait JavaHash {
    fn java_hash_code(&self) -> i32;
}

const DEFAULT_INITIAL_CAPACITY: usize = 16;
const MAXIMUM_CAPACITY: usize = 1 << 30;
const TREEIFY_THRESHOLD: usize = 8;
const MIN_TREEIFY_CAPACITY: usize = 64;
const NIL: u32 = u32::MAX;

struct Node<K, V> {
    hash: i32,
    key: K,
    value: V,
    next: u32,
}

pub struct JavaHashMap<K, V> {
    nodes: Vec<Option<Node<K, V>>>,
    free: Vec<u32>,
    table: Vec<u32>,
    size: usize,
    threshold: usize,
}

/// HashMap.hash: h ^ (h >>> 16).
pub fn spread(h: i32) -> i32 {
    h ^ ((h as u32) >> 16) as i32
}

fn table_size_for(cap: usize) -> usize {
    let n = if cap <= 1 { 0 } else { u32::MAX >> (cap as u32 - 1).leading_zeros() } as usize;
    if n >= MAXIMUM_CAPACITY { MAXIMUM_CAPACITY } else { n + 1 }
}

impl<K: JavaHash + Eq, V> Default for JavaHashMap<K, V> {
    fn default() -> Self {
        Self::new()
    }
}

impl<K: JavaHash + Eq, V> JavaHashMap<K, V> {
    /// `new HashMap<>()`, `Maps.newHashMap()`, `new HashSet<>()`, `Sets.newHashSet()`.
    pub fn new() -> Self {
        JavaHashMap { nodes: Vec::new(), free: Vec::new(), table: Vec::new(), size: 0, threshold: 0 }
    }

    /// `new HashMap<>(initialCapacity)` (load factor 0.75).
    pub fn with_capacity(initial: usize) -> Self {
        let mut m = Self::new();
        m.threshold = table_size_for(initial);
        m
    }

    pub fn len(&self) -> usize {
        self.size
    }

    pub fn is_empty(&self) -> bool {
        self.size == 0
    }

    pub fn capacity(&self) -> usize {
        self.table.len()
    }

    fn node(&self, i: u32) -> &Node<K, V> {
        self.nodes[i as usize].as_ref().unwrap()
    }

    fn node_mut(&mut self, i: u32) -> &mut Node<K, V> {
        self.nodes[i as usize].as_mut().unwrap()
    }

    fn new_node(&mut self, hash: i32, key: K, value: V) -> u32 {
        let n = Node { hash, key, value, next: NIL };
        if let Some(i) = self.free.pop() {
            self.nodes[i as usize] = Some(n);
            i
        } else {
            self.nodes.push(Some(n));
            (self.nodes.len() - 1) as u32
        }
    }

    /// `put`: the previous value if the key was present (its node keeps its place).
    pub fn insert(&mut self, key: K, value: V) -> Option<V> {
        let hash = spread(key.java_hash_code());
        if self.table.is_empty() {
            self.resize();
        }
        let n = self.table.len();
        let i = (n - 1) & hash as u32 as usize;
        let p = self.table[i];
        if p == NIL {
            let nn = self.new_node(hash, key, value);
            self.table[i] = nn;
        } else {
            let mut p = p;
            let mut bin_count = 0usize;
            loop {
                if self.node(p).hash == hash && self.node(p).key == key {
                    return Some(std::mem::replace(&mut self.node_mut(p).value, value));
                }
                let e = self.node(p).next;
                if e == NIL {
                    let nn = self.new_node(hash, key, value);
                    self.node_mut(p).next = nn;
                    // Java checks binCount against the node before the new one: bin of 9 = 8 + new.
                    if bin_count >= TREEIFY_THRESHOLD - 1 {
                        self.treeify_bin();
                    }
                    break;
                }
                p = e;
                bin_count += 1;
            }
        }
        self.size += 1;
        if self.size > self.threshold {
            self.resize();
        }
        None
    }

    fn treeify_bin(&mut self) {
        if self.table.len() < MIN_TREEIFY_CAPACITY {
            self.resize();
        } else {
            panic!("JavaHashMap: a bin would treeify; tree-bin order is not reproducible");
        }
    }

    fn resize(&mut self) {
        let old_cap = self.table.len();
        let old_thr = self.threshold;
        let (new_cap, mut new_thr);
        if old_cap > 0 {
            assert!(old_cap < MAXIMUM_CAPACITY);
            new_cap = old_cap << 1;
            new_thr = if new_cap < MAXIMUM_CAPACITY && old_cap >= DEFAULT_INITIAL_CAPACITY { old_thr << 1 } else { 0 };
        } else if old_thr > 0 {
            new_cap = old_thr;
            new_thr = 0;
        } else {
            new_cap = DEFAULT_INITIAL_CAPACITY;
            new_thr = (0.75f32 * DEFAULT_INITIAL_CAPACITY as f32) as usize;
        }
        if new_thr == 0 {
            let ft = new_cap as f32 * 0.75f32;
            new_thr = if new_cap < MAXIMUM_CAPACITY && ft < MAXIMUM_CAPACITY as f32 { ft as usize } else { i32::MAX as usize };
        }
        self.threshold = new_thr;
        let old = std::mem::replace(&mut self.table, vec![NIL; new_cap]);
        for (j, &head) in old.iter().enumerate() {
            if head == NIL {
                continue;
            }
            if self.node(head).next == NIL {
                let idx = self.node(head).hash as u32 as usize & (new_cap - 1);
                self.table[idx] = head;
                continue;
            }
            let (mut lo_head, mut lo_tail, mut hi_head, mut hi_tail) = (NIL, NIL, NIL, NIL);
            let mut e = head;
            while e != NIL {
                let next = self.node(e).next;
                if self.node(e).hash as u32 as usize & old_cap == 0 {
                    if lo_tail == NIL { lo_head = e } else { self.node_mut(lo_tail).next = e }
                    lo_tail = e;
                } else {
                    if hi_tail == NIL { hi_head = e } else { self.node_mut(hi_tail).next = e }
                    hi_tail = e;
                }
                e = next;
            }
            if lo_tail != NIL {
                self.node_mut(lo_tail).next = NIL;
                self.table[j] = lo_head;
            }
            if hi_tail != NIL {
                self.node_mut(hi_tail).next = NIL;
                self.table[j + old_cap] = hi_head;
            }
        }
    }

    pub fn get(&self, key: &K) -> Option<&V> {
        if self.table.is_empty() {
            return None;
        }
        let hash = spread(key.java_hash_code());
        let mut e = self.table[(self.table.len() - 1) & hash as u32 as usize];
        while e != NIL {
            let n = self.node(e);
            if n.hash == hash && n.key == *key {
                return Some(&n.value);
            }
            e = n.next;
        }
        None
    }

    pub fn contains_key(&self, key: &K) -> bool {
        self.get(key).is_some()
    }

    /// `remove`.
    pub fn remove(&mut self, key: &K) -> Option<V> {
        if self.table.is_empty() {
            return None;
        }
        let hash = spread(key.java_hash_code());
        let index = (self.table.len() - 1) & hash as u32 as usize;
        let mut prev = NIL;
        let mut e = self.table[index];
        while e != NIL {
            if self.node(e).hash == hash && self.node(e).key == *key {
                let next = self.node(e).next;
                if prev == NIL { self.table[index] = next } else { self.node_mut(prev).next = next }
                self.size -= 1;
                let n = self.nodes[e as usize].take().unwrap();
                self.free.push(e);
                return Some(n.value);
            }
            prev = e;
            e = self.node(e).next;
        }
        None
    }

    /// Iteration in Java's order: by bin, then along each bin's list.
    pub fn iter(&self) -> impl Iterator<Item = (&K, &V)> + '_ {
        self.table.iter().flat_map(move |&head| {
            let mut e = head;
            std::iter::from_fn(move || {
                if e == NIL {
                    return None;
                }
                let n = self.node(e);
                e = n.next;
                Some((&n.key, &n.value))
            })
        })
    }

    pub fn keys(&self) -> impl Iterator<Item = &K> + '_ {
        self.iter().map(|(k, _)| k)
    }
}

/// java.util.HashSet: a HashMap with a dummy value.
pub struct JavaHashSet<K>(JavaHashMap<K, ()>);

impl<K: JavaHash + Eq> Default for JavaHashSet<K> {
    fn default() -> Self {
        Self::new()
    }
}

impl<K: JavaHash + Eq> JavaHashSet<K> {
    pub fn new() -> Self {
        JavaHashSet(JavaHashMap::new())
    }
    /// `add`: true if it was not present.
    pub fn insert(&mut self, k: K) -> bool {
        self.0.insert(k, ()).is_none()
    }
    pub fn remove(&mut self, k: &K) -> bool {
        self.0.remove(k).is_some()
    }
    pub fn contains(&self, k: &K) -> bool {
        self.0.contains_key(k)
    }
    pub fn len(&self) -> usize {
        self.0.len()
    }
    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }
    pub fn iter(&self) -> impl Iterator<Item = &K> + '_ {
        self.0.keys()
    }
}
