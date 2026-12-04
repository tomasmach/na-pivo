import React, { useMemo, useState } from 'react';
import { View, type LayoutChangeEvent } from 'react-native';
import Animated, { useAnimatedProps, useAnimatedStyle } from 'react-native-reanimated';
import Svg, { G, Line } from 'react-native-svg';
import type { SharedValue } from 'react-native-reanimated';

import { t as tr } from '@/i18n';

import { Appear, ARCHIVO_DIGIT, archivo, fitSize, Kicker, mono, Rule, W, WText } from '../parts';
import { strokeLength, tallyLayout, type TallyStroke } from '../tally';
import { ease, punch, seg, shake, useCountUp, useHapticMarks } from '../timeline';
import { dayMonth, decimal, whole, type CardProps } from './shared';

const AnimatedLine = Animated.createAnimatedComponent(Line);
const AnimatedG = Animated.createAnimatedComponent(G);

const START = 200;
const STROKE_MS = 50;
const MAX_SPAN = 1200;
/** Above this many marks the pen goes five at a time. */
const MAX_SINGLE = 120;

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
  const step = Math.min(STROKE_MS, MAX_SPAN / Math.max(1, units));
  const marks = useMemo(() => (units <= 25 ? Array.from({ length: units }, (_, i) => START + (i + 1) * step) : []), [units, step]);
  useHapticMarks(t, marks, 'tick');

  const groups = useMemo(() => {
    if (single) return [];
    const byGroup: TallyStroke[][] = [];
    for (const s of layout.strokes) (byGroup[s.group] ??= []).push(s);
    return byGroup;
  }, [layout.strokes, single]);

  const rattle = useAnimatedStyle(() => ({ transform: [{ translateX: shake(t.value, done - 30, 300, 3.5) }, { rotate: `${shake(t.value, done - 30, 300, 0.6, 2.5)}deg` }] }));

  return (
    <Animated.View style={[{ flex: 1, marginVertical: 20 }, rattle]} onLayout={onLayout}>
      {size.w > 0 ? (
        <Svg width={size.w} height={size.h}>
          {single
            ? layout.strokes.map((s, i) => <PenStroke key={i} t={t} s={s} start={START + i * step} duration={step * 1.4} width={layout.strokeWidth} />)
            : groups.map((g, i) => <PenGroup key={i} t={t} strokes={g} start={START + i * step} width={layout.strokeWidth} />)}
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
  const counted = useCountUp(t, units, START, span, ease.linear);
  const shown = Math.max(1, single ? counted : Math.min(data.beers, counted * 5));
  const digits = String(data.beers).length;
  const unit = tr.nv.wrapped.total.unit(shown);
  const widestUnit = Math.max(...[1, 2, 5].map((n) => tr.nv.wrapped.total.unit(n).length));
  const max = digits <= 2 ? 200 : 150;
  const size = fitSize(width - widestUnit * 44 * 0.66 - 10, digits, ARCHIVO_DIGIT, max, 64);
  const done = START + span;
  useHapticMarks(t, [done], 'hit');
  const slam = useAnimatedStyle(() => ({ transform: [{ scale: punch(t.value, done - 20, 380, 0.1) }] }));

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
          <WText numberOfLines={1} style={archivo(size, W.ink, 0.96)}>
            {shown}
            <WText style={archivo(44, W.ink)}>{` ${unit}`}</WText>
          </WText>
        </Animated.View>
      </Appear>
      <View style={{ marginTop: 14 }}>
        <Rule t={t} start={done - 80} color={W.ink} />
      </View>
      <View style={{ marginTop: 14, gap: 4 }}>
        {facts.map((line, i) => (
          <Appear key={line} t={t} start={done + 100 + i * 110} duration={300} dy={8}>
            <WText style={mono(15, W.ink, 1.2)}>{line}</WText>
          </Appear>
        ))}
      </View>
    </View>
  );
}
