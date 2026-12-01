# **Door Rules For Dummies**

Some important details may be lost in the process of making the rules simple to understand, check out [Door Rules](https://docs.google.com/document/d/1kDNXIvQ8uAMU5qRFXIk6nLxbVliIjcMu1MjHjLJrRH4/edit?usp=sharing) for the complete and up-to-date information.

This document aims to explain [how to name doors](#1-naming) and define [what a record is](#4-record-title).  
Refer to [Section 7: Technical Terms](#7-technical-terms) if you don’t understand some redstone related words used here.

# 1 Naming {#1-naming}

Naming is important because it groups builds together and allows for a fair competition. Comparing an observer-less build to an observer-ful one makes no sense.

When officially naming a build, give the most complete description. However, only the most important elements are listed in daily usage.

First, builds are separated into different Build Types.

- [Piston Door](#1.1-piston-door): Circuitry that closes and opens a hallway/tunnel.

- [Entrance](#1.2-entrance): An opening that connects one room to another, which is sealed and opened by activating some amount of circuitry.

- [Piston Extender](#1.3-piston-extender): machine that extends and retracts a block.

- [Utility](#1.4-utility): blocks or structures that provide a service for a player, such as crafting benches and enchanting setups. 

## 1.1 Piston Door {#1.1-piston-door}

| Title:  | \<wiring placement restrictions\> \<animated restrictions\> \<size\> \<type\> \<orientation\> |
| :---- | :---- |
| Subtitle: | **\<component restrictions\> \<miscellaneous restrictions\>** |
| eg:  | flush seamless full-sync 5x5 iris funnel trapdoor |
|  | No slimes, honey, observers, directional |

1) **\<wiring placement restrictions\>** \*only common ones are listed here

   1) SEAMLESS: If you can't see any redstone stuff, it's seamless.

      1) FULL SEAMLESS: You can’t see any redstone once the door has finished opening/closing.

      2) SEMI SEAMLESS: 

         1) SEAMLESS WHEN CLOSED // OPEN

   2) DENTLESS: there are no holes and no stuff on the hallway, such as a dust or a fence gate.

   3) HIPSTER: 2 tiers, listed by priority.

      1) FULL HIPSTER: all the wiring is behind floor // ceiling // wall level. 

      2) SEMI HIPSTER: as FULL HIPSTER, but all wiring can also be **on** floor // ceiling // wall level. 

   4) TRAPDOOR // FLUSH // DELUXE: These terms share a similar definition, 2 tiers for each term.

      1) FULL TRAPDOOR // FLUSH // DELUXE: the door blocks are 0 // 1 // 2 blocks in front of the wiring.

      2) SEMI FLUSH // DELUXE: as above, but all wiring can also be below the floor. 

         

   5) EXPANDABLE: The door can be expanded to be longer. Two types.

      1) INFINITELY EXPANDABLE

      2) FINITELY EXPANDABLE

   6) TILEABLE: Copies of the same door can be put directly next to each other, but each copy/tile still works on its own.

      1) FULL TILEABLE: Each tile does not affect other tiles at all.

      2) SEMI TILEABLE: Each tile can affect adjacent tiles if they open or close at the same time, so you have to wait until a tile run to completion before running an adjacent tile.

   7) *M* WIDE // *N* HIGH: restricts one of the dimension of the door

2) ### **\<animated restrictions\>** describe the "look" of the opening/closing sequences. As the definitions are quite technical, please read the full doc for details.

   1) SYMMETRICAL: more specifically, reflectional symmetry.

      1) FULL SYMMETRICAL: symmetry along ALL possible axes.

      2) SYMMETRICAL: Block movement symmetry along any 1 axis

   2) SYNCHRONOUS: A door is synchronous only if it is symmetrical and follows a few other restrictions that basically require all the motions to happen at the same time.

      1) SUPER SYNC: (add videos)

      2) FULL SYNC: 

      3) SEMI SYNC: 

   3) CLEAN: basically, no spazzy movements.

3) **\<size\>** is the dimension of the door, in one of the following forms:

   1) width \* height \* depth  
   2) width \* height

   If the door is EXPANDABLE:

   3) m wide.  
   4) n high.

4) **\<type\>** can be combined as long as they don’t conflict. The below conditions determine a door’s \<type\>:

   1) **Arrangement of the door blocks.** 

   eg: [REGULAR](https://imgur.com/a/3mj0xbW), [FUNNEL](https://imgur.com/a/m41EKUE), [INVERTED FUNNEL](https://imgur.com/a/dWZ2mhh), ASDJKE, [CAVE](https://imgur.com/a/Ktst2kL), CORNER, VAULT

   2) **Composition of the door blocks:**

   eg: [IRIS](https://imgur.com/a/uqqO833), [STARGATE](https://imgur.com/a/vBCTl8K), [FULL LAMP](https://imgur.com/a/QnhJfEp), [LAMP](https://imgur.com/a/j3Jq04K), [SISSY BAR](https://imgur.com/a/6ft8QN4), GLASS, [CENTER GLASS](https://imgur.com/a/nd7XvxD)

   3) **Shape of the hallway:**

   eg: [CIRCLE](https://imgur.com/a/JNaXQBC), [TRIANGLE](https://imgur.com/a/GUWPVek) 

   4) **Composition of the hallway:** when both closed/open.

      ex: RAIL, [CARPET](https://imgur.com/a/tY7e6Ps)  
      SEMI TNT: Door blocks and frame are made of TNT  
      FULL TNT: Door blocks and hallway are made of TNT.

5) ### **\<orientation\>** refers to the orientation of the frame:

   1) SKYDOOR: if the door opens up or down, or [TRAPDOOR](#bookmark=id.gwahh9x0b1y0) under certain situations.

   2) DOOR: If the door opens straight.

6) ### **\<component restrictions\>** are optional. They limit the use of certain redstone components, blocks, items, or entities. \*only selected common ones are listed here.

   1) RESTRICTED SLIME // HONEY // GRAVITY BLOCKS: 

      1) NO SLIME // HONEY // GRAVITY BLOCKS.

      2) CONTAINED SLIME // HONEY BLOCKS.

      3) ONLY WIRING SLIME // HONEY // GRAVITY BLOCKS: These blocks are permitted, so long as they do not appear inside the hallway.

   2) NO STICKY PISTONS.

   3) NO OBSERVERS.

   4) NO NOTE BLOCKS.

   5) NO FLYING MACHINES: 

   6) TORCH AND DUST ONLY: \*pistons are allowed in layout

   7) REDSTONE BLOCK ONLY: \*pistons are allowed in layout

7) ### **\<miscellaneous restrictions\>** are optional. This is the complete list.

   1) LOCATIONAL // DIRECTIONAL WITH FIXES: there are fixes for every location/direction.

   2) NOT LOCATIONAL // DIRECTIONAL:

   3) FUNCTIONAL: works in the latest version of Minecraft: Java Edition 

## 1.2 Entrance {#1.2-entrance}

Title:  **\<wiring placement restrictions\> \<size\> \<type\>**

Subtitle: **\<component restrictions\> \<miscellaneous restrictions\>**

1) **\<wiring placement restrictions\>** are optional. They put limits on where wirings are allowed.

   1) SEAMLESS, FLUSH, HIPSTER, DELUXE, DENTLESS, EXPANDABLE, TILEABLE, M WIDE, N HIGH: similar to the piston door restrictions [here](#bookmark=kix.l0gv6n9ziz19)

   2) CONTINUABLE: the entrance can be extended without colliding with the circuits

2) **\<size\>** is similar to a [Piston Door](#1.1-piston-door).

3) **\<type\>** refers to the type, placement, orientation and composition of the entrance blocks.

   1) **Staircases:**

      1) HIDDEN FLOOR // WALL STAIRCASE 

      2) HIDDEN SPIRAL STAIRCASE 

      3) CLIFF STAIRCASE 

      4) …SLAB...: not an individual type, only becomes one when combined with other staircases.

      5) STAIRCASE TO HEAVEN.

      6) POP OUT FLOOR // WALL // CEILING STAIRCASE

   2) **Other:** 

      1) TREE ENTRANCE.

      2) PILLAR TRAPDOOR.

4) **\<component restrictions\>** are similar to the piston door [restrictions](#bookmark=id.up8848c26y3f).

5) **\<miscellaneous restrictions\>** are similar to the piston door [restrictions](#bookmark=id.vh5kwv8g30s2).

## 1.3 Piston Extender {#1.3-piston-extender}

Title:  **\<wiring placement restrictions\> \<orientation\>** **\<length\> \<composition\>** piston extender

Subtitle: **\<component restrictions\> \<miscellaneous restrictions\>**

## 1.4 Utility {#1.4-utility}

Title: **\<wiring placement restrictions\>** \<utility type\>

Subtitle:  **\<component restrictions\> \<miscellaneous restrictions\>**

# 2 Size {#2-size}

**basically, size \= width \* height \* depth, rounding up, entities are included.**

1) **EXCLUSIONS**:

   1) Exclude the door frame and the input device.

   2) Exclude Blocks or entities inside the hallway when the door is closed.

   3) In some very rare scenarios, entities that may go outside the volume are allowed.

   

2)  EXPANDABLE SIZE: The overall size consists of 2 parts: 

   1) **Control circuit size**: This is the static part of the size, Expanding the build DOES NOT increase its size.

   2) **Expandable layer size**: This is the dynamic part of the size. Expanding the build increases its size.

   eg: Smallest expandable 3 high x-wide staircase door  
      Size: 40+20x blocks		x \= 1-14  
      Breaks record at:		x \= 5-14

# 3 Speed

Apparently Utilities dont have speed.

## 3.1 Piston Door & Entrance

The time used to compare the speed of doors and entrances is the normal opening time, if this time is tied, [further timing methods](https://docs.google.com/document/d/1kDNXIvQ8uAMU5qRFXIk6nLxbVliIjcMu1MjHjLJrRH4/edit#heading=h.5jdexux8ajw) included in the full doc are used to break the tie.

NORMAL OPENING TIME: time during which the door blocks are moved out of the inside of the hallway.

Measure the time period in-game, using gameticks or seconds, where 1 second \= 20gt.

## 3.2 Piston Extender

The time used to compare the speed of piston extenders is the normal retraction time.

NORMAL RETRACTION TIME: time during which the block is moved from its extended state to its retracted state.

# 4 Record Title {#4-record-title}

A record is not a specific build, but rather an abstract idea. A record can be given to a build, or taken away from a build, if another build beats it. 

## 4.1 Eligibility

These are the standards that builds must follow to compete for any Record Titles. A build is ineligible for Record titles if it had any of the following behaviours:

1) it becomes unreliable over time, for example:

   1) it only works at certain times of day.

   2) it uses RNG.

   3) it has a limited number of uses.

2) it relies on special biome/weather mechanics to function.

3) it requires mods or cheats.

4) It used loopholes. Not that there are any left, mind you. We checked, there are none. You believe us, right? There’s no need to check for yourself, we were very thorough. Definitely.

## 4.2 Piston Door & Entrance

They have the form **\<base title\> \<record category\>**

When more than one build is eligible, the earliest one is the record.

1) **\<record category\>** the build name is the record category.

2) **\<base title\>** 5 types:

1) FIRST

2) FASTEST: The door with the shortest [normal opening time](#bookmark=id.3srfx5vmp21n).

3) SMALLEST: The door with the smallest [volume](#2-size).

4) FASTEST SMALLEST: Among the pool of SMALLEST doors, the title goes to the FASTEST one.

5) SMALLEST FASTEST: Among the pool of FASTEST doors, the title goes to the SMALLEST one.

## 4.3 Piston Extender

SMALLEST similar to piston doors, except FASTEST is determined by the normal retraction time. Does not have FIRST.

## 4.4 Utility

Only has FIRST and SMALLEST.

# 5 The Discord Server

Discord server: [https\://discord.gg/Khj8MyA](https://discord.gg/Khj8MyA)

This is where 99% of discussion about this ruleset happens.

Redstone builds are documented in these 2 channels.

- **\#build-logs**

- **\#record-logs**

# 6 Submitting a Build or Record

For now just post in the discord server, in **\#build-logs** or **\#record-logs**.

# 7 Technical Terms {#7-technical-terms}

1. HALLWAY/TUNNEL: the combination of floor, walls and ceiling.

2. WALL/FLOOR/CEILING BLOCKS: the blocks that make up a hallway/tunnel without any redstone contraption in it. Door blocks can be used as wall, floor, and/or ceiling blocks if they have the same composition.

   

3. DOOR BLOCKS: all the blocks that are placed inside the hallway to close it.

   

4. DOOR FRAME: the layer(s) of the hallway/tunnel that contain(s) the door blocks when those are inside the hallway.

   

5. OUTER WALL: a wall parallel to the door frame that is connected to the hallway/tunnel.

   

6. INPUT: the block that connects the input device to the circuitry of the door. The input can be part of the circuitry.

   

7. INPUT DEVICE: the block/circuit the player uses to operate the door. It must send one signal to the input of the door to activate it.

   

8. CLOSED STATE: the state when the door is closed

   

9. OPEN STATE: the state when the door is open

   

10. EXTENDED STATE: the stable state where the block is in its extended position.

    

11. RETRACTED STATE: the stable state where the block is in its retracted position.

    

12. STABLE STATE: a state which the build remains in indefinitely as long as it does not receive a signal from the input device.

    

13. REDSTONE COMPONENT: Everything in the Redstone tab in the creative inventory.

    

14. WIRING/CIRCUITRY: blocks in a door that if removed, would prevent the build from functioning.

    

15. LAYOUT: The set of (sticky) pistons, building blocks, redstone blocks, observers and slime blocks that are directly required to make the build function.

## 