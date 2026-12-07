import React, { useEffect, useMemo } from 'react';
import { View } from 'react-native';
import Animated, {
  Easing,
  ReduceMotion,
  runOnJS,
  useAnimatedReaction,
  useAnimatedStyle,
  useDerivedValue,
  useSharedValue,
  withTiming,
  type DerivedValue,
  type SharedValue,
} from 'react-native-reanimated';
import Svg, { Circle, Rect } from 'react-native-svg';

import { W } from './parts';
import { playSfx } from './sfx';
import { seeded } from './tally';
import { ease, mix, seg } from './timeline';

/** How a card comes over the one before it: poured in, faded in, or already there. */
export type Entry = 'pour' | 'fade' | 'none';

const POUR_MS = 560;
/** The card starts once the beer is this far, when it already reaches the top. */
const COVERED = 0.8;
const FADE_MS = 220;
const FOAM_H = 52;
/** Where the beer's edge runs inside the foam band, from the band's top. */
const FOAM_EDGE = 30;
const BUBBLES = 24;

function Foam({ width }: { width: number }) {
  const { tops, bottoms, holes } = useMemo(() => {
    const random = seeded(width * 31 + 7);
    const tops: { cx: number; cy: number; r: number }[] = [];
    for (let x = -6; x < width + 12; x += 13 + random() * 10) tops.push({ cx: x, cy: 18 + random() * 4, r: 9 + random() * 6 });
    const bottoms: { cx: number; cy: number; r: number }[] = [];
    for (let x = 0; x < width + 10; x += 16 + random() * 12) bottoms.push({ cx: x, cy: FOAM_H - 9, r: 5 + random() * 4 });
    const holes = Array.from({ length: Math.round(width / 26) }, () => ({ cx: random() * width, cy: 20 + random() * 18, r: 1.2 + random() * 2.6 }));
    return { tops, bottoms, holes };
  }, [width]);
  return (
    <Svg width={width} height={FOAM_H}>
      <Rect x={0} y={18} width={width} height={FOAM_H - 27} fill={W.paper} />
      {tops.map((c, i) => (
        <Circle key={`t${i}`} cx={c.cx} cy={c.cy} r={c.r} fill={W.paper} />
      ))}
      {bottoms.map((c, i) => (
        <Circle key={`b${i}`} cx={c.cx} cy={c.cy} r={c.r} fill={W.paper} />
      ))}
      {holes.map((c, i) => (
        <Circle key={`h${i}`} cx={c.cx} cy={c.cy} r={c.r} fill="none" stroke={W.ink} strokeOpacity={0.28} strokeWidth={1.1} />
      ))}
    </Svg>
  );
}

/** Carbonation: rises faster than the beer and pops into the foam at the surface. */
function Bubble({ p, x, offset, phase, size, height, level }: { p: SharedValue<number>; x: number; offset: number; phase: number; size: number; height: number; level: (p: number) => number }) {
  const animated = useAnimatedStyle(() => {
    const rise = level(p.value) * 1.5 - offset;
    if (rise <= 0 || p.value >= 1) return { opacity: 0 };
    return {
      opacity: 0.7 * (1 - seg(p.value, 0.8, 0.2, ease.linear)),
      transform: [{ translateX: x + Math.sin(rise * 0.035 + phase) * 2 }, { translateY: height - rise }],
    };
  });
  return <Animated.View style={[{ position: 'absolute', left: 0, top: 0, width: size, height: size, borderRadius: size / 2, backgroundColor: W.paper }, animated]} />;
}

/**
 * A full-screen layer that comes over the layers under it. Poured, it rises from
 * the bottom like beer into a glass, carbonation and a growing head of foam included.
 * `start` holds it back until the screen is in. `onCovered(id)` fires once the beer
 * reaches the top, `onDone(id)` once the pour is over. `children` gets the cover,
 * 0 until the layer is in and 1 after, so what is on it starts the frame it is in.
 */
export function PourLayer({
  id,
  entry,
  start,
  width,
  height,
  interactive,
  onCovered,
  onDone,
  children,
}: {
  id: number;
  entry: Entry;
  start: boolean;
  width: number;
  height: number;
  interactive: boolean;
  onCovered: (id: number) => void;
  onDone: (id: number) => void;
  children: (cover: DerivedValue<number>) => React.ReactNode;
}) {
  const p = useSharedValue(entry === 'pour' ? 0 : 1);
  const fade = useSharedValue(entry === 'fade' ? 0 : 1);

  useEffect(() => {
    if (!start) return;
    const finish = () => onDone(id);
    if (entry === 'none') {
      finish();
      return;
    }
    if (entry === 'pour') playSfx('pour');
    const target = entry === 'pour' ? p : fade;
    target.value = withTiming(1, { duration: entry === 'pour' ? POUR_MS : FADE_MS, easing: Easing.linear, reduceMotion: ReduceMotion.Never }, (finished) => {
      if (finished) runOnJS(finish)();
    });
  }, [entry, start, p, fade, onDone, id]);

  const cover = useDerivedValue<number>(() => (fade.value >= 0.5 && p.value >= COVERED ? 1 : 0));
  useAnimatedReaction(
    () => cover.value,
    (now, was) => {
      if (now === 1 && was !== 1) runOnJS(onCovered)(id);
    },
  );

  const level = useMemo(() => {
    const full = height + FOAM_H;
    return (v: number) => {
      'worklet';
      return mix(-FOAM_H, full, ease.outSoft(v));
    };
  }, [height]);

  const bubbles = useMemo(() => {
    const random = seeded(Math.round(width + height));
    return Array.from({ length: BUBBLES }, () => ({ x: random() * width, offset: random() * height * 0.7, phase: random() * 6, size: 2 + random() * 3 }));
  }, [width, height]);

  const clip = useAnimatedStyle(() => ({ opacity: fade.value, transform: [{ translateY: height - Math.min(height, Math.max(0, level(p.value))) }] }));
  const hold = useAnimatedStyle(() => ({ transform: [{ translateY: Math.min(height, Math.max(0, level(p.value))) - height }] }));
  const foam = useAnimatedStyle(() => {
    const v = p.value;
    const wobble = Math.sin(Math.PI * 3 * v) * (1 - v) * 1.6;
    return {
      opacity: v > 0 && v < 1 ? 1 : 0,
      transform: [{ translateY: height - level(v) - FOAM_EDGE }, { rotate: `${wobble}deg` }, { scaleY: mix(0.3, 1.35, ease.outSoft(v)) }],
    };
  });

  return (
    <View aria-hidden={!interactive} pointerEvents={interactive ? 'box-none' : 'none'} style={{ position: 'absolute', left: 0, top: 0, width, height }}>
      <Animated.View style={[{ position: 'absolute', left: 0, top: 0, width, height, overflow: 'hidden' }, clip]}>
        <Animated.View style={[{ position: 'absolute', left: 0, top: 0, width, height }, hold]}>
          {children(cover)}
          {entry === 'pour'
            ? bubbles.map((b, i) => <Bubble key={i} p={p} x={b.x} offset={b.offset} phase={b.phase} size={b.size} height={height} level={level} />)
            : null}
        </Animated.View>
      </Animated.View>
      {entry === 'pour' ? (
        <Animated.View pointerEvents="none" style={[{ position: 'absolute', left: -12, top: 0, width: width + 24, transformOrigin: ['50%', FOAM_EDGE, 0] }, foam]}>
          <Foam width={width + 24} />
        </Animated.View>
      ) : null}
    </View>
  );
}
