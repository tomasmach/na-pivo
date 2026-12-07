import React, { useState } from 'react';
import { Platform, Text, View, type StyleProp, type TextProps, type TextStyle, type ViewStyle } from 'react-native';
import Animated, { useAnimatedProps, useAnimatedStyle, type SharedValue } from 'react-native-reanimated';
import Svg, { Circle, G, Line } from 'react-native-svg';
import { useFonts } from 'expo-font';

import { seeded } from './tally';
import { ease, mix, seg } from './timeline';

export const WRAPPED_FONTS = {
  'ArchivoBlack-Regular': require('../../../../assets/fonts/ArchivoBlack-Regular.ttf'),
  'SpaceMono-Bold': require('../../../../assets/fonts/SpaceMono-Bold.ttf'),
} as const;

/** Wrapped faces load with the recap, not with the app. */
export function useWrappedFonts(): boolean {
  const [loaded, error] = useFonts(WRAPPED_FONTS);
  return loaded || Boolean(error);
}

export const W = {
  yellow: '#FFC400',
  ink: '#0A0A0A',
  paper: '#F7F7F2',
  receipt: '#F3EFE6',
  receiptInk: '#1A1712',
  chalk: '#F2F0EA',
  inkSoft: '#0A0A0AB3',
  paperSoft: '#F7F7F2A6',
} as const;

export type Surface = 'yellow' | 'ink' | 'board';

export const onSurface = (surface: Surface) => (surface === 'yellow' ? W.ink : W.paper);
export const accentOn = (surface: Surface) => (surface === 'yellow' ? W.ink : W.yellow);

const ARCHIVO = 'ArchivoBlack-Regular';
const MONO = 'SpaceMono-Bold';

/** Archivo Black digits are all 0.667 em wide, capitals about 0.77 em. */
export const ARCHIVO_DIGIT = 0.667;
/** Capitals with a ring or accent (Ů, Á) rise above the cap height, so their lines need this much height to keep it. */
export const ARCHIVO_ACCENTED_LINE = 1.3;
export const ARCHIVO_UPPER = 0.78;

const noPad = Platform.OS === 'android' ? ({ includeFontPadding: false } as const) : null;

export function archivo(size: number, color: string, lineHeight = 1): TextStyle {
  return { fontFamily: ARCHIVO, fontSize: size, color, lineHeight: Math.round(size * lineHeight), ...noPad };
}

export function mono(size: number, color: string, letterSpacing = 1): TextStyle {
  return { fontFamily: MONO, fontSize: size, color, letterSpacing, lineHeight: Math.round(size * 1.45), ...noPad };
}

type WTextProps = TextProps & { style?: StyleProp<TextStyle> };

/** Wrapped text never grows with Dynamic Type past the point where the card breaks. */
export function WText(props: WTextProps) {
  return <Text maxFontSizeMultiplier={1} allowFontScaling={false} {...props} />;
}

/** Fades in and rises `dy` points inside `[start, start + duration]`. */
export function Appear({
  t,
  start,
  duration = 320,
  dy = 10,
  style,
  children,
}: {
  t: SharedValue<number>;
  start: number;
  duration?: number;
  dy?: number;
  style?: StyleProp<ViewStyle>;
  children: React.ReactNode;
}) {
  const animated = useAnimatedStyle(() => {
    const p = seg(t.value, start, duration, ease.out);
    if (p <= 0) return HIDDEN;
    if (p >= 1) return SHOWN;
    return { opacity: p, transform: [{ translateY: mix(dy, 0, p) }] };
  });
  return <Animated.View style={[style, animated]}>{children}</Animated.View>;
}

/**
 * Rest states returned as the same objects every frame, so Reanimated sees nothing
 * changed and stops sending them to the native views. A fresh transform array would
 * count as a change on every frame of the card's entrance.
 */
const HIDDEN = { opacity: 0 };
const SHOWN = { opacity: 1, transform: [{ translateY: 0 }] };
const SLOT_DOWN = { transform: [{ translateY: '105%' as const }] };
const SLOT_UP = { transform: [{ translateY: '0%' as const }] };
const RULE_EMPTY = { transform: [{ scaleX: 0 }] };
const RULE_FULL = { transform: [{ scaleX: 1 }] };

/** Slides up out of its own line like type pushed through a slot. */
export function SlotReveal({ t, start, duration = 460, style, children }: { t: SharedValue<number>; start: number; duration?: number; style?: StyleProp<ViewStyle>; children: React.ReactNode }) {
  const animated = useAnimatedStyle(() => {
    const p = seg(t.value, start, duration, ease.out);
    if (p <= 0) return SLOT_DOWN;
    if (p >= 1) return SLOT_UP;
    return { transform: [{ translateY: `${mix(105, 0, p)}%` as const }] };
  });
  return (
    <View style={[{ overflow: 'hidden' }, style]}>
      <Animated.View style={animated}>{children}</Animated.View>
    </View>
  );
}

const TYPE_AT = 60;
const TYPE_MS = 22;

/** The card heading, typed out letter by letter behind a block caret. */
/** Each word comes up out of its own slot, one after another. */
export function WordsUp({ t, start, text, style, gap, stagger = 70, duration = 460 }: { t: SharedValue<number>; start: number; text: string; style: TextStyle; gap: number; stagger?: number; duration?: number }) {
  const words = text.split(' ');
  return (
    <View style={{ flexDirection: 'row', flexWrap: 'wrap' }}>
      {words.map((word, i) => (
        <SlotReveal key={i} t={t} start={start + i * stagger} duration={duration} style={{ marginRight: i < words.length - 1 ? gap : 0 }}>
          <WText style={style}>{word}</WText>
        </SlotReveal>
      ))}
    </View>
  );
}

export function Kicker({ t, surface, children }: { t: SharedValue<number>; surface: Surface; children: string }) {
  const [width, setWidth] = useState(0);
  const color = accentOn(surface);
  const style = mono(14, color, 2);
  const chars = Math.max(1, children.length);
  const typing = chars * TYPE_MS;
  const clip = useAnimatedStyle(() => ({ width: (width * Math.round(chars * seg(t.value, TYPE_AT, typing, ease.linear))) / chars }));
  const caret = useAnimatedStyle(() => {
    const typed = Math.round(chars * seg(t.value, TYPE_AT, typing, ease.linear));
    const on = t.value > TYPE_AT && t.value < TYPE_AT + typing + 180;
    if (!on) return HIDDEN;
    return { opacity: 1, transform: [{ translateX: (width * typed) / chars }] };
  });
  return (
    <View>
      <View aria-hidden style={{ opacity: 0, alignSelf: 'flex-start' }}>
        <WText numberOfLines={1} style={style} onLayout={(e) => setWidth(e.nativeEvent.layout.width)}>
          {children}
        </WText>
      </View>
      <Animated.View style={[{ position: 'absolute', left: 0, top: 0, bottom: 0, overflow: 'hidden' }, clip]}>
        <WText numberOfLines={1} style={[style, { width }]}>
          {children}
        </WText>
      </Animated.View>
      <Animated.View style={[{ position: 'absolute', left: 0, top: 3, width: 8, height: 15, backgroundColor: color }, caret]} />
    </View>
  );
}

export type Speck = { at: number; x: number; y: number; vx: number; vy: number; size: number; life: number };

/**
 * Specks thrown from `(x, y)` in a `spread`-degree fan around `angle` (-90 is up),
 * at `speed` points per second. All of them are gone by the time they land.
 */
export function burst(options: {
  seed: number;
  at: number;
  x: number;
  y: number;
  count: number;
  angle: number;
  spread: number;
  speed: [number, number];
  size: [number, number];
  life: [number, number];
  jitter?: number;
}): Speck[] {
  const random = seeded(options.seed);
  const between = ([a, b]: [number, number]) => a + (b - a) * random();
  return Array.from({ length: options.count }, () => {
    const a = ((options.angle + (random() - 0.5) * options.spread) * Math.PI) / 180;
    const v = between(options.speed);
    return {
      at: options.at + random() * (options.jitter ?? 0),
      x: options.x,
      y: options.y,
      vx: Math.cos(a) * v,
      vy: Math.sin(a) * v,
      size: between(options.size),
      life: between(options.life),
    };
  });
}

function SpeckView({ t, s, color, gravity, stretch }: { t: SharedValue<number>; s: Speck; color: string; gravity: number; stretch: number }) {
  const animated = useAnimatedStyle(() => {
    const age = (t.value - s.at) / 1000;
    const k = age / (s.life / 1000);
    if (k <= 0 || k >= 1) return HIDDEN;
    const shrink = 1 - 0.45 * k;
    return {
      opacity: 1 - k * k,
      transform: [
        { translateX: s.x + s.vx * age },
        { translateY: s.y + s.vy * age + 0.5 * gravity * age * age },
        { rotate: `${Math.atan2(s.vy + gravity * age, s.vx)}rad` },
        { scaleX: shrink * stretch },
        { scaleY: shrink },
      ],
    };
  });
  return <Animated.View style={[{ position: 'absolute', left: -s.size / 2, top: -s.size / 2, width: s.size, height: s.size, borderRadius: s.size / 2, backgroundColor: color }, animated]} />;
}

/**
 * Loose specks (foam, chalk dust, droplets) that fly and fall with the clock and
 * leave nothing behind. `stretch` draws them long along the way they fly.
 */
export function Specks({ t, specks, color, gravity = 1400, stretch = 1 }: { t: SharedValue<number>; specks: Speck[]; color: string; gravity?: number; stretch?: number }) {
  return (
    <View pointerEvents="none" style={{ position: 'absolute', left: 0, top: 0, right: 0, bottom: 0 }}>
      {specks.map((s, i) => (
        <SpeckView key={i} t={t} s={s} color={color} gravity={gravity} stretch={stretch} />
      ))}
    </View>
  );
}

/** A printed rule that draws from the left. */
export function Rule({ t, start, color, height = 3, duration = 360 }: { t: SharedValue<number>; start: number; color: string; height?: number; duration?: number }) {
  const animated = useAnimatedStyle(() => {
    const p = seg(t.value, start, duration, ease.inOut);
    if (p <= 0) return RULE_EMPTY;
    if (p >= 1) return RULE_FULL;
    return { transform: [{ scaleX: p }] };
  });
  return <Animated.View style={[{ height, backgroundColor: color, transformOrigin: 'left' }, animated]} />;
}

const AnimatedCircle = Animated.createAnimatedComponent(Circle);
const AnimatedLine = Animated.createAnimatedComponent(Line);
const AnimatedG = Animated.createAnimatedComponent(G);

export { AnimatedCircle, AnimatedG, AnimatedLine };

/**
 * The print halftone under the drawings: rows of dots that grow towards the bottom,
 * printed row by row from the top.
 */
export function Halftone({ t, start, width, height, color, rows = 7, duration = 420 }: { t: SharedValue<number>; start: number; width: number; height: number; color: string; rows?: number; duration?: number }) {
  const pitch = height / rows;
  const cols = Math.max(1, Math.floor(width / pitch));
  const dx = width / cols;
  return (
    <Svg width={width} height={height}>
      {Array.from({ length: rows }, (_, r) => (
        <HalftoneRow key={r} t={t} start={start + (duration * r) / rows} r={r} rows={rows} cols={cols} dx={dx} pitch={pitch} color={color} />
      ))}
    </Svg>
  );
}

function HalftoneRow({ t, start, r, rows, cols, dx, pitch, color }: { t: SharedValue<number>; start: number; r: number; rows: number; cols: number; dx: number; pitch: number; color: string }) {
  const radius = pitch * (0.08 + 0.44 * Math.pow((r + 1) / rows, 1.35));
  const shift = r % 2 === 0 ? -dx / 4 : dx / 4;
  const animatedProps = useAnimatedProps(() => ({ opacity: seg(t.value, start, 140, ease.out) }));
  return (
    <AnimatedG animatedProps={animatedProps}>
      {Array.from({ length: cols }, (_, c) => (
        <Circle key={c} cx={dx / 2 + c * dx + shift} cy={pitch / 2 + r * pitch} r={radius} fill={color} />
      ))}
    </AnimatedG>
  );
}


/** A dotted or dashed rule drawn as SVG, since Android draws one-sided dashed borders solid. */
export function DashLine({ color, dash, width = 2, style }: { color: string; dash: [number, number]; width?: number; style?: StyleProp<ViewStyle> }) {
  const [w, setW] = useState(0);
  return (
    <View style={[{ height: width }, style]} onLayout={(e) => setW(e.nativeEvent.layout.width)}>
      {w > 0 ? (
        <Svg width={w} height={width}>
          <Line x1={width / 2} y1={width / 2} x2={w - width / 2} y2={width / 2} stroke={color} strokeWidth={width} strokeDasharray={dash} strokeLinecap="round" />
        </Svg>
      ) : null}
    </View>
  );
}

/** Font size that keeps `chars` glyphs of `em` width inside `width`, capped at `max`. */
export function fitSize(width: number, chars: number, em: number, max: number, min = 18): number {
  if (width <= 0 || chars <= 0) return max;
  return Math.max(min, Math.min(max, Math.floor(width / (chars * em))));
}
