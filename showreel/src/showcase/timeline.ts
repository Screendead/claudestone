// The showcase cut: a title, then each build from several angles, then an end card.
// Clips are showcase/<ID>.mp4 in out/footage/, recorded by capture/showcase_capture.py and trimmed so
// t=0 is the shot's run_start; each build's input first switches on 1.5 s in (capture/showcase.py).
import {FPS} from '../theme';

export type Seg =
  | {kind: 'title' | 'end'; frames: number}
  | {kind: 'clip'; clip: string; from: number; dur: number; rate: number; label?: string; frames: number};

const clip = (id: string, from: number, dur: number, rate = 1, label?: string): Seg => ({
  kind: 'clip', clip: `showcase/${id}.mp4`, from, dur, rate, label, frames: Math.round((dur / rate) * FPS),
});

// from/dur in seconds of the source clip; rate > 1 speeds up, < 1 is slow motion (60 fps source).
export const SEGS: Seg[] = [
  {kind: 'title', frames: 90},
  clip('C21F', 1.0, 4.0, 1, '2x2 door, designed by a solver'),
  clip('C21C', 1.2, 2.0, 0.5),
  clip('C21O', 1.0, 8.0, 1.6),
  clip('C21B', 1.0, 3.5),
  clip('C24F', 1.0, 4.0, 1, '2x2 door, found by search'),
  clip('C24C', 1.2, 2.0, 0.5),
  clip('C24O', 1.0, 8.0, 1.6),
  clip('C24B', 1.0, 3.5),
  clip('P33F', 1.0, 6.0, 1, '3x3 flush door'),
  clip('P33C', 1.2, 3.0, 0.6),
  clip('P33O', 1.0, 12.0, 2),
  clip('P33B', 1.0, 6.0, 1.5),
  clip('X4F', 1.0, 5.5, 1, '4-block upward extender'),
  clip('X4C', 2.5, 4.0, 0.75),
  clip('X4O', 1.0, 16.0, 3),
  clip('X4B', 1.0, 15.0, 3),
  {kind: 'end', frames: 120},
];

export const TOTAL = SEGS.reduce((n, s) => n + s.frames, 0);
