import React, { useMemo, useState } from 'react';
import { View, type LayoutChangeEvent } from 'react-native';
import Animated, { useAnimatedProps, useAnimatedStyle } from 'react-native-reanimated';
import Svg, { G, Line } from 'react-native-svg';
import type { SharedValue } from 'react-native-reanimated';

import { t as tr } from '@/i18n';

import { Appear, DISPLAY_DIGIT, DISPLAY_UPPER, display, fitSize, Kicker, body, Rule, W, WText } from '../parts';
import { strokeLength, tallyLayout, type TallyStroke } from '../tally';
import { ease, seg, shake, squash, useCountUp, useHapticMarks, useSoundMarks } from '../timeline';
import { keepShortWords } from '../czech';
import { dayMonth, decimal, whole, type CardProps } from './shared';

const AnimatedLine = Animated.createAnimatedComponent(Line);
const AnimatedG = Animated.createAnimatedComponent(G);

const START = 120;
const STROKE_MS = 50;
/** The pen starts slow and speeds up: unit i of n starts at (i / n) ^ RAMP of the span. */
const RAMP = 0.6;
const MAX_SPAN = 1200;
/** Above this many marks the pen goes five at a time. */
const MAX_SINGLE = 120;

/** When unit `i` of `units` starts inside a `span` that begins at START. */
export function unitAt(i: number, units: number, span: number): number {
  return START + span * Math.pow(i / Math.max(1, units), units > 5 ? RAMP : 1);
}

function rampCount(units: number) {
  const k = units > 5 ? 1 / RAMP : 1;
  return (x: number) => {
    'worklet';
    return Math.pow(x, k);
  };
}

function PenStroke({ t, s, start, duration, width }: { t: SharedValue<number>; s: TallyStroke; start: number; duration: number; width: number }) {
  const length = strokeLength(s);
  const animatedProps = useAnimatedProps(() => {
    const p = seg(t.value, start, duration, ease.inOut);
    return { strokeDashoffset: length * (1 - p), opacity: p > 0 ? 1 : 0 };
  });
  return (
    <AnimatedLine
      x1={s.x1}
      y1={s.y1}
      x2={s.x2}
      y2={s.y2}
      stroke={W.ink}
      strokeWidth={width}
      strokeLinecap="round"
      strokeDasharray={[length, length]}
      animatedProps={animatedProps}
    />
  );
}

function PenGroup({ t, strokes, start, width }: { t: SharedValue<number>; strokes: TallyStroke[]; start: number; width: number }) {
  const animatedProps = useAnimatedProps(() => {
    const p = seg(t.value, start, 140, ease.out);
    return { opacity: p };
  });
  return (
    <AnimatedG animatedProps={animatedProps}>
      {strokes.map((s, i) => (
        <Line key={i} x1={s.x1} y1={s.y1} x2={s.x2} y2={s.y2} stroke={W.ink} strokeWidth={width} strokeLinecap="round" />
      ))}
    </AnimatedG>
  );
}

function Tally({ t, count, done }: { t: SharedValue<number>; count: number; done: number }) {
  const [size, setSize] = useState({ w: 0, h: 0 });
  const onLayout = (e: LayoutChangeEvent) => setSize({ w: e.nativeEvent.layout.width, h: e.nativeEvent.layout.height });
  const layout = useMemo(() => tallyLayout(count, size.w, size.h), [count, size.w, size.h]);
  const single = layout.strokes.length <= MAX_SINGLE;
  const units = single ? layout.strokes.length : layout.groups;
  const span = Math.min(STROKE_MS, MAX_SPAN / Math.max(1, units)) * units;
  const marks = useMemo(() => (units <= 25 ? Array.from({ length: units }, (_, i) => unitAt(i + 1, units, span)) : []), [units, span]);
  useHapticMarks(t, marks, 'tick');

  const groups = useMemo(() => {
    if (single) return [];
    const byGroup: TallyStroke[][] = [];
    for (const s of layout.strokes) (byGroup[s.group] ??= []).push(s);
    return byGroup;
  }, [layout.strokes, single]);

  const rattle = useAnimatedStyle(() => ({ transform: [{ translateY: shake(t.value, done - 20, 340, 7, 2) }, { rotate: `${shake(t.value, done - 20, 340, 1.4, 2.5)}deg` }] }));

  return (
    <Animated.View style={[{ flex: 1, marginVertical: 20 }, rattle]} onLayout={onLayout}>
      {size.w > 0 ? (
        <Svg width={size.w} height={size.h}>
          {single
            ? layout.strokes.map((s, i) => (
                <PenStroke key={i} t={t} s={s} start={unitAt(i, units, span)} duration={Math.max(24, (unitAt(i + 1, units, span) - unitAt(i, units, span)) * 1.4)} width={layout.strokeWidth} />
              ))
            : groups.map((g, i) => <PenGroup key={i} t={t} strokes={g} start={unitAt(i, units, span)} width={layout.strokeWidth} />)}
        </Svg>
      ) : null}
    </Animated.View>
  );
}

export function tallySpan(count: number): number {
  const strokes = count;
  const units = strokes <= MAX_SINGLE ? strokes : Math.ceil(count / 5);
  return Math.min(STROKE_MS, MAX_SPAN / Math.max(1, units)) * units;
}

export function TotalCard({ data, t, secret }: CardProps) {
  const [width, setWidth] = useState(0);
  const span = tallySpan(data.beers);
  const single = data.beers <= MAX_SINGLE;
  const units = single ? data.beers : Math.ceil(data.beers / 5);
  const counted = useCountUp(t, units, START, span, useMemo(() => rampCount(units), [units]));
  const shown = Math.max(1, single ? counted : Math.min(data.beers, counted * 5));
  const digits = String(data.beers).length;
  const unit = tr.nv.wrapped.total.unit(shown);
  const widestUnit = Math.max(...[1, 2, 5].map((n) => tr.nv.wrapped.total.unit(n).length));
  const max = digits <= 2 ? 260 : 200;
  const size = fitSize(width - widestUnit * 44 * DISPLAY_UPPER - 10, digits, DISPLAY_DIGIT, max, 64);
  const done = START + span;
  useHapticMarks(t, [done], 'hit');
  useSoundMarks(t, [START], 'pen');
  useSoundMarks(t, [done - 10], 'pen', 'stop');
  useSoundMarks(t, [done - 20], 'thud');
  const slam = useAnimatedStyle(() => {
    const s = squash(t.value, done - 20, 320, 0.08);
    return { transform: [{ scaleX: 1 + s }, { scaleY: 1 - s }] };
  });

  const facts: string[] = [];
  if (data.oneNight) {
    facts.push(
      secret
        ? tr.nv.wrapped.total.oneNightSecret(data.beers, dayMonth(data.oneNight.day))
        : tr.nv.wrapped.total.oneNight(data.beers, dayMonth(data.oneNight.day), data.oneNight.pub.toUpperCase()),
    );
  } else {
    facts.push(tr.nv.wrapped.total.liters(decimal(data.liters), data.liters));
  }
  if (data.spendCzk !== null) facts.push(tr.nv.wrapped.total.spend(whole(data.spendCzk)));

  return (
    <View style={{ flex: 1 }} onLayout={(e) => setWidth(e.nativeEvent.layout.width)}>
      <Kicker t={t} surface="yellow">
        {tr.nv.wrapped.total.kicker}
      </Kicker>
      <Tally t={t} count={data.beers} done={done} />
      <Appear t={t} start={START} duration={220} dy={14}>
        <Animated.View style={[{ alignSelf: 'flex-start', transformOrigin: 'left bottom' }, slam]}>
          <WText numberOfLines={1} style={display(size, W.ink, 0.96)}>
            {shown}
            <WText style={display(44, W.ink)}>{` ${unit}`}</WText>
          </WText>
        </Animated.View>
      </Appear>
      <View style={{ marginTop: 14 }}>
        <Rule t={t} start={done - 80} color={W.ink} />
      </View>
      <View style={{ marginTop: 14, gap: 4 }}>
        {facts.map((line, i) => (
          <Appear key={line} t={t} start={done + 100 + i * 110} duration={300} dy={8}>
            <WText style={body(15, W.ink, 1.2)}>{keepShortWords(line)}</WText>
          </Appear>
        ))}
      </View>
    </View>
  );
}
