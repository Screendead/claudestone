import React from 'react';
import {AbsoluteFill, interpolate, OffthreadVideo, Sequence, staticFile, useCurrentFrame} from 'remotion';
import {C, FPS, MONO, SANS} from '../theme';
import footage from './footage.gen.json';
import {SEGS, Seg} from './timeline';

const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'} as const;
const have = new Set<string>(footage as string[]);

const Card: React.FC<{lines: [string, string]; frames: number}> = ({lines, frames}) => {
  const f = useCurrentFrame();
  const o = interpolate(f, [0, 12, frames - 12, frames], [0, 1, 1, 0], clamp);
  return (
    <AbsoluteFill style={{background: C.bg, alignItems: 'center', justifyContent: 'center', opacity: o}}>
      <div style={{fontFamily: SANS, fontWeight: 900, fontSize: 132, letterSpacing: 10, color: C.ink}}>{lines[0]}</div>
      <div style={{fontFamily: SANS, fontWeight: 500, fontSize: 40, color: C.dim, marginTop: 18}}>{lines[1]}</div>
    </AbsoluteFill>
  );
};

const Label: React.FC<{text: string}> = ({text}) => {
  const f = useCurrentFrame();
  const o = interpolate(f, [6, 18, 84, 100], [0, 1, 1, 0], clamp);
  return (
    <div style={{position: 'absolute', left: 80, bottom: 72, opacity: o, fontFamily: SANS, fontWeight: 700, fontSize: 44,
      color: C.ink, textShadow: '0 2px 12px rgba(0,0,0,0.7)'}}>{text}</div>
  );
};

const ClipSeg: React.FC<{s: Extract<Seg, {kind: 'clip'}>}> = ({s}) => (
  <AbsoluteFill style={{background: '#000'}}>
    {have.has(s.clip) ? (
      <OffthreadVideo src={staticFile(s.clip)} muted trimBefore={Math.round(s.from * FPS)} playbackRate={s.rate}
        style={{width: '100%', height: '100%', objectFit: 'cover'}} />
    ) : (
      <AbsoluteFill style={{background: C.bg2, alignItems: 'center', justifyContent: 'center', fontFamily: MONO, color: C.faint, fontSize: 36}}>
        {s.clip} {s.from}s +{s.dur}s x{s.rate}
      </AbsoluteFill>
    )}
    {s.label ? <Label text={s.label} /> : null}
  </AbsoluteFill>
);

export const Showcase: React.FC = () => {
  let at = 0;
  return (
    <AbsoluteFill style={{background: '#000'}}>
      {SEGS.map((s, i) => {
        const from = at;
        at += s.frames;
        return (
          <Sequence key={i} from={from} durationInFrames={s.frames}>
            {s.kind === 'clip' ? <ClipSeg s={s} />
              : <Card frames={s.frames} lines={s.kind === 'title' ? ['CLAUDESTONE', 'Redstone designed, tested and built by Claude']
                : ['CLAUDESTONE', 'All of it from this week']} />}
          </Sequence>
        );
      })}
    </AbsoluteFill>
  );
};
