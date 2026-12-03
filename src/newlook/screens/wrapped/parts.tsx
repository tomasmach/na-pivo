import React, { useState } from 'react';
import { Platform, Text, View, type StyleProp, type TextProps, type TextStyle, type ViewStyle } from 'react-native';
import Animated, { useAnimatedProps, useAnimatedStyle, type SharedValue } from 'react-native-reanimated';
import Svg, { Circle, G, Line } from 'react-native-svg';
import { useFonts } from 'expo-font';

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
    return { opacity: p, transform: [{ translateY: mix(dy, 0, p) }] };
  });
  return <Animated.View style={[style, animated]}>{children}</Animated.View>;
}

/** Slides up out of its own line like type pushed through a slot. */
export function SlotReveal({ t, start, duration = 460, style, children }: { t: SharedValue<number>; start: number; duration?: number; style?: StyleProp<ViewStyle>; children: React.ReactNode }) {
  const animated = useAnimatedStyle(() => {
    const p = seg(t.value, start, duration, ease.out);
    return { transform: [{ translateY: `${mix(105, 0, p)}%` }] };
  });
  return (
    <View style={[{ overflow: 'hidden' }, style]}>
      <Animated.View style={animated}>{children}</Animated.View>
    </View>
  );
}

export function Kicker({ t, surface, children }: { t: SharedValue<number>; surface: Surface; children: string }) {
  return (
    <Appear t={t} start={0} duration={260} dy={6}>
      <WText numberOfLines={1} style={mono(14, accentOn(surface), 2)}>
        {children}
      </WText>
    </Appear>
  );
}

/** A printed rule that draws from the left. */
export function Rule({ t, start, color, height = 3, duration = 360 }: { t: SharedValue<number>; start: number; color: string; height?: number; duration?: number }) {
  const animated = useAnimatedStyle(() => ({ transform: [{ scaleX: seg(t.value, start, duration, ease.inOut) }] }));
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
