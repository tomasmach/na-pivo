import React, { useState } from 'react';
import { View, type LayoutChangeEvent } from 'react-native';
import Animated, { useAnimatedProps, useAnimatedStyle, type SharedValue } from 'react-native-reanimated';
import Svg, { Circle, ClipPath, Defs, G, Line, Path, Pattern, Rect, Text as SvgText } from 'react-native-svg';

import { t as tr } from '@/i18n';

import { keepShortWords } from '../czech';
import { Appear, archivo, Kicker, mono, W, WText } from '../parts';
import { ease, mix, seg, squash, useHapticMarks, useSoundMarks } from '../timeline';
import { topShare, whole, type CardProps } from './shared';

const AnimatedRect = Animated.createAnimatedComponent(Rect);
const AnimatedLine = Animated.createAnimatedComponent(Line);
const AnimatedPath = Animated.createAnimatedComponent(Path);
const AnimatedG = Animated.createAnimatedComponent(G);

const LINE_AT = 80;
const LINE_MS = 360;
const FILL_AT = 260;
const FILL_MS = 1000;
const FULL = FILL_AT + FILL_MS;

/** The glass, drawn in a 380 × 520 box: rim at 70, bottom at 500, room on the right for the cejch label. */
const VIEW_W = 380;
const VIEW_H = 520;
const GLASS = 'M40 70 L220 70 L202 500 Q130 512 58 500 Z';
const LABEL_X = 234;
const RIM = 70;
const BOTTOM = 500;
const FOAM = 22;
const BUBBLES: [number, number][] = [
  [44, 13],
  [72, 11],
  [100, 14],
  [130, 12],
  [158, 14],
  [186, 11],
  [216, 13],
];

/** The head of foam as one path: a band with bubbles on top, its top edge at `y`. */
function foamPath(y: number): string {
  'worklet';
  let d = `M0 ${y} H${VIEW_W} V${y + FOAM} H0 Z`;
  for (let i = 0; i < BUBBLES.length; i++) {
    const [cx, r] = BUBBLES[i];
    d += ` M${cx - r} ${y} a${r} ${r} 0 1 1 ${2 * r} 0 a${r} ${r} 0 1 1 ${-2 * r} 0`;
  }
  return d;
}

/** A beer glass with its cejch at the person's place: poured up to it, the head of foam above. */
function Glass({ t, topPercent, label }: { t: SharedValue<number>; topPercent: number; label: string }) {
  const [box, setBox] = useState({ w: 0, h: 0 });
  const onLayout = (e: LayoutChangeEvent) => setBox({ w: e.nativeEvent.layout.width, h: e.nativeEvent.layout.height });
  const level = RIM + 18 + ((BOTTOM - RIM - 18) * Math.min(100, topPercent)) / 100;

  const beer = useAnimatedProps(() => ({ y: mix(BOTTOM, level, seg(t.value, FILL_AT, FILL_MS, ease.outSoft)) }));
  const foam = useAnimatedProps(() => {
    const p = seg(t.value, FILL_AT, FILL_MS, ease.outSoft);
    const rise = mix(BOTTOM, level, p) - FOAM - 8 * Math.sin(Math.PI * seg(t.value, FULL - 200, 400, ease.linear));
    return { d: foamPath(rise), opacity: p > 0 ? 1 : 0 };
  });
  const line = useAnimatedProps(() => ({ strokeDashoffset: (VIEW_W - 38) * (1 - seg(t.value, LINE_AT, LINE_MS, ease.inOut)) }));
  const tag = useAnimatedProps(() => ({ opacity: seg(t.value, FULL - 60, 160, ease.out) }));

  return (
    <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center' }} onLayout={onLayout}>
      {box.w > 0 ? (
        <Svg width={box.w} height={box.h} viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}>
          <Defs>
            <Pattern id="dots" width={10} height={10} patternUnits="userSpaceOnUse">
              <Circle cx={5} cy={5} r={2.6} fill={W.ink} />
            </Pattern>
            <ClipPath id="glass">
              <Path d={GLASS} />
            </ClipPath>
          </Defs>
          <G clipPath="url(#glass)">
            <AnimatedRect x={0} width={VIEW_W} height={VIEW_H} fill="url(#dots)" opacity={0.55} animatedProps={beer} />
            <AnimatedPath fill={W.paper} animatedProps={foam} />
          </G>
          <Path d={GLASS} fill="none" stroke={W.ink} strokeWidth={7} strokeLinejoin="round" />
          <AnimatedLine x1={30} y1={level} x2={VIEW_W - 8} y2={level} stroke={W.ink} strokeWidth={4} strokeDasharray={[10, 7]} animatedProps={line} />
          <AnimatedG animatedProps={tag}>
            <SvgText x={LABEL_X} y={level - 10} fontFamily="SpaceMono-Bold" fontSize={18} fill={W.ink}>
              {label}
            </SvgText>
          </AnimatedG>
        </Svg>
      ) : null}
    </View>
  );
}

export function CompareCard({ data, t }: CardProps) {
  const rank = data.compare!.beers!;
  const top = topShare(rank.topPercent);
  useHapticMarks(t, [FULL], 'hit');
  useSoundMarks(t, [FULL - 20], 'thud');
  const slam = useAnimatedStyle(() => {
    const s = squash(t.value, FULL + 40, 320, 0.06);
    return { transform: [{ scaleX: 1 + s }, { scaleY: 1 - s }] };
  });
  return (
    <View style={{ flex: 1 }}>
      <Kicker t={t} surface="yellow">
        {tr.nv.wrapped.compare.kicker}
      </Kicker>
      <View style={{ flex: 1, marginTop: 12, marginBottom: 16 }}>
        <Glass t={t} topPercent={rank.topPercent} label={tr.nv.wrapped.compare.top(top)} />
      </View>
      <Appear t={t} start={FULL} duration={300} dy={10}>
        <Animated.View style={[{ alignSelf: 'flex-start', transformOrigin: 'left bottom' }, slam]}>
          <WText style={archivo(34, W.ink, 1.12)}>{tr.nv.wrapped.compare.title}</WText>
        </Animated.View>
      </Appear>
      <Appear t={t} start={FULL + 160} duration={300} dy={8} style={{ marginTop: 12 }}>
        <WText style={mono(15, W.ink, 1.2)}>{keepShortWords(tr.nv.wrapped.compare.beers(data.beers, top, rank.people, whole(rank.people)))}</WText>
      </Appear>
    </View>
  );
}
