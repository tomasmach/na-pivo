import React, { useEffect, useMemo } from 'react';
import { View } from 'react-native';
import Animated, { Easing, ReduceMotion, runOnJS, useAnimatedStyle, useSharedValue, withTiming, type SharedValue } from 'react-native-reanimated';
import Svg, { Circle, Rect } from 'react-native-svg';

import { W } from './parts';
import { seeded } from './tally';
import { ease, mix, seg } from './timeline';

/** How a card comes over the one before it: poured in, faded in, or already there. */
export type Entry = 'pour' | 'fade' | 'none';

const POUR_MS = 640;
const FADE_MS = 220;
const FOAM_H = 52;
/** Where the beer's edge runs inside the foam band, from the band's top. */
const FOAM_EDGE = 30;
const BUBBLES = 16;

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

function Bubble({ p, x, rise, size, height, level }: { p: SharedValue<number>; x: number; rise: number; size: number; height: number; level: (p: number) => number }) {
  const animated = useAnimatedStyle(() => {
    const l = level(p.value);
    return {
      opacity: 0.55 * (1 - seg(p.value, 0.7, 0.3, ease.linear)),
      transform: [{ translateY: height - l * rise }],
    };
  });
  return <Animated.View style={[{ position: 'absolute', left: x, top: 0, width: size, height: size, borderRadius: size / 2, borderWidth: 1.2, borderColor: W.paper }, animated]} />;
}

/**
 * A full-screen layer that comes over the layers under it. Poured, it rises from
 * the bottom like beer into a glass, carbonation and a head of foam included.
 * `start` holds it back until the screen is in; `onDone(id)` fires once it covers everything.
 * `children` gets the layer's cover, 0 → 1, so what is on it can start the frame it is fully in.
 */
export function PourLayer({
  id,
  entry,
  start,
  width,
  height,
  interactive,
  onDone,
  children,
}: {
  id: number;
  entry: Entry;
  start: boolean;
  width: number;
  height: number;
  interactive: boolean;
  onDone: (id: number) => void;
  children: (cover: SharedValue<number>) => React.ReactNode;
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
    const target = entry === 'pour' ? p : fade;
    target.value = withTiming(1, { duration: entry === 'pour' ? POUR_MS : FADE_MS, easing: Easing.linear, reduceMotion: ReduceMotion.Never }, (finished) => {
      if (finished) runOnJS(finish)();
    });
  }, [entry, start, p, fade, onDone, id]);

  const level = useMemo(() => {
    const full = height + FOAM_H;
    return (v: number) => {
      'worklet';
      return mix(-FOAM_H, full, ease.chalk(v));
    };
  }, [height]);

  const bubbles = useMemo(() => {
    const random = seeded(Math.round(width + height));
    return Array.from({ length: BUBBLES }, () => ({ x: random() * width, rise: 0.35 + random() * 0.5, size: 3 + random() * 6 }));
  }, [width, height]);

  const clip = useAnimatedStyle(() => ({ height: Math.max(0, level(p.value)), opacity: fade.value }));
  const foam = useAnimatedStyle(() => {
    const v = p.value;
    const wobble = Math.sin(Math.PI * 3 * v) * (1 - v) * 1.6;
    return {
      opacity: v > 0 && v < 1 ? 1 : 0,
      transform: [{ translateY: height - level(v) - FOAM_EDGE }, { rotate: `${wobble}deg` }],
    };
  });

  return (
    <View aria-hidden={!interactive} pointerEvents={interactive ? 'box-none' : 'none'} style={{ position: 'absolute', left: 0, top: 0, width, height }}>
      <Animated.View style={[{ position: 'absolute', left: 0, right: 0, bottom: 0, overflow: 'hidden' }, clip]}>
        <View style={{ position: 'absolute', left: 0, bottom: 0, width, height }}>
          {children(entry === 'fade' ? fade : p)}
          {entry === 'pour'
            ? bubbles.map((b, i) => <Bubble key={i} p={p} x={b.x} rise={b.rise} size={b.size} height={height} level={level} />)
            : null}
        </View>
      </Animated.View>
      {entry === 'pour' ? (
        <Animated.View pointerEvents="none" style={[{ position: 'absolute', left: -12, top: 0, width: width + 24 }, foam]}>
          <Foam width={width + 24} />
        </Animated.View>
      ) : null}
    </View>
  );
}
