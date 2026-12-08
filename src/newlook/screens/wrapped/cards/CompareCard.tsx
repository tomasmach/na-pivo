import React, { useMemo, useState } from 'react';
import { View } from 'react-native';
import Animated, { useAnimatedStyle, type SharedValue } from 'react-native-reanimated';
import Svg, { Circle, Rect } from 'react-native-svg';

import { t as tr } from '@/i18n';

import { keepShortWords } from '../czech';
import { Appear, ARCHIVO_DIGIT, archivo, Kicker, mono, Rule, W, WText } from '../parts';
import { seeded } from '../tally';
import { ease, mix, seg, squash, useHapticMarks, useSoundMarks } from '../timeline';
import { belowShare, topShare, whole, type CardProps } from './shared';

const LINE_AT = 120;
const LINE_MS = 420;
const LABELS_AT = LINE_AT + LINE_MS - 80;
const BUBBLES_AT = 200;
const DROP_AT = 560;
const DROP_MS = 280;
const LANDED = DROP_AT + DROP_MS;
const SQUASH_MS = 320;

/** The card runs edge to edge past its 20-point margins, and the foam up past the stories bar. */
const BLEED = 20;
const FOAM = 72;
const FOAM_ABOVE = 600;
const LINE = 7;
const LABEL = mono(13, W.ink, 2);

const MAX_SIZE = 200;
const COMMA = 0.333;
const PERCENT = 1;
const GAP = 0.1;

/** The biggest Archivo Black size at which "0,4 %" still fits on one line. */
function heroSize(width: number, top: string): number {
  if (width <= 0) return MAX_SIZE;
  let em = GAP + PERCENT;
  for (const ch of top) em += /\d/.test(ch) ? ARCHIVO_DIGIT : COMMA;
  return Math.min(MAX_SIZE, Math.floor(width / em));
}

/** The head of foam: paper from the top of the screen down to a bubbly edge under the heading. */
function Foam({ width }: { width: number }) {
  const w = width + 2 * BLEED;
  const { edge, bubbles } = useMemo(() => {
    const random = seeded(4);
    const edge: [number, number, number][] = [];
    for (let x = -10; x < w + 20; ) {
      const r = 13 + random() * 11;
      edge.push([x, FOAM_ABOVE + FOAM - r * 0.35, r]);
      x += r * 1.45;
    }
    const bubbles = Array.from({ length: 9 }, () => [w * (0.55 + random() * 0.4), FOAM_ABOVE + 6 + random() * (FOAM - 34), 2 + random() * 3] as const);
    return { edge, bubbles };
  }, [w]);
  return (
    <Svg pointerEvents="none" width={w} height={FOAM_ABOVE + FOAM + 20} style={{ position: 'absolute', left: -BLEED, top: -FOAM_ABOVE }}>
      <Rect x={0} y={0} width={w} height={FOAM_ABOVE + FOAM - 8} fill={W.paper} />
      {edge.map(([cx, cy, r], i) => (
        <Circle key={i} cx={cx} cy={cy} r={r} fill={W.paper} />
      ))}
      {bubbles.map(([cx, cy, r], i) => (
        <Circle key={`b${i}`} cx={cx} cy={cy} r={r} fill="none" stroke={W.ink} strokeOpacity={0.2} strokeWidth={1.5} />
      ))}
    </Svg>
  );
}

const RISING = Array.from({ length: 7 }, (_, i) => {
  const random = seeded(7 + i);
  const y = random();
  return { right: 6 + random() * 70, bottom: 14 + (1 - y) * 96, r: 2 + y * 5 * (0.4 + 0.6 * random()) };
}).sort((a, b) => a.bottom - b.bottom);

/** A few bubbles rising in the beer towards the line, printed from the bottom up. */
function Bubbles({ t }: { t: SharedValue<number> }) {
  return (
    <View pointerEvents="none" style={{ position: 'absolute', right: 0, top: 0, bottom: 0, width: 90, overflow: 'hidden' }}>
      {RISING.map((b, i) => (
        <Appear key={i} t={t} start={BUBBLES_AT + i * 55} duration={260} dy={14} style={{ position: 'absolute', right: b.right, bottom: b.bottom }}>
          <View style={{ width: 2 * b.r, height: 2 * b.r, borderRadius: b.r, borderWidth: 2, borderColor: W.ink }} />
        </Appear>
      ))}
    </View>
  );
}

const HIDDEN = { opacity: 0 };
const REST = { opacity: 1, transform: [{ translateY: 0 }, { scaleX: 1 }, { scaleY: 1 }] };

/**
 * Ty a ostatní: the whole card is a glass seen up close. Foam on top, beer below,
 * the cejch drawn across it. The person's share sits above the line, everyone else
 * under it.
 */
export function CompareCard({ data, t, story }: CardProps) {
  const rank = data.compare!.beers!;
  const top = topShare(rank.topPercent);
  const [width, setWidth] = useState(0);
  const size = heroSize(width, top);
  useHapticMarks(t, [LANDED], 'hit');
  useSoundMarks(t, [LANDED - 20], 'thud');
  const drop = useAnimatedStyle(() => {
    if (t.value < DROP_AT) return HIDDEN;
    if (t.value >= LANDED + SQUASH_MS) return REST;
    const s = squash(t.value, LANDED, SQUASH_MS, 0.06);
    return { opacity: 1, transform: [{ translateY: mix(-56, 0, seg(t.value, DROP_AT, DROP_MS, ease.in)) }, { scaleX: 1 + s }, { scaleY: 1 - s }] };
  });
  return (
    <View style={{ flex: 1, overflow: story ? 'hidden' : 'visible' }} onLayout={(e) => setWidth(e.nativeEvent.layout.width)}>
      {width > 0 && !story ? <Foam width={width} /> : null}
      <Kicker t={t} surface="yellow">
        {tr.nv.wrapped.compare.kicker}
      </Kicker>
      <Animated.View accessible accessibilityLabel={tr.nv.wrapped.compare.top(top)} style={[{ marginTop: FOAM + 6, alignSelf: 'flex-start', transformOrigin: 'left bottom' }, drop]}>
        <WText style={archivo(44, W.ink)}>{tr.nv.wrapped.compare.topWord}</WText>
        <View style={{ flexDirection: 'row', marginTop: 4 }}>
          <WText style={archivo(size, W.ink, 0.98)}>{top}</WText>
          <WText style={[archivo(size, W.ink, 0.98), { marginLeft: size * GAP }]}>%</WText>
        </View>
      </Animated.View>
      <View style={{ flex: 1 }}>
        <Bubbles t={t} />
      </View>
      <Appear t={t} start={LABELS_AT} duration={240} dy={6}>
        <WText style={LABEL}>{tr.nv.wrapped.compare.you}</WText>
      </Appear>
      <View style={{ marginHorizontal: -BLEED, marginTop: 10 }}>
        <Rule t={t} start={LINE_AT} duration={LINE_MS} color={W.ink} height={LINE} />
      </View>
      <Appear t={t} start={LABELS_AT + 60} duration={240} dy={-6} style={{ marginTop: 10 }}>
        <WText style={LABEL}>{keepShortWords(tr.nv.wrapped.compare.below(belowShare(rank.topPercent)))}</WText>
      </Appear>
      <View style={{ flex: 1 }} />
      <Appear t={t} start={LANDED + 120} duration={300} dy={10}>
        <WText style={archivo(34, W.ink, 1.12)}>{tr.nv.wrapped.compare.title}</WText>
      </Appear>
      <Appear t={t} start={LANDED + 280} duration={300} dy={8} style={{ marginTop: 12 }}>
        <WText style={mono(15, W.ink, 1.2)}>{keepShortWords(tr.nv.wrapped.compare.beers(data.beers, top, rank.people, whole(rank.people)))}</WText>
      </Appear>
    </View>
  );
}
