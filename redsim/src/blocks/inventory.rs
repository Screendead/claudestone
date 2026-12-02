//! Block entities with inventories and the blocks a comparator reads: their contents (loaded from
//! the NBT `setblock` and `data` give them), AbstractContainerMenu.getRedstoneSignalFromContainer
//! and each block's getAnalogOutputSignal, HopperBlockEntity (ticker, transfers, cooldowns,
//! locking), the dropper's move into a container, the crafter's trigger, and the tickers of
//! furnaces, brewing stands, crafters and jukeboxes where they need no recipe.
//!
//! What needs a recipe, a random number, an entity or a fuel table panics (`unimplemented!`), so
//! SimRig counts the test as not ported: smelting, brewing, crafting a non-empty grid, a dispenser
//! or dropper with more than one filled slot (DispenserBlockEntity.getRandomSlot draws from the
//! level's random), a dropper facing no container (it spits an entity), a hopper that would pick
//! up a dropped item, a composter layer above level 0 from an item whose chance is below one.

use super::kinds;
use crate::core::{BlockPos, Direction};
use crate::items::ITEMS;
use crate::level::Level;
use crate::nbt::Value;
use crate::state::{Block, BlockState};
use crate::ticks::TickPriority;
use std::collections::HashMap;
use std::sync::OnceLock;

pub fn item_id(name: &str) -> Option<u16> {
    static BY_NAME: OnceLock<HashMap<&'static str, u16>> = OnceLock::new();
    let m = BY_NAME.get_or_init(|| ITEMS.iter().enumerate().map(|(i, r)| (r.0, i as u16)).collect());
    m.get(name.trim_start_matches("minecraft:")).copied()
}

pub fn item_name(id: u16) -> &'static str {
    ITEMS[id as usize].0
}

fn tag(id: u16, bit: u8) -> bool {
    ITEMS[id as usize].5 & bit != 0
}

/// An ItemStack with no components: an item and a count. A count at or below zero is empty but
/// keeps its item, as the game's stack object does after a split, so a failed move can restore it.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub struct Stack {
    pub item: u16,
    pub count: i32,
}

impl Stack {
    pub const EMPTY: Stack = Stack { item: 0, count: 0 };
    pub fn is_empty(self) -> bool {
        self.item == 0 || self.count <= 0
    }
    /// ItemStack.getMaxStackSize: an empty stack has no components, so 1.
    pub fn max(self) -> i32 {
        if self.is_empty() { 1 } else { ITEMS[self.item as usize].1 as i32 }
    }
    /// getItem(): air when empty.
    fn kind(self) -> u16 {
        if self.is_empty() { 0 } else { self.item }
    }
    fn same_item(self, other: Stack) -> bool {
        self.kind() == other.kind()
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum InvKind {
    Chest,
    Barrel,
    Shulker,
    /// Dispensers and droppers.
    Dispenser,
    Hopper,
    Furnace,
    Brewing,
    Crafter,
    Pot,
    Bookshelf,
    Jukebox,
    Lectern,
}

impl InvKind {
    pub fn of(b: Block) -> Option<InvKind> {
        let n = b.name();
        Some(match n {
            "chest" | "trapped_chest" => InvKind::Chest,
            "barrel" => InvKind::Barrel,
            "dispenser" | "dropper" => InvKind::Dispenser,
            "hopper" => InvKind::Hopper,
            "furnace" | "blast_furnace" | "smoker" => InvKind::Furnace,
            "brewing_stand" => InvKind::Brewing,
            "crafter" => InvKind::Crafter,
            "decorated_pot" => InvKind::Pot,
            "chiseled_bookshelf" => InvKind::Bookshelf,
            "jukebox" => InvKind::Jukebox,
            "lectern" => InvKind::Lectern,
            _ if n.ends_with("shulker_box") => InvKind::Shulker,
            _ => return None,
        })
    }
    fn size(self) -> usize {
        match self {
            InvKind::Chest | InvKind::Barrel | InvKind::Shulker => 27,
            InvKind::Dispenser | InvKind::Crafter => 9,
            InvKind::Hopper | InvKind::Brewing => 5,
            InvKind::Furnace => 3,
            InvKind::Bookshelf => 6,
            InvKind::Pot | InvKind::Jukebox | InvKind::Lectern => 1,
        }
    }
    /// Container.getMaxStackSize.
    fn max_stack(self) -> i32 {
        match self {
            InvKind::Bookshelf | InvKind::Jukebox | InvKind::Lectern => 1,
            _ => 99,
        }
    }
}

/// A block entity's inventory and the fields of its type that redstone can see.
#[derive(Clone, Debug, PartialEq)]
pub struct Inventory {
    pub kind: InvKind,
    pub items: Vec<Stack>,
    /// Hopper: TransferCooldown and tickedGameTime (not saved).
    pub cooldown: i32,
    pub ticked: i64,
    /// Chiseled bookshelf: last_interacted_slot.
    pub last_slot: i32,
    /// Crafter: disabled_slots as bits, triggered, crafting_ticks_remaining.
    pub disabled: u16,
    pub triggered: i32,
    pub crafting_ticks: i32,
    /// Lectern: Page and the book's page count.
    pub page: i32,
    pub pages: i32,
    /// Furnace lit_time_remaining; brewing stand Fuel and BrewTime.
    pub lit: i32,
    pub fuel: i32,
    pub brew_time: i32,
    /// Brewing stand lastPotionCount (not saved): None until its first tick.
    pub potion_bits: Option<[bool; 3]>,
    /// Jukebox: the song's ticks since it started while one plays.
    pub song: Option<i64>,
    /// Fields loaded and saved back unchanged.
    pub other: Vec<(String, Value)>,
}

impl Inventory {
    pub fn new(kind: InvKind, state: BlockState) -> Inventory {
        Inventory {
            kind,
            items: vec![Stack::EMPTY; kind.size()],
            cooldown: -1,
            ticked: 0,
            last_slot: -1,
            disabled: 0,
            triggered: if kind == InvKind::Crafter && state.get_bool("triggered") { 1 } else { 0 },
            crafting_ticks: 0,
            page: 0,
            pages: 0,
            lit: 0,
            fuel: 0,
            brew_time: 0,
            potion_bits: None,
            song: None,
            other: extra(kind, None).expect("defaults"),
        }
    }
    pub fn is_empty(&self) -> bool {
        self.items.iter().all(|s| s.is_empty())
    }
}

// ---- NBT -------------------------------------------------------------------------------------

/// ItemStack.MAP_CODEC for a stack with no components, refusing what is not proven.
fn stack_of(v: &Value, extra: &[&str]) -> Result<Stack, String> {
    for k in v.keys() {
        if k != "id" && k != "count" && !extra.contains(&k) {
            return Err(format!("item key {k} not modelled"));
        }
    }
    let id = v.get("id").and_then(Value::as_str).ok_or("item without an id")?;
    let item = item_id(id).ok_or_else(|| format!("unknown item {id}"))?;
    let count = match v.get("count") {
        None => 1,
        Some(c) => c.as_int().ok_or("count not a number")?,
    };
    if item == 0 || count < 1 || count > ITEMS[item as usize].1 as i32 {
        return Err(format!("{count} {id}: a count outside 1..max stack is not modelled"));
    }
    Ok(Stack { item, count })
}

fn stack_value(s: Stack, slot: Option<usize>) -> Value {
    let mut kv = Vec::new();
    if let Some(i) = slot {
        kv.push(("Slot".to_string(), Value::Byte(i as u8 as i8)));
    }
    kv.push(("id".to_string(), Value::Str(format!("minecraft:{}", item_name(s.item)))));
    kv.push(("count".to_string(), Value::Int(s.count)));
    Value::Compound(kv)
}

/// ContainerHelper.loadAllItems into an emptied list.
fn load_items(inv: &mut Inventory, v: &Value) -> Result<(), String> {
    inv.items = vec![Stack::EMPTY; inv.kind.size()];
    let Some(list) = v.get("Items") else { return Ok(()) };
    let Value::List(xs) = list else { return Err("Items is not a list".into()) };
    for x in xs {
        let slot = x.get("Slot").map_or(Some(0), Value::as_int).ok_or("Slot not a number")? & 255;
        let s = stack_of(x, &["Slot"])?;
        if (slot as usize) < inv.items.len() {
            inv.items[slot as usize] = s;
        }
    }
    Ok(())
}

fn items_value(inv: &Inventory) -> Value {
    Value::List(inv.items.iter().enumerate().filter(|(_, s)| !s.is_empty()).map(|(i, s)| stack_value(*s, Some(i))).collect())
}

fn int_or(v: &Value, key: &str, default: i32) -> Result<i32, String> {
    match v.get(key) {
        None => Ok(default),
        Some(x) => x.as_int().ok_or_else(|| format!("{key} not a number")),
    }
}

/// BlockEntity.loadWithComponents for an inventory: the keys each type reads. Keys it does not
/// model (a loot table, a lock, a custom name, components) refuse the load.
pub fn load(inv: &mut Inventory, v: &Value) -> Result<(), String> {
    let allowed: &[&str] = match inv.kind {
        InvKind::Chest | InvKind::Barrel | InvKind::Shulker | InvKind::Dispenser => &["Items"],
        InvKind::Hopper => &["Items", "TransferCooldown"],
        InvKind::Furnace => &["Items", "lit_time_remaining", "cooking_time_spent", "cooking_total_time", "lit_total_time", "speed_multiplier", "RecipesUsed"],
        InvKind::Brewing => &["Items", "BrewTime", "total_brew_time", "Fuel", "total_fuel", "speed_multiplier"],
        InvKind::Crafter => &["Items", "crafting_ticks_remaining", "disabled_slots", "triggered"],
        InvKind::Pot => &["item"],
        InvKind::Bookshelf => &["Items", "last_interacted_slot"],
        InvKind::Jukebox => &["RecordItem", "ticks_since_song_started"],
        InvKind::Lectern => &["Book", "Page"],
    };
    let Value::Compound(_) = v else { return Err("block-entity data is not a compound".into()) };
    for k in v.keys() {
        if !allowed.contains(&k) {
            return Err(format!("block-entity key {k} of {:?} not modelled", inv.kind));
        }
    }
    inv.other = extra(inv.kind, Some(v))?;
    match inv.kind {
        InvKind::Chest | InvKind::Barrel | InvKind::Shulker | InvKind::Dispenser => load_items(inv, v)?,
        InvKind::Hopper => {
            load_items(inv, v)?;
            inv.cooldown = int_or(v, "TransferCooldown", -1)?;
        }
        InvKind::Furnace => {
            load_items(inv, v)?;
            inv.lit = int_or(v, "lit_time_remaining", 0)?;
        }
        InvKind::Brewing => {
            load_items(inv, v)?;
            inv.brew_time = int_or(v, "BrewTime", 0)?;
            inv.fuel = int_or(v, "Fuel", 0)?;
        }
        InvKind::Crafter => {
            inv.crafting_ticks = int_or(v, "crafting_ticks_remaining", 0)?;
            load_items(inv, v)?;
            inv.disabled = 0;
            if let Some(d) = v.get("disabled_slots") {
                let Value::IntArray(xs) = d else { return Err("disabled_slots is not an int array".into()) };
                for &i in xs {
                    // CrafterBlockEntity.slotCanBeDisabled: a slot in range that holds nothing.
                    if (0..9).contains(&i) && inv.items[i as usize].is_empty() {
                        inv.disabled |= 1 << i;
                    }
                }
            }
            inv.triggered = int_or(v, "triggered", 0)?;
        }
        InvKind::Pot => {
            inv.items[0] = match v.get("item") {
                None => Stack::EMPTY,
                Some(x) => stack_of(x, &[])?,
            };
        }
        InvKind::Bookshelf => {
            load_items(inv, v)?;
            inv.last_slot = int_or(v, "last_interacted_slot", -1)?;
        }
        InvKind::Jukebox => {
            let new = match v.get("RecordItem") {
                None => Stack::EMPTY,
                Some(x) => stack_of(x, &[])?,
            };
            if !inv.items[0].is_empty() && !new.same_item(inv.items[0]) {
                inv.song = None; // JukeboxSongPlayer.stop; its neighbour update is not modelled
                unimplemented!("a jukebox's disc replaced by data while it holds one");
            }
            inv.items[0] = new;
            if let Some(t) = v.get("ticks_since_song_started") {
                let Value::Long(t) = *t else { return Err("ticks_since_song_started is not a long".into()) };
                let (_, _, _, out, length, _) = ITEMS[new.item as usize];
                if out > 0 && t < length as i64 + 20 {
                    inv.song = Some(t);
                }
            }
        }
        InvKind::Lectern => {
            let book = v.get("Book");
            inv.items[0] = Stack::EMPTY;
            inv.pages = 0;
            if let Some(b) = book {
                inv.items[0] = stack_of(b, &["components"])?;
                inv.pages = page_count(b)?;
                // The book keeps its components; they are saved back as loaded.
                let mut saved = match stack_value(inv.items[0], None) {
                    Value::Compound(kv) => kv,
                    _ => unreachable!(),
                };
                if let Some(c) = b.get("components") {
                    saved.push(("components".into(), c.clone()));
                }
                inv.other.push(("Book".into(), Value::Compound(saved)));
            }
            // Mth.clamp(page, 0, pageCount - 1): -1 with no pages.
            inv.page = int_or(v, "Page", 0)?.max(0).min(inv.pages - 1);
        }
    }
    Ok(())
}

/// The fields a furnace or brewing stand saves that nothing here changes: a new block entity's
/// (`v` None), or as loadAdditional reads them with its defaults. A furnace's cooking timer
/// runs down by itself, so one loaded above 0 is refused.
fn extra(kind: InvKind, v: Option<&Value>) -> Result<Vec<(String, Value)>, String> {
    let int = |k: &str, new: i32, loaded: i32| -> Result<Value, String> {
        Ok(Value::Int(match v {
            None => new,
            Some(v) => int_or(v, k, loaded)?,
        }))
    };
    let speed = match v.and_then(|v| v.get("speed_multiplier")) {
        None => Value::Float(1.0),
        Some(Value::Float(f)) => Value::Float(*f),
        Some(x) => Value::Float(x.as_int().ok_or("speed_multiplier not a number")? as f32),
    };
    Ok(match kind {
        InvKind::Furnace => {
            let timer = int("cooking_time_spent", 0, 0)?;
            if timer != Value::Int(0) {
                unimplemented!("a furnace loaded part-way through cooking");
            }
            let recipes = match v.and_then(|v| v.get("RecipesUsed")) {
                None => Value::Compound(vec![]),
                Some(Value::Compound(kv)) if kv.is_empty() => Value::Compound(vec![]),
                Some(_) => return Err("RecipesUsed not modelled".into()),
            };
            vec![("cooking_time_spent".into(), timer), ("cooking_total_time".into(), int("cooking_total_time", 0, 0)?),
                 ("lit_total_time".into(), int("lit_total_time", 0, 0)?), ("speed_multiplier".into(), speed), ("RecipesUsed".into(), recipes)]
        }
        InvKind::Brewing => vec![("total_brew_time".into(), int("total_brew_time", 0, 400)?), ("total_fuel".into(), int("total_fuel", 0, 20)?),
                                 ("speed_multiplier".into(), speed)],
        _ => vec![],
    })
}

/// WrittenBookContent.getPageCount: written pages, else writable pages, else none.
fn page_count(book: &Value) -> Result<i32, String> {
    let Some(c) = book.get("components") else { return Ok(0) };
    for k in c.keys() {
        if k != "minecraft:written_book_content" && k != "minecraft:writable_book_content" {
            return Err(format!("book component {k} not modelled"));
        }
    }
    for k in ["minecraft:written_book_content", "minecraft:writable_book_content"] {
        if let Some(content) = c.get(k) {
            return match content.get("pages") {
                Some(Value::List(p)) => Ok(p.len() as i32),
                None => Ok(0),
                _ => Err("pages is not a list".into()),
            };
        }
    }
    Ok(0)
}

/// saveWithoutMetadata (saveAdditional) of an inventory.
pub fn save(inv: &Inventory) -> Value {
    let mut kv: Vec<(String, Value)> = Vec::new();
    let mut put = |k: &str, v: Value| kv.push((k.to_string(), v));
    match inv.kind {
        InvKind::Chest | InvKind::Barrel | InvKind::Dispenser => put("Items", items_value(inv)),
        InvKind::Shulker => {
            // ShulkerBoxBlockEntity.saveAdditional: saveAllItems(..., false).
            if !inv.is_empty() {
                put("Items", items_value(inv));
            }
        }
        InvKind::Hopper => {
            put("Items", items_value(inv));
            put("TransferCooldown", Value::Int(inv.cooldown));
        }
        InvKind::Furnace => {
            put("lit_time_remaining", Value::Int(inv.lit));
            put("Items", items_value(inv));
        }
        InvKind::Brewing => {
            put("BrewTime", Value::Int(inv.brew_time));
            put("Items", items_value(inv));
            put("Fuel", Value::Int(inv.fuel));
        }
        InvKind::Crafter => {
            put("crafting_ticks_remaining", Value::Int(inv.crafting_ticks));
            put("Items", items_value(inv));
            put("disabled_slots", Value::IntArray((0..9).filter(|i| inv.disabled >> i & 1 != 0).collect()));
            put("triggered", Value::Int(inv.triggered));
        }
        InvKind::Pot => {
            if !inv.items[0].is_empty() {
                put("item", stack_value(inv.items[0], None));
            }
        }
        InvKind::Bookshelf => {
            put("Items", items_value(inv));
            put("last_interacted_slot", Value::Int(inv.last_slot));
        }
        InvKind::Jukebox => {
            if !inv.items[0].is_empty() {
                put("RecordItem", stack_value(inv.items[0], None));
            }
            if let Some(t) = inv.song {
                put("ticks_since_song_started", Value::Long(t));
            }
        }
        InvKind::Lectern => {
            if !inv.items[0].is_empty() {
                put("Page", Value::Int(inv.page)); // and the Book, in `other`
            }
        }
    }
    kv.extend(inv.other.iter().cloned());
    Value::Compound(kv)
}

// ---- comparator reads ------------------------------------------------------------------------

/// Mth.lerpDiscrete(alpha, 0, 15).
fn lerp_discrete(alpha: f32) -> i32 {
    let x = alpha * 14.0f32;
    let i = x as i32;
    let floor = if x < i as f32 { i - 1 } else { i };
    floor + if alpha > 0.0 { 1 } else { 0 }
}

/// AbstractContainerMenu.getRedstoneSignalFromContainer, the float sum in slot order.
fn signal_from(stacks: &[Stack], container_max: i32) -> i32 {
    let mut total = 0.0f32;
    for s in stacks {
        if !s.is_empty() {
            total += s.count as f32 / container_max.min(s.max()) as f32;
        }
    }
    total /= stacks.len() as f32;
    lerp_discrete(total)
}

fn inv(level: &Level, pos: BlockPos) -> Option<&Inventory> {
    let &id = level.block_entities.get(&pos)?;
    let be = &level.be_arena[id];
    if be.removed { None } else { be.inv.as_deref() }
}

/// getAnalogOutputSignal of every block here.
pub fn analog_output(level: &Level, state: BlockState, pos: BlockPos, d: Direction) -> Option<i32> {
    let n = state.block().name();
    Some(match n {
        "cake" => (7 - state.get_int("bites")) * 2,
        "beehive" | "bee_nest" => state.get_int("honey_level"),
        "respawn_anchor" => (state.get_int("charges") as f32 / 4.0f32 * 15.0f32).floor() as i32,
        "end_portal_frame" => if state.get_bool("eye") { 15 } else { 0 },
        _ if n.contains("copper_golem_statue") => pose_ordinal(state.get("copper_golem_pose").unwrap()) + 1,
        _ if n.ends_with("candle_cake") => 14,
        "lectern" => match inv(level, pos) {
            Some(i) if state.get_bool("has_book") => {
                let progress = if i.pages > 1 { i.page as f32 / (i.pages as f32 - 1.0f32) } else { 1.0 };
                (progress * 14.0f32).floor() as i32 + if i.items[0].is_empty() { 0 } else { 1 }
            }
            _ => 0,
        },
        "jukebox" => inv(level, pos).map_or(0, |i| ITEMS[i.items[0].kind() as usize].3 as i32),
        "chiseled_bookshelf" => inv(level, pos).map_or(0, |i| i.last_slot + 1),
        "crafter" => inv(level, pos).map_or(0, |i| (0..9).filter(|&s| !i.items[s].is_empty() || i.disabled >> s & 1 != 0).count() as i32),
        "chest" | "trapped_chest" => match chest_container(level, pos, state, false) {
            None => 0,
            Some(Cont::Be(a)) => signal_from(&level.be_arena[a].inv.as_ref().unwrap().items, 99),
            Some(Cont::Double(a, b)) => {
                let mut all = level.be_arena[a].inv.as_ref().unwrap().items.clone();
                all.extend(&level.be_arena[b].inv.as_ref().unwrap().items);
                signal_from(&all, 99)
            }
            Some(_) => unreachable!(),
        },
        _ => {
            let _ = d;
            match inv(level, pos) {
                Some(i) => signal_from(&i.items, i.kind.max_stack()),
                None if InvKind::of(state.block()).is_some() => 0,
                None => return None,
            }
        }
    })
}

/// CopperGolemStatueBlock.Pose order.
fn pose_ordinal(p: &str) -> i32 {
    ["standing", "sitting", "running", "star"].iter().position(|&x| x == p).expect("copper golem pose") as i32
}

/// CakeBlock and CandleCakeBlock.updateShape: no solid block below (isSolid), no cake.
pub fn cake_update_shape(state: BlockState, d: Direction, neighbor: BlockState) -> BlockState {
    if d != Direction::Down {
        return state;
    }
    if neighbor.has_dynamic_shape() {
        unimplemented!("a cake on {}, whose shape the tables do not hold", neighbor.block().name());
    }
    if neighbor.is_solid() { state } else { BlockState::AIR }
}

// ---- chests ----------------------------------------------------------------------------------

fn clockwise(d: Direction) -> Direction {
    match d {
        Direction::North => Direction::East,
        Direction::East => Direction::South,
        Direction::South => Direction::West,
        Direction::West => Direction::North,
        v => v,
    }
}

/// ChestBlock.getConnectedDirection.
fn connected(state: BlockState) -> Direction {
    let f = state.get_dir("facing");
    if state.get("type") == Some("left") { clockwise(f) } else { clockwise(clockwise(clockwise(f))) }
}

/// ChestBlock.updateShape (waterlogged chests are refused at load).
pub fn chest_update_shape(state: BlockState, d: Direction, neighbor: BlockState) -> BlockState {
    if neighbor.is(state.block()) && d.step().1 == 0 {
        let nt = neighbor.get("type").unwrap();
        if state.get("type") == Some("single") && nt != "single" && state.get("facing") == neighbor.get("facing") && connected(neighbor) == d.opposite() {
            return state.set("type", if nt == "left" { "right" } else { "left" });
        }
    } else if connected(state) == d {
        return state.set("type", "single");
    }
    state
}

/// ChestBlock.isChestBlockedAt (no cats).
fn chest_blocked(level: &Level, pos: BlockPos) -> bool {
    super::is_redstone_conductor(level, level.get_block_state(pos.above()), pos.above())
}

/// The chest's block entity of the chest's own type (BlockEntityType.getBlockEntity).
fn chest_be(level: &Level, pos: BlockPos, block: Block) -> Option<usize> {
    let &id = level.block_entities.get(&pos)?;
    let be = &level.be_arena[id];
    (!be.removed && be.inv.is_some() && be.state.is(block) && level.get_block_state(pos).is(block)).then_some(id)
}

/// ChestBlock.getContainer: DoubleBlockCombiner.combineWithNeigbour and CHEST_COMBINER.
fn chest_container(level: &Level, pos: BlockPos, state: BlockState, ignore_blocked: bool) -> Option<Cont> {
    let me = chest_be(level, pos, state.block())?;
    if !ignore_blocked && chest_blocked(level, pos) {
        return None;
    }
    let t = state.get("type").unwrap();
    if t == "single" {
        return Some(Cont::Be(me));
    }
    let np = pos.relative(connected(state));
    let ns = level.get_block_state(np);
    if ns.is(state.block()) {
        let nt = ns.get("type").unwrap();
        if nt != "single" && nt != t && ns.get("facing") == state.get("facing") {
            if !ignore_blocked && chest_blocked(level, np) {
                return None;
            }
            if let Some(other) = chest_be(level, np, state.block()) {
                // ChestBlock.getBlockType: RIGHT is FIRST.
                return Some(if t == "right" { Cont::Double(me, other) } else { Cont::Double(other, me) });
            }
        }
    }
    Some(Cont::Be(me))
}

// ---- containers as the hopper sees them --------------------------------------------------------

/// A Container: a block entity, a double chest, or one of the composter's throwaway containers
/// (state, position, its one slot, `changed`).
#[derive(Clone, Copy, Debug)]
pub enum Cont {
    Be(usize),
    Double(usize, usize),
    ComposterIn(BlockState, BlockPos, Stack, bool),
    ComposterOut(BlockState, BlockPos, Stack, bool),
    ComposterEmpty,
}

fn inv_mut(level: &mut Level, be: usize) -> &mut Inventory {
    level.be_arena[be].inv.as_mut().expect("inventory")
}

fn inv_ref(level: &Level, be: usize) -> &Inventory {
    level.be_arena[be].inv.as_ref().expect("inventory")
}

/// BlockEntity.setChanged.
pub fn set_changed_be(level: &mut Level, be: usize) {
    let (pos, state) = (level.be_arena[be].pos, level.be_arena[be].state);
    if !state.is_air() {
        level.update_neighbour_for_output_signal(pos, state.block());
    }
}

impl Cont {
    fn size(&self, level: &Level) -> usize {
        match *self {
            Cont::Be(b) => inv_ref(level, b).items.len(),
            Cont::Double(a, b) => inv_ref(level, a).items.len() + inv_ref(level, b).items.len(),
            Cont::ComposterIn(..) | Cont::ComposterOut(..) => 1,
            Cont::ComposterEmpty => 0,
        }
    }
    /// The slot's owner and index.
    fn locate(&self, level: &Level, slot: usize) -> (usize, usize) {
        match *self {
            Cont::Be(b) => (b, slot),
            Cont::Double(a, b) => {
                let n = inv_ref(level, a).items.len();
                if slot >= n { (b, slot - n) } else { (a, slot) }
            }
            _ => unreachable!(),
        }
    }
    fn get(&self, level: &Level, slot: usize) -> Stack {
        match *self {
            Cont::ComposterIn(_, _, s, _) | Cont::ComposterOut(_, _, s, _) => s,
            Cont::ComposterEmpty => Stack::EMPTY,
            _ => {
                let (b, i) = self.locate(level, slot);
                inv_ref(level, b).items.get(i).copied().unwrap_or(Stack::EMPTY)
            }
        }
    }
    fn kind(&self, level: &Level) -> Option<InvKind> {
        match *self {
            Cont::Be(b) => Some(inv_ref(level, b).kind),
            Cont::Double(..) => Some(InvKind::Chest),
            _ => None,
        }
    }
    fn is_hopper(&self, level: &Level) -> Option<usize> {
        match *self {
            Cont::Be(b) if inv_ref(level, b).kind == InvKind::Hopper => Some(b),
            _ => None,
        }
    }
    fn is_empty(&self, level: &Level) -> bool {
        (0..self.size(level)).all(|i| self.get(level, i).is_empty())
    }
    /// Container.setChanged.
    fn set_changed(&mut self, level: &mut Level) {
        match self {
            Cont::Be(b) => set_changed_be(level, *b),
            Cont::Double(a, b) => {
                set_changed_be(level, *a);
                set_changed_be(level, *b);
            }
            Cont::ComposterIn(state, pos, slot, changed) => {
                if !slot.is_empty() {
                    let c = ITEMS[slot.item as usize].2;
                    if c != 0 {
                        *changed = true;
                        composter_add_layer(level, *state, *pos, c);
                        *slot = Stack::EMPTY; // removeItemNoUpdate
                    }
                }
            }
            Cont::ComposterOut(state, pos, _, changed) => {
                // ComposterBlock.empty: the state this container was made from, at level 0.
                let ns = state.set("level", "0");
                level.set_block_and_update(*pos, ns);
                crate::vibration::game_event(level, crate::vibration::Ev::BlockChange, *pos, Some(ns));
                *changed = true;
            }
            Cont::ComposterEmpty => {}
        }
    }
    /// setItem, with each type's own side effects.
    fn set_item(&mut self, level: &mut Level, slot: usize, s: Stack) {
        match self {
            Cont::ComposterIn(_, _, x, _) | Cont::ComposterOut(_, _, x, _) => {
                *x = s;
                if x.count > 1 {
                    x.count = 1; // limitSize to the container's 1
                }
                self.set_changed(level); // SimpleContainer.setItem
            }
            Cont::ComposterEmpty => {}
            _ => {
                let (b, i) = self.locate(level, slot);
                let kind = inv_ref(level, b).kind;
                match kind {
                    InvKind::Hopper | InvKind::Pot => {
                        inv_mut(level, b).items[i] = s;
                    }
                    InvKind::Crafter => {
                        if inv_ref(level, b).disabled >> i & 1 != 0 {
                            inv_mut(level, b).disabled &= !(1 << i); // setSlotState(slot, true)
                            set_changed_be(level, b);
                        }
                        inv_mut(level, b).items[i] = s;
                        set_changed_be(level, b);
                    }
                    InvKind::Furnace => {
                        // AbstractFurnaceBlockEntity.setItem: only a new ingredient resets the
                        // cooking times (getTotalCookTime: 200 with no recipe) and calls setChanged.
                        let old = inv_ref(level, b).items[i];
                        let same = !s.is_empty() && old.same_item(s);
                        inv_mut(level, b).items[i] = s;
                        if i == 0 && !same {
                            let own = furnace_recipe_bit(level.be_arena[b].state);
                            if !s.is_empty() && tag(s.item, own) {
                                unimplemented!("a furnace given something it cooks (cooking times are not ported)");
                            }
                            for (k, v) in inv_mut(level, b).other.iter_mut() {
                                if k == "cooking_total_time" {
                                    *v = Value::Int(200);
                                }
                            }
                            set_changed_be(level, b);
                        }
                    }
                    InvKind::Chest | InvKind::Barrel | InvKind::Shulker | InvKind::Dispenser => {
                        inv_mut(level, b).items[i] = s;
                        set_changed_be(level, b);
                    }
                    InvKind::Bookshelf => {
                        // ChiseledBookShelfBlockEntity.setItem: books only; an empty stack removes.
                        if !s.is_empty() && tag(s.item, 1) {
                            inv_mut(level, b).items[i] = s;
                            bookshelf_update_state(level, b, i);
                        } else if s.is_empty() {
                            self.remove_item(level, slot, 1);
                        }
                    }
                    InvKind::Jukebox => jukebox_set(level, b, s),
                    InvKind::Brewing | InvKind::Lectern => {
                        unimplemented!("items moved into or out of a {kind:?}")
                    }
                }
            }
        }
    }
    /// removeItem(slot, count): splits the stack in place and returns the part taken.
    fn remove_item(&mut self, level: &mut Level, slot: usize, count: i32) -> Stack {
        match self {
            Cont::ComposterIn(_, _, x, _) | Cont::ComposterOut(_, _, x, _) => {
                let taken = split(x, count);
                if !taken.is_empty() {
                    self.set_changed(level);
                }
                taken
            }
            Cont::ComposterEmpty => Stack::EMPTY,
            _ => {
                let (b, i) = self.locate(level, slot);
                let kind = inv_ref(level, b).kind;
                if kind == InvKind::Jukebox {
                    // splitTheItem: the whole disc, then setTheItem(EMPTY).
                    let taken = inv_ref(level, b).items[i];
                    jukebox_set(level, b, Stack::EMPTY);
                    return taken;
                }
                if kind == InvKind::Bookshelf {
                    // The whole stack, unsplit, whatever the count.
                    let taken = inv_ref(level, b).items[i];
                    inv_mut(level, b).items[i] = Stack::EMPTY;
                    if !taken.is_empty() {
                        bookshelf_update_state(level, b, i);
                    }
                    return taken;
                }
                let x = &mut inv_mut(level, b).items[i];
                if x.is_empty() || count <= 0 {
                    return Stack::EMPTY;
                }
                let taken = split(x, count);
                match kind {
                    InvKind::Hopper => {}
                    InvKind::Pot => {
                        if inv_ref(level, b).items[i].is_empty() {
                            // splitTheItem drops the emptied stack; a restore sets it back with setItem.
                        }
                    }
                    InvKind::Chest | InvKind::Barrel | InvKind::Shulker | InvKind::Dispenser | InvKind::Crafter | InvKind::Furnace => {
                        set_changed_be(level, b);
                    }
                    InvKind::Brewing | InvKind::Bookshelf | InvKind::Jukebox | InvKind::Lectern => {
                        unimplemented!("items moved into or out of a {kind:?}")
                    }
                }
                taken
            }
        }
    }
    /// Restores a split stack's count in place (ItemStack.setCount on the slot's object).
    fn restore(&mut self, level: &mut Level, slot: usize, item: u16, count: i32) {
        match self {
            Cont::ComposterIn(_, _, x, _) | Cont::ComposterOut(_, _, x, _) => *x = Stack { item, count },
            Cont::ComposterEmpty => {}
            _ => {
                let (b, i) = self.locate(level, slot);
                inv_mut(level, b).items[i] = Stack { item, count };
            }
        }
    }
    fn grow(&mut self, level: &mut Level, slot: usize, n: i32) {
        match self {
            Cont::ComposterIn(_, _, x, _) | Cont::ComposterOut(_, _, x, _) => x.count += n,
            Cont::ComposterEmpty => {}
            _ => {
                let (b, i) = self.locate(level, slot);
                inv_mut(level, b).items[i].count += n;
            }
        }
    }
    fn worldly(&self, level: &Level) -> bool {
        matches!(self, Cont::ComposterIn(..) | Cont::ComposterOut(..) | Cont::ComposterEmpty)
            || matches!(self.kind(level), Some(InvKind::Shulker | InvKind::Furnace | InvKind::Brewing))
    }
    /// WorldlyContainer.getSlotsForFace.
    fn slots_for_face(&self, level: &Level, d: Direction) -> Vec<usize> {
        match self {
            Cont::ComposterIn(..) => if d == Direction::Up { vec![0] } else { vec![] },
            Cont::ComposterOut(..) => if d == Direction::Down { vec![0] } else { vec![] },
            Cont::ComposterEmpty => vec![],
            _ => match self.kind(level) {
                Some(InvKind::Furnace) => match d {
                    Direction::Down => vec![2, 1],
                    Direction::Up => vec![0],
                    _ => vec![1],
                },
                Some(InvKind::Brewing) => unimplemented!("a hopper at a brewing stand"),
                _ => (0..self.size(level)).collect(),
            },
        }
    }
    /// Container.canPlaceItem.
    fn can_place_item(&self, level: &Level, slot: usize, s: Stack) -> bool {
        match self.kind(level) {
            Some(InvKind::Crafter) => {
                let Cont::Be(b) = *self else { unreachable!() };
                let i = inv_ref(level, b);
                if i.disabled >> slot & 1 != 0 {
                    return false;
                }
                let cur = i.items[slot];
                if cur.count.max(0) >= cur.max() {
                    return false;
                }
                // smallerStackExist
                cur.is_empty()
                    || !(slot + 1..9).any(|j| {
                        i.disabled >> j & 1 == 0 && {
                            let o = i.items[j];
                            o.is_empty() || o.count < cur.count && o.same_item(cur)
                        }
                    })
            }
            Some(InvKind::Bookshelf) => {
                let Cont::Be(b) = *self else { unreachable!() };
                let cur = inv_ref(level, b).items[slot];
                !s.is_empty() && tag(s.item, 1) && (cur.is_empty() || cur.count < 1)
            }
            Some(InvKind::Jukebox) => {
                let Cont::Be(b) = *self else { unreachable!() };
                ITEMS[s.kind() as usize].3 > 0 && inv_ref(level, b).items[slot].is_empty()
            }
            Some(InvKind::Brewing) => unimplemented!("items moved into a brewing stand"),
            Some(InvKind::Furnace) => match slot {
                2 => false,
                1 => {
                    // AbstractFurnaceBlockEntity.canPlaceItem: a cooking fuel, or a bucket onto no bucket.
                    let Cont::Be(b) = *self else { unreachable!() };
                    let bucket = item_id("bucket").unwrap();
                    tag(s.kind(), 64) || s.kind() == bucket && inv_ref(level, b).items[1].kind() != bucket
                }
                _ => true,
            },
            _ => {
                let _ = s;
                true
            }
        }
    }
    fn can_place_through_face(&self, level: &Level, slot: usize, s: Stack, d: Option<Direction>, changed: bool) -> bool {
        match self {
            Cont::ComposterIn(..) => !changed && d == Some(Direction::Up) && ITEMS[s.kind() as usize].2 != 0,
            Cont::ComposterOut(..) | Cont::ComposterEmpty => false,
            _ => match self.kind(level) {
                Some(InvKind::Shulker) => !tag(s.kind(), 4),
                Some(InvKind::Furnace) => self.can_place_item(level, slot, s),
                _ => true,
            },
        }
    }
    fn can_take_through_face(&self, level: &Level, slot: usize, s: Stack, d: Direction) -> bool {
        match *self {
            Cont::ComposterOut(_, _, _, changed) => !changed && d == Direction::Down && item_name(s.kind()) == "bone_meal",
            Cont::ComposterIn(..) | Cont::ComposterEmpty => false,
            _ => match self.kind(level) {
                Some(InvKind::Furnace) => !(d == Direction::Down && slot == 1) || tag(s.kind(), 2),
                _ => true,
            },
        }
    }
    fn changed_flag(&self) -> bool {
        matches!(*self, Cont::ComposterIn(_, _, _, true) | Cont::ComposterOut(_, _, _, true))
    }
}

/// The item tag bit (items.rs) of the furnace's own recipe type.
fn furnace_recipe_bit(state: BlockState) -> u8 {
    match state.block().name() {
        "blast_furnace" => 16,
        "smoker" => 32,
        _ => 8,
    }
}

/// JukeboxBlockEntity.setTheItem: the has_record state, then play or stop, each a neighbour
/// update and setChanged (onSongChanged).
fn jukebox_set(level: &mut Level, be: usize, s: Stack) {
    inv_mut(level, be).items[0] = s;
    let inserted = !s.is_empty();
    let (pos, state) = (level.be_arena[be].pos, level.be_arena[be].state);
    if level.get_block_state(pos) == state {
        level.set_block_flags(pos, state.set_bool("has_record", inserted), 2);
        let now = level.be_arena[be].state;
        crate::vibration::game_event(level, crate::vibration::Ev::BlockChange, pos, Some(now));
    }
    let playing = inv_ref(level, be).song.is_some();
    if inserted && ITEMS[s.kind() as usize].3 > 0 {
        inv_mut(level, be).song = Some(0);
    } else if playing {
        inv_mut(level, be).song = None;
    } else {
        return;
    }
    let block = level.be_arena[be].state.block();
    level.update_neighbors_at(pos, block);
    set_changed_be(level, be);
}

/// ChiseledBookShelfBlockEntity.updateState: the last slot, then the occupied slots as states.
fn bookshelf_update_state(level: &mut Level, be: usize, slot: usize) {
    inv_mut(level, be).last_slot = slot as i32;
    let (pos, mut state) = (level.be_arena[be].pos, level.be_arena[be].state);
    for n in 0..6 {
        let occupied = !inv_ref(level, be).items[n].is_empty();
        state = state.set_bool(&format!("slot_{n}_occupied"), occupied);
    }
    level.set_block_and_update(pos, state);
    crate::vibration::game_event(level, crate::vibration::Ev::BlockChange, pos, Some(state));
}

/// ChiseledBookShelfBlockEntity.canTakeItem: the hopper has an empty slot or room in a stack of it.
fn bookshelf_can_take(level: &Level, hopper: usize, s: Stack) -> bool {
    inv_ref(level, hopper).items.iter().any(|t| t.is_empty() || t.same_item(s) && t.count + s.count <= 99.min(t.max()))
}

/// ItemStack.split.
fn split(x: &mut Stack, n: i32) -> Stack {
    let c = n.min(x.count);
    let taken = Stack { item: x.item, count: c };
    x.count -= c;
    taken
}

/// ComposterBlock.addLayer for an item with a compostable component (`c`: 1 or 2, items.rs).
fn composter_add_layer(level: &mut Level, state: BlockState, pos: BlockPos, c: u8) {
    let fill = state.get_int("level");
    if fill > 0 && c == 1 {
        unimplemented!("a composter layer above level 0 (a chance below one)");
    }
    let new_level = (fill + 1).clamp(0, 7);
    let ns = state.set("level", &new_level.to_string());
    level.set_block_and_update(pos, ns);
    crate::vibration::game_event(level, crate::vibration::Ev::BlockChange, pos, Some(ns));
    if new_level == 7 {
        level.schedule_tick(pos, state.block(), 20, TickPriority::Normal);
    }
}

/// HopperBlockEntity.getBlockContainer (no container entities exist).
pub fn container_at(level: &Level, pos: BlockPos) -> Option<Cont> {
    let state = level.get_block_state(pos);
    if state.is(kinds().composter) {
        let l = state.get_int("level");
        return Some(if l == 8 {
            Cont::ComposterOut(state, pos, Stack { item: item_id("bone_meal").unwrap(), count: 1 }, false)
        } else if l < 7 {
            Cont::ComposterIn(state, pos, Stack::EMPTY, false)
        } else {
            Cont::ComposterEmpty
        });
    }
    if !state.has_block_entity() {
        return None;
    }
    let &id = level.block_entities.get(&pos)?;
    if level.be_arena[id].removed {
        return None;
    }
    let inv = level.be_arena[id].inv.as_ref()?;
    if inv.kind == InvKind::Chest {
        return chest_container(level, pos, state, true);
    }
    if inv.kind == InvKind::Lectern {
        return None; // LecternBlockEntity is not a Container
    }
    Some(Cont::Be(id))
}

/// HopperBlockEntity.isFullContainer.
fn is_full(level: &Level, c: &Cont, d: Direction) -> bool {
    let slots = if c.worldly(level) { c.slots_for_face(level, d) } else { (0..c.size(level)).collect() };
    slots.iter().all(|&s| {
        let st = c.get(level, s);
        st.count.max(0) >= st.max()
    })
}

/// HopperBlockEntity.addItem(from, container, stack, direction).
pub fn add_item(level: &mut Level, from: Option<&Cont>, into: &mut Cont, mut s: Stack, d: Option<Direction>) -> Stack {
    if into.worldly(level) && d.is_some() {
        let slots = into.slots_for_face(level, d.unwrap());
        for &slot in &slots {
            if s.is_empty() {
                break;
            }
            s = try_move_in(level, from, into, s, slot, d);
        }
    } else {
        let n = into.size(level);
        for slot in 0..n {
            if s.is_empty() {
                break;
            }
            s = try_move_in(level, from, into, s, slot, d);
        }
    }
    s
}

fn try_move_in(level: &mut Level, from: Option<&Cont>, into: &mut Cont, mut s: Stack, slot: usize, d: Option<Direction>) -> Stack {
    let current = into.get(level, slot);
    let can = into.can_place_item(level, slot, s) && (!into.worldly(level) || into.can_place_through_face(level, slot, s, d, into.changed_flag()));
    if can {
        let mut success = false;
        let was_empty = into.is_empty(level);
        if current.is_empty() {
            into.set_item(level, slot, s);
            s = Stack::EMPTY;
            success = true;
        } else if current.count <= current.max() && current.same_item(s) {
            let space = s.max() - current.count;
            let n = s.count.min(space);
            s.count -= n;
            into.grow(level, slot, n);
            success = n > 0;
        }
        if success {
            if let Some(h) = into.is_hopper(level) {
                if was_empty && inv_ref(level, h).cooldown <= 8 {
                    let mut skip = 0;
                    if let Some(f) = from.and_then(|f| f.is_hopper(level)) {
                        if inv_ref(level, h).ticked >= inv_ref(level, f).ticked {
                            skip = 1;
                        }
                    }
                    inv_mut(level, h).cooldown = 8 - skip;
                }
            }
            into.set_changed(level);
        }
    }
    s
}

// ---- hoppers ---------------------------------------------------------------------------------

/// HopperBlock.checkPoweredState (onPlace from another block, and neighborChanged).
pub fn hopper_check_powered(level: &mut Level, state: BlockState, pos: BlockPos) {
    let on = !level.has_neighbor_signal(pos);
    if on != state.get_bool("enabled") {
        level.set_block_flags(pos, state.set_bool("enabled", on), 2);
    }
}

/// HopperBlockEntity.pushItemsTick.
fn hopper_tick(level: &mut Level, be: usize, pos: BlockPos, state: BlockState) {
    let gt = level.game_time;
    {
        let i = inv_mut(level, be);
        i.cooldown -= 1;
        i.ticked = gt;
    }
    if inv_ref(level, be).cooldown > 0 {
        return;
    }
    inv_mut(level, be).cooldown = 0;
    // tryMoveItems
    if !state.get_bool("enabled") {
        return;
    }
    let me = Cont::Be(be);
    let mut changed = false;
    if !inv_ref(level, be).is_empty() {
        changed = eject(level, be, pos);
    }
    let full = inv_ref(level, be).items.iter().all(|s| !s.is_empty() && s.count == s.max());
    if !full {
        changed |= suck(level, &me, pos);
    }
    if changed {
        inv_mut(level, be).cooldown = 8;
        if !state.is_air() {
            level.update_neighbour_for_output_signal(pos, state.block());
        }
    }
}

fn eject(level: &mut Level, be: usize, pos: BlockPos) -> bool {
    let facing = level.be_arena[be].state.get_dir("facing");
    let Some(mut target) = container_at(level, pos.relative(facing)) else { return false };
    let d = facing.opposite();
    if is_full(level, &target, d) {
        return false;
    }
    let me = Cont::Be(be);
    for slot in 0..inv_ref(level, be).items.len() {
        let st = inv_ref(level, be).items[slot];
        if !st.is_empty() {
            let original = st.count;
            let taken = split(&mut inv_mut(level, be).items[slot], 1);
            let rest = add_item(level, Some(&me), &mut target, taken, Some(d));
            if rest.is_empty() {
                target.set_changed(level);
                return true;
            }
            inv_mut(level, be).items[slot].count = original;
        }
    }
    false
}

/// HopperBlockEntity.suckInItems.
fn suck(level: &mut Level, me: &Cont, pos: BlockPos) -> bool {
    let above = pos.above();
    let Some(mut source) = container_at(level, above) else {
        let s = level.get_block_state(above);
        let blocked = s.is_collision_shape_full_block() && !does_not_block_hoppers(s);
        if !blocked && level.items_dropped {
            unimplemented!("a hopper that may pick up a dropped item");
        }
        return false;
    };
    let slots = if source.worldly(level) { source.slots_for_face(level, Direction::Down) } else { (0..source.size(level)).collect() };
    let Cont::Be(hb) = *me else { unreachable!() };
    let mut hopper = Cont::Be(hb);
    for slot in slots {
        let st = source.get(level, slot);
        if st.is_empty() {
            continue;
        }
        if source.kind(level) == Some(InvKind::Jukebox) && !inv_ref(level, hb).items.iter().any(|t| t.is_empty()) {
            continue; // JukeboxBlockEntity.canTakeItem: the hopper needs an empty slot
        }
        if source.kind(level) == Some(InvKind::Bookshelf) && !bookshelf_can_take(level, hb, st) {
            continue;
        }
        if !source.worldly(level) || source.can_take_through_face(level, slot, st, Direction::Down) {
            let original = st.count;
            let taken = source.remove_item(level, slot, 1);
            let rest = add_item(level, Some(&source), &mut hopper, taken, None);
            if rest.is_empty() {
                source.set_changed(level);
                return true;
            }
            source.restore(level, slot, st.item, original);
            if original == 1 {
                let s = source.get(level, slot);
                source.set_item(level, slot, s);
            }
        }
    }
    false
}

/// BlockTags.DOES_NOT_BLOCK_HOPPERS.
fn does_not_block_hoppers(s: BlockState) -> bool {
    matches!(s.block().name(), "beehive" | "bee_nest")
}

// ---- dispensers, droppers, crafters ------------------------------------------------------------

/// DispenserBlockEntity.getRandomSlot, where it needs no random number: -1 or the one filled slot.
fn only_slot(i: &Inventory) -> i32 {
    let filled: Vec<usize> = (0..i.items.len()).filter(|&s| !i.items[s].is_empty()).collect();
    match filled.len() {
        0 => -1,
        1 => filled[0] as i32,
        _ => unimplemented!("a dispenser or dropper with more than one filled slot (the slot is random)"),
    }
}

/// DropperBlock.dispenseFrom.
pub fn dropper_dispense(level: &mut Level, pos: BlockPos) {
    let Some(be) = level.get_block_entity(pos) else { return };
    let slot = only_slot(inv_ref(level, be));
    if slot < 0 {
        return; // levelEvent 1001
    }
    let slot = slot as usize;
    let st = inv_ref(level, be).items[slot];
    let d = level.get_block_state(pos).get_dir("facing");
    let Some(mut into) = container_at(level, pos.relative(d)) else {
        unimplemented!("a dropper dropping an item entity");
    };
    let me = Cont::Be(be);
    let rest = add_item(level, Some(&me), &mut into, Stack { item: st.item, count: 1 }, Some(d.opposite()));
    let remaining = if rest.is_empty() { Stack { item: st.item, count: st.count - 1 } } else { st };
    let mut me = me;
    me.set_item(level, slot, if remaining.count > 0 { remaining } else { Stack::EMPTY });
}

/// The dispenser's one filled slot and its item, for the behaviours ported in container.rs.
pub fn dispenser_slot(level: &Level, be: usize) -> Option<(usize, Stack)> {
    let i = inv_ref(level, be);
    let s = only_slot(i);
    (s >= 0).then(|| (s as usize, i.items[s as usize]))
}

pub fn dispenser_set(level: &mut Level, be: usize, slot: usize, s: Stack) {
    Cont::Be(be).set_item(level, slot, s);
}

/// `item replace block <pos> container.<slot> with <item> <count>`: Container.setItem, with the
/// block entity's own side effects (a hopper's or a pot's update no comparator).
pub fn item_replace(level: &mut Level, pos: BlockPos, slot: usize, item: &str, count: i32) -> Result<(), String> {
    let be = level.get_block_entity(pos).ok_or("not a container")?;
    let kind = level.be_arena[be].inv.as_ref().map(|i| i.kind).ok_or("not a container")?;
    if kind == InvKind::Lectern {
        return Err("not a container".into());
    }
    let id = item_id(item).ok_or_else(|| format!("unknown item {item}"))?;
    if id != 0 && (count < 1 || count > ITEMS[id as usize].1 as i32) {
        return Err(format!("{count} {item}: a count outside 1..max stack is not modelled"));
    }
    if slot >= inv_ref(level, be).items.len() {
        return Err("no such slot".into());
    }
    let s = if id == 0 { Stack::EMPTY } else { Stack { item: id, count } };
    Cont::Be(be).set_item(level, slot, s);
    Ok(())
}

/// CrafterBlock.neighborChanged.
pub fn crafter_neighbor_changed(level: &mut Level, state: BlockState, pos: BlockPos) {
    let should = level.has_neighbor_signal(pos);
    let triggered = state.get_bool("triggered");
    let be = level.get_block_entity(pos);
    if should && !triggered {
        level.schedule_tick(pos, state.block(), 4, TickPriority::Normal);
        level.set_block_flags(pos, state.set_bool("triggered", true), 2);
        if let Some(b) = be {
            inv_mut(level, b).triggered = 1;
        }
    } else if !should && triggered {
        level.set_block_flags(pos, state.set_bool("triggered", false).set_bool("crafting", false), 2);
        if let Some(b) = be {
            inv_mut(level, b).triggered = 0;
        }
    }
}

/// CrafterBlock.dispenseFrom: with nothing in the grid no recipe matches (levelEvent 1050).
pub fn crafter_tick(level: &mut Level, pos: BlockPos) {
    let Some(be) = level.get_block_entity(pos) else { return };
    if !inv_ref(level, be).is_empty() {
        unimplemented!("a crafter crafting (recipes are not ported)");
    }
}

// ---- tickers ---------------------------------------------------------------------------------

/// Whether the block's block entity has a server ticker that can change anything here.
pub fn has_ticker(state: BlockState) -> bool {
    match InvKind::of(state.block()) {
        Some(InvKind::Hopper | InvKind::Furnace | InvKind::Brewing | InvKind::Crafter) => true,
        Some(InvKind::Jukebox) => state.get_bool("has_record"),
        _ => false,
    }
}

pub fn tick(level: &mut Level, be: usize, pos: BlockPos, state: BlockState) {
    match inv_ref(level, be).kind {
        InvKind::Hopper => hopper_tick(level, be, pos, state),
        InvKind::Furnace => {
            // AbstractFurnaceBlockEntity.serverTick does nothing a block sees while unlit, unless
            // it has fuel and an ingredient of one of its own recipes.
            let i = inv_ref(level, be);
            let own = furnace_recipe_bit(state);
            if i.lit > 0 || !i.items[0].is_empty() && tag(i.items[0].item, own) && tag(i.items[1].kind(), 64) {
                unimplemented!("a furnace burning, or with fuel and something it cooks (smelting is not ported)");
            }
        }
        InvKind::Brewing => {
            let i = inv_ref(level, be);
            if i.fuel <= 0 && item_name(i.items[4].kind()) == "blaze_powder" || i.brew_time > 0 || !i.items[3].is_empty() {
                unimplemented!("a brewing stand taking fuel or brewing (recipes are not ported)");
            }
            let bits = [0, 1, 2].map(|s| !i.items[s].is_empty());
            if i.potion_bits != Some(bits) {
                inv_mut(level, be).potion_bits = Some(bits);
                let mut s = state;
                for (n, b) in bits.iter().enumerate() {
                    s = s.set_bool(&format!("has_bottle_{n}"), *b);
                }
                level.set_block_flags(pos, s, 2);
            }
        }
        InvKind::Crafter => {
            let t = inv_ref(level, be).crafting_ticks - 1;
            if t >= 0 {
                inv_mut(level, be).crafting_ticks = t;
                if t == 0 {
                    level.set_block_and_update(pos, state.set_bool("crafting", false));
                }
            }
        }
        InvKind::Jukebox => {
            let Some(t) = inv_ref(level, be).song else { return };
            let length = ITEMS[inv_ref(level, be).items[0].kind() as usize].4 as i64;
            if t >= length + 20 {
                // JukeboxSongPlayer.stop, then JukeboxBlockEntity.onSongChanged.
                inv_mut(level, be).song = None;
                let b = level.be_arena[be].state.block();
                level.update_neighbors_at(pos, b);
                set_changed_be(level, be);
            } else {
                inv_mut(level, be).song = Some(t + 1);
            }
        }
        _ => {}
    }
}

/// getSignal of the blocks here that are signal sources.
pub fn get_signal(level: &Level, state: BlockState, pos: BlockPos) -> i32 {
    match state.block().name() {
        "jukebox" => inv(level, pos).map_or(0, |i| if i.song.is_some() { 15 } else { 0 }),
        "lectern" => if state.get_bool("powered") { 15 } else { 0 },
        _ => 0, // a trapped chest: no one has it open
    }
}

pub fn get_direct_signal(state: BlockState, d: Direction) -> i32 {
    match state.block().name() {
        "lectern" if d == Direction::Up && state.get_bool("powered") => 15,
        _ => 0,
    }
}

/// affectNeighborsAfterRemoval of the blocks here.
pub fn affect_neighbors_after_removal(level: &mut Level, state: BlockState, pos: BlockPos) {
    let n = state.block().name();
    if n == "lectern" {
        if state.get_bool("powered") {
            unimplemented!("a powered lectern removed");
        }
    } else if InvKind::of(state.block()).is_some() || n.contains("copper_golem_statue") {
        level.update_neighbour_for_output_signal(pos, state.block());
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fill(item: &str, counts: &[i32], size: usize) -> Vec<Stack> {
        let id = item_id(item).unwrap();
        let mut v = vec![Stack::EMPTY; size];
        for (i, &c) in counts.iter().enumerate() {
            v[i] = Stack { item: id, count: c };
        }
        v
    }

    #[test]
    fn fullness() {
        assert_eq!(signal_from(&fill("redstone", &[], 27), 99), 0);
        assert_eq!(signal_from(&fill("redstone", &[1], 27), 99), 1);
        assert_eq!(signal_from(&fill("redstone", &[64; 27], 27), 99), 15);
        assert_eq!(signal_from(&fill("iron_sword", &[1], 5), 99), 3);
        assert_eq!(signal_from(&fill("ender_pearl", &[16, 16, 16, 16, 16], 5), 99), 15);
        // 1 + floor(14 * x): 64-stacks in a 27-slot chest reach 2 at 1/14 of the chest.
        assert_eq!(signal_from(&fill("redstone", &[64, 64], 27), 99), 2);
        assert_eq!(signal_from(&fill("redstone", &[64, 59], 27), 99), 1);
    }
}
