//! The SNBT the harness and the specs write (TagParser's grammar, without heterogeneous lists),
//! and the text NbtUtils.toPrettyComponent gives back for `data get`.

#[derive(Clone, Debug, PartialEq)]
pub enum Value {
    Byte(i8),
    Short(i16),
    Int(i32),
    Long(i64),
    Float(f32),
    Double(f64),
    Str(String),
    List(Vec<Value>),
    Compound(Vec<(String, Value)>),
    ByteArray(Vec<i8>),
    IntArray(Vec<i32>),
    LongArray(Vec<i64>),
}

impl Value {
    pub fn get(&self, key: &str) -> Option<&Value> {
        match self {
            Value::Compound(kv) => kv.iter().rev().find(|(k, _)| k == key).map(|(_, v)| v),
            _ => None,
        }
    }
    pub fn keys(&self) -> Vec<&str> {
        match self {
            Value::Compound(kv) => kv.iter().map(|(k, _)| k.as_str()).collect(),
            _ => vec![],
        }
    }
    /// A numeric tag as an int (NumericTag.intValue); None for anything else.
    pub fn as_int(&self) -> Option<i32> {
        Some(match *self {
            Value::Byte(v) => v as i32,
            Value::Short(v) => v as i32,
            Value::Int(v) => v,
            Value::Long(v) => v as i32,
            Value::Float(v) => v as i32,
            Value::Double(v) => v as i32,
            _ => return None,
        })
    }
    pub fn as_str(&self) -> Option<&str> {
        match self {
            Value::Str(s) => Some(s),
            _ => None,
        }
    }
    /// CompoundTag.equals: the same keys with equal values, in any order.
    pub fn same(&self, other: &Value) -> bool {
        match (self, other) {
            (Value::Compound(a), Value::Compound(b)) => {
                let ka: std::collections::BTreeMap<_, _> = a.iter().map(|(k, v)| (k, v)).collect();
                let kb: std::collections::BTreeMap<_, _> = b.iter().map(|(k, v)| (k, v)).collect();
                ka.len() == kb.len() && ka.iter().all(|(k, v)| kb.get(k).is_some_and(|w| v.same(w)))
            }
            (Value::List(a), Value::List(b)) => a.len() == b.len() && a.iter().zip(b).all(|(x, y)| x.same(y)),
            _ => self == other,
        }
    }
}

pub fn parse(text: &str) -> Result<Value, String> {
    let mut p = Parser { s: text.as_bytes(), i: 0 };
    let v = p.value()?;
    p.ws();
    if p.i != p.s.len() {
        return Err(format!("trailing text in {text}"));
    }
    Ok(v)
}

struct Parser<'a> {
    s: &'a [u8],
    i: usize,
}

impl Parser<'_> {
    fn ws(&mut self) {
        while self.i < self.s.len() && self.s[self.i].is_ascii_whitespace() {
            self.i += 1;
        }
    }
    fn peek(&mut self) -> Option<u8> {
        self.ws();
        self.s.get(self.i).copied()
    }
    fn expect(&mut self, c: u8) -> Result<(), String> {
        if self.peek() == Some(c) {
            self.i += 1;
            Ok(())
        } else {
            Err(format!("expected '{}' at {}", c as char, self.i))
        }
    }
    fn string(&mut self) -> Result<String, String> {
        let q = self.s[self.i];
        self.i += 1;
        let mut out = String::new();
        loop {
            let c = *self.s.get(self.i).ok_or("unterminated string")?;
            self.i += 1;
            if c == b'\\' {
                let e = *self.s.get(self.i).ok_or("unterminated string")?;
                self.i += 1;
                out.push(e as char);
            } else if c == q {
                return Ok(out);
            } else {
                out.push(c as char);
            }
        }
    }
    fn word(&mut self) -> String {
        let j = self.i;
        while self.i < self.s.len() && (self.s[self.i].is_ascii_alphanumeric() || b"_-.+".contains(&self.s[self.i])) {
            self.i += 1;
        }
        String::from_utf8_lossy(&self.s[j..self.i]).into_owned()
    }
    fn key(&mut self) -> Result<String, String> {
        match self.peek() {
            Some(b'"') | Some(b'\'') => self.string(),
            _ => {
                let w = self.word();
                if w.is_empty() { Err(format!("expected a key at {}", self.i)) } else { Ok(w) }
            }
        }
    }
    fn value(&mut self) -> Result<Value, String> {
        match self.peek().ok_or("unexpected end")? {
            b'{' => {
                self.i += 1;
                let mut kv = Vec::new();
                if self.peek() == Some(b'}') {
                    self.i += 1;
                    return Ok(Value::Compound(kv));
                }
                loop {
                    let k = self.key()?;
                    self.expect(b':')?;
                    kv.push((k, self.value()?));
                    match self.peek() {
                        Some(b',') => self.i += 1,
                        Some(b'}') => {
                            self.i += 1;
                            return Ok(Value::Compound(kv));
                        }
                        _ => return Err(format!("expected ',' or '}}' at {}", self.i)),
                    }
                }
            }
            b'[' => {
                self.i += 1;
                let typed = self.s.len() > self.i + 1 && self.s[self.i + 1] == b';';
                if typed {
                    let t = self.s[self.i];
                    self.i += 2;
                    let mut xs = Vec::new();
                    while self.peek() != Some(b']') {
                        let v = self.value()?.as_int().map(|v| v as i64).ok_or("non-numeric array element")?;
                        xs.push(v);
                        if self.peek() == Some(b',') {
                            self.i += 1;
                        }
                    }
                    self.i += 1;
                    return Ok(match t {
                        b'B' => Value::ByteArray(xs.iter().map(|&v| v as i8).collect()),
                        b'I' => Value::IntArray(xs.iter().map(|&v| v as i32).collect()),
                        b'L' => Value::LongArray(xs),
                        _ => return Err(format!("array type {}", t as char)),
                    });
                }
                let mut xs = Vec::new();
                if self.peek() == Some(b']') {
                    self.i += 1;
                    return Ok(Value::List(xs));
                }
                loop {
                    xs.push(self.value()?);
                    match self.peek() {
                        Some(b',') => self.i += 1,
                        Some(b']') => {
                            self.i += 1;
                            return Ok(Value::List(xs));
                        }
                        _ => return Err(format!("expected ',' or ']' at {}", self.i)),
                    }
                }
            }
            b'"' | b'\'' => Ok(Value::Str(self.string()?)),
            _ => {
                let w = self.word();
                if w.is_empty() {
                    return Err(format!("unexpected text at {}", self.i));
                }
                Ok(number(&w).unwrap_or(Value::Str(w)))
            }
        }
    }
}

fn number(w: &str) -> Option<Value> {
    match w {
        "true" => return Some(Value::Byte(1)),
        "false" => return Some(Value::Byte(0)),
        _ => {}
    }
    let (body, suffix) = match w.as_bytes().last()?.to_ascii_lowercase() {
        c @ (b'b' | b's' | b'l' | b'f' | b'd') => (&w[..w.len() - 1], Some(c)),
        _ => (w, None),
    };
    match suffix {
        Some(b'b') => body.parse().ok().map(Value::Byte),
        Some(b's') => body.parse().ok().map(Value::Short),
        Some(b'l') => body.parse().ok().map(Value::Long),
        Some(b'f') => body.parse().ok().map(Value::Float),
        Some(b'd') => body.parse().ok().map(Value::Double),
        _ if body.contains('.') || body.contains('e') || body.contains('E') => body.parse().ok().map(Value::Double),
        _ => body.parse().ok().map(Value::Int),
    }
}

fn key(k: &str) -> String {
    if !k.is_empty() && k.bytes().all(|c| c.is_ascii_alphanumeric() || b"_-.+".contains(&c)) {
        k.to_string()
    } else {
        format!("\"{}\"", k.replace('\\', "\\\\").replace('"', "\\\""))
    }
}

/// SNBT for a value, in the order given; the harness reads it back with its own parser.
pub fn to_snbt(v: &Value) -> String {
    match v {
        Value::Byte(x) => format!("{x}b"),
        Value::Short(x) => format!("{x}s"),
        Value::Int(x) => format!("{x}"),
        Value::Long(x) => format!("{x}L"),
        Value::Float(x) => format!("{x}f"),
        Value::Double(x) => format!("{x}d"),
        Value::Str(s) => format!("\"{}\"", s.replace('\\', "\\\\").replace('"', "\\\"")),
        Value::List(xs) => format!("[{}]", xs.iter().map(to_snbt).collect::<Vec<_>>().join(", ")),
        Value::Compound(kv) => format!("{{{}}}", kv.iter().map(|(k, x)| format!("{}: {}", key(k), to_snbt(x))).collect::<Vec<_>>().join(", ")),
        Value::ByteArray(xs) => format!("[B; {}]", xs.iter().map(|x| format!("{x}B")).collect::<Vec<_>>().join(", ")),
        Value::IntArray(xs) => format!("[I; {}]", xs.iter().map(|x| x.to_string()).collect::<Vec<_>>().join(", ")),
        Value::LongArray(xs) => format!("[L; {}]", xs.iter().map(|x| format!("{x}L")).collect::<Vec<_>>().join(", ")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn parses_items() {
        let v = parse(r#"{Items:[{Slot:0b,id:"minecraft:redstone",count:64},{Slot:3b,id:'stone'}],TransferCooldown:-1,disabled_slots:[I;1,2]}"#).unwrap();
        let items = match v.get("Items").unwrap() {
            Value::List(xs) => xs.clone(),
            _ => panic!(),
        };
        assert_eq!(items.len(), 2);
        assert_eq!(items[0].get("Slot"), Some(&Value::Byte(0)));
        assert_eq!(items[1].get("id").and_then(Value::as_str), Some("stone"));
        assert_eq!(v.get("TransferCooldown"), Some(&Value::Int(-1)));
        assert_eq!(v.get("disabled_slots"), Some(&Value::IntArray(vec![1, 2])));
    }
}
