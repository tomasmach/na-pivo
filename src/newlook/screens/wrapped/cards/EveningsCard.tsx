import React, { useMemo, useState } from 'react';
import { View, type LayoutChangeEvent } from 'react-native';
import Animated, { interpolateColor, useAnimatedStyle } from 'react-native-reanimated';
import Svg, { Circle } from 'react-native-svg';
import type { SharedValue } from 'react-native-reanimated';

import { t as tr } from '@/i18n';

import { Appear, DISPLAY_ACCENTED_LINE, DISPLAY_DIGIT, DISPLAY_UPPER, display, fitSize, Kicker, body, W, WText } from '../parts';
import { ease, mix, seg, squash, useCountUp, useHapticMarks, useSoundMarks } from '../timeline';
import { keepShortWords } from '../czech';
import { topShare, type CardProps } from './shared';

const FIRST_DROP = 220;
const DROP_WINDOW = 930;
const FALL_MS = 260;
const SETTLE_MS = 200;
const MAX_COASTER = 44;
const GAP = 4;
/** Past this many coasters the taps would blur into a rattle, so only some of them sound. */
const MAX_TAPS = 14;

type Drop = { day: number; level: number; start: number };

/** Day by day, bottom up; the most frequent day comes last. */
export function dropOrder(byWeekday: number[], topWeekday: number): Drop[] {
  const days = [0, 1, 2, 3, 4, 5, 6].filter((d) => d !== topWeekday).concat(topWeekday);
  const total = byWeekday.reduce((a, b) => a + b, 0);
  const step = Math.min(140, DROP_WINDOW / Math.max(1, total));
  const drops: Drop[] = [];
  for (const day of days) for (let level = 0; level < byWeekday[day]; level++) drops.push({ day, level, start: FIRST_DROP + drops.length * step });
  return drops;
}

/** Returned as the same object every frame, so a coaster that has landed is not sent to the native view again. */
const LANDED = { opacity: 1, transform: [{ translateY: 0 }, { perspective: 500 }, { rotateX: '0deg' }, { scaleY: 1 }, { scaleX: 1 }] };

function Coaster({ t, drop, size, x, y, fall, color }: { t: SharedValue<number>; drop: Drop; size: number; x: number; y: number; fall: number; color: string }) {
  const animated = useAnimatedStyle(() => {
    if (t.value <= drop.start) return { opacity: 0 };
    if (t.value >= drop.start + FALL_MS + SETTLE_MS) return LANDED;
    const p = seg(t.value, drop.start, FALL_MS, ease.in);
    const k = seg(t.value, drop.start + FALL_MS, SETTLE_MS, ease.linear);
    const squash = Math.sin(Math.PI * k) * (1 - k) * 0.32;
    const flip = mix(drop.level % 2 === 0 ? 200 : -200, 0, seg(t.value, drop.start, FALL_MS, ease.outSoft));
    return {
      opacity: seg(t.value, drop.start, 60, ease.linear),
      transform: [{ translateY: mix(-fall, 0, p) + (size * squash) / 2 }, { perspective: 500 }, { rotateX: `${flip}deg` }, { scaleY: 1 - squash }, { scaleX: 1 + squash * 0.6 }],
    };
  });
  return <Animated.View style={[{ position: 'absolute', left: x, top: y, width: size, height: size, borderRadius: size / 2, backgroundColor: color }, animated]} />;
}

/** The last coaster on the busiest day lands and sends a ring out over the table. */
function Ripple({ t, at, size, x, y }: { t: SharedValue<number>; at: number; size: number; x: number; y: number }) {
  const animated = useAnimatedStyle(() => {
    const p = seg(t.value, at, 560, ease.out);
    if (p <= 0 || p >= 1) return { opacity: 0 };
    return { opacity: 0.9 * (1 - p), transform: [{ scale: mix(1, 3.4, p) }] };
  });
  return <Animated.View pointerEvents="none" style={[{ position: 'absolute', left: x, top: y, width: size, height: size, borderRadius: size / 2, borderWidth: 2.5, borderColor: W.yellow }, animated]} />;
}

function DayLabel({ t, label, top, at }: { t: SharedValue<number>; label: string; top: boolean; at: number }) {
  const animated = useAnimatedStyle(() => ({
    color: top ? interpolateColor(seg(t.value, at, 160, ease.out), [0, 1], [W.paperSoft, W.yellow]) : W.paperSoft,
  }));
  return <Animated.Text allowFontScaling={false} style={[body(14, W.paperSoft, 0.5), { width: '100%', textAlign: 'center' }, animated]}>{label}</Animated.Text>;
}

function Week({ t, byWeekday, topWeekday }: { t: SharedValue<number>; byWeekday: number[]; topWeekday: number }) {
  const [box, setBox] = useState({ w: 0, h: 0 });
  const onLayout = (e: LayoutChangeEvent) => setBox({ w: e.nativeEvent.layout.width, h: e.nativeEvent.layout.height });
  const drops = useMemo(() => dropOrder(byWeekday, topWeekday), [byWeekday, topWeekday]);
  const tallest = Math.max(1, ...byWeekday);
  const col = box.w / 7;
  const size = Math.max(6, Math.min(MAX_COASTER, col - 8, (box.h - (tallest - 1) * GAP) / tallest));
  const marks = useMemo(() => (drops.length <= 20 ? drops.map((d) => d.start + FALL_MS) : []), [drops]);
  useHapticMarks(t, marks, 'tick');
  const topLanding = (drops.find((d) => d.day === topWeekday)?.start ?? 0) + FALL_MS;
  const crown = drops[drops.length - 1];
  useHapticMarks(t, crown ? [crown.start + FALL_MS] : [], 'hit');
  const taps = useMemo(() => {
    const landings = drops.slice(0, -1).map((d) => d.start + FALL_MS);
    const every = Math.ceil(landings.length / MAX_TAPS);
    return landings.filter((_, i) => i % every === 0);
  }, [drops]);
  useSoundMarks(t, taps, 'coaster');
  useSoundMarks(t, crown ? [crown.start + FALL_MS - 10] : [], 'thud');
  const crownY = crown ? box.h - (crown.level + 1) * size - crown.level * GAP : 0;

  return (
    <View style={{ flex: 1 }}>
      <View style={{ flex: 1 }} onLayout={onLayout}>
        {box.w > 0 ? (
          <>
            <Svg width={box.w} height={box.h} style={{ position: 'absolute' }}>
              {byWeekday.map((n, day) =>
                n === 0 ? (
                  <Circle key={day} cx={col * day + col / 2} cy={box.h - size / 2} r={size / 2 - 1} stroke={W.paperSoft} strokeOpacity={0.6} strokeWidth={1.5} strokeDasharray={[3, 4]} fill="none" />
                ) : null,
              )}
            </Svg>
            <View style={{ position: 'absolute', left: 0, top: 0, width: box.w, height: box.h, overflow: 'hidden' }}>
              {drops.map((d, i) => {
                const y = box.h - (d.level + 1) * size - d.level * GAP;
                return <Coaster key={i} t={t} drop={d} size={size} x={col * d.day + (col - size) / 2} y={y} fall={120} color={d.day === topWeekday ? W.yellow : W.paper} />;
              })}
            </View>
            {crown ? <Ripple t={t} at={crown.start + FALL_MS} size={size} x={col * crown.day + (col - size) / 2} y={crownY} /> : null}
          </>
        ) : null}
      </View>
      <View style={{ height: 3, backgroundColor: W.paper, marginTop: 8 }} />
      <View style={{ flexDirection: 'row', marginTop: 12 }}>
        {tr.nv.wrapped.evenings.weekdays.map((label, day) => (
          <View key={label} style={{ flex: 1 }}>
            <DayLabel t={t} label={label} top={day === topWeekday} at={topLanding} />
          </View>
        ))}
      </View>
    </View>
  );
}

export function EveningsCard({ data, t }: CardProps) {
  const evenings = data.evenings!;
  const rank = data.compare?.evenings ?? null;
  const [width, setWidth] = useState(0);
  const drops = useMemo(() => dropOrder(evenings.byWeekday, evenings.topWeekday), [evenings.byWeekday, evenings.topWeekday]);
  const lastLanding = (drops[drops.length - 1]?.start ?? FIRST_DROP) + FALL_MS;
  const firstLanding = FIRST_DROP + FALL_MS;
  const shown = Math.max(1, useCountUp(t, evenings.count, firstLanding - 1, Math.max(1, lastLanding - firstLanding + 1), ease.linear));
  const digits = String(evenings.count).length;
  const numberSize = fitSize(width, digits, DISPLAY_DIGIT, digits === 1 ? 250 : digits === 2 ? 200 : 150, 80);
  const title = tr.nv.wrapped.evenings.title(shown);
  const longest = Math.max(...[1, 2, 5].map((n) => tr.nv.wrapped.evenings.title(n).length));
  const titleSize = fitSize(width, longest, DISPLAY_UPPER, 36, 22);
  const slam = useAnimatedStyle(() => {
    const s = squash(t.value, lastLanding, 320, 0.07);
    return { transform: [{ scaleX: 1 + s }, { scaleY: 1 - s }] };
  });

  return (
    <View style={{ flex: 1 }} onLayout={(e) => setWidth(e.nativeEvent.layout.width)}>
      <Kicker t={t} surface="ink">
        {tr.nv.wrapped.evenings.kicker}
      </Kicker>
      <Appear t={t} start={firstLanding - 100} duration={260} dy={16} style={{ marginTop: 12 }}>
        <Animated.View style={[{ alignSelf: 'flex-start', transformOrigin: 'left bottom' }, slam]}>
          <WText numberOfLines={1} style={display(numberSize, W.yellow, 1)}>
            {shown}
          </WText>
        </Animated.View>
        <WText numberOfLines={1} style={display(titleSize, W.paper, DISPLAY_ACCENTED_LINE)}>
          {title}
        </WText>
      </Appear>
      <View style={{ flex: 1, minHeight: 120, marginTop: 24 }}>
        <Week t={t} byWeekday={evenings.byWeekday} topWeekday={evenings.topWeekday} />
      </View>
      <Appear t={t} start={lastLanding + 70} duration={300} dy={10} style={{ marginTop: 22 }}>
        <WText style={display(28, W.paper, 1.15)}>{tr.nv.wrapped.evenings.day(evenings.topWeekday)}</WText>
      </Appear>
      <Appear t={t} start={lastLanding + 180} duration={300} dy={8} style={{ marginTop: 14 }}>
        <WText style={body(15, W.paperSoft, 1.2)}>{keepShortWords(tr.nv.wrapped.evenings.month(evenings.topMonth))}</WText>
      </Appear>
      {rank ? (
        <Appear t={t} start={lastLanding + 250} duration={300} dy={8} style={{ marginTop: 6 }}>
          <WText style={body(15, W.yellow, 1.2)}>{keepShortWords(tr.nv.wrapped.compare.evenings(topShare(rank.topPercent)))}</WText>
        </Appear>
      ) : null}
    </View>
  );
}
