import React from 'react';
import {Composition} from 'remotion';
import '../theme';
import {FPS, HEIGHT, WIDTH} from '../theme';
import {Showcase} from './Showcase';
import {TOTAL} from './timeline';

export const ShowcaseRoot: React.FC = () => (
  <Composition id="Showcase" component={Showcase} durationInFrames={TOTAL} fps={FPS} width={WIDTH} height={HEIGHT} />
);
