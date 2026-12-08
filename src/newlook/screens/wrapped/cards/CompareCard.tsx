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
const LABEL_AT = LINE_AT + LINE_MS - 20;
const BUBBLES_AT = 200;
const DROP_AT = 560;
const DROP_MS = 280;
const LANDED = DROP_AT + DROP_MS;
const SQUASH_MS = 320;

/** The card runs edge to edge past its 20-point margins, and the foam up past the stories bar. The story image clips the wider bleed at its own edges. */
const BLEED = 20;
const STORY_BLEED = 120;
const FOAM = 72;
const FOAM_ABOVE = 600;
const LINE = 7;
const LABEL = mono(13, W.ink, 2);

const MAX_SIZE = 200;
const COMMA = 0.333;
const PERCENT = 1;
const GAP = 0.1;
const HERO_LINE = 0.98;
/** Space under the digits in their line: Archivo Black descends 0.21 em, and the 0.108 em the tighter line drops is taken half from each side. */
const UNDER_DIGITS = 0.21 - (1.088 - HERO_LINE) / 2;
const ON_LINE = 8;
/** Heights around the share that do not change with it: heading, foam, "TOP", and the line with its label. */
const ABOVE_SHARE = 20 + FOAM + 6 + 44 + 4;
const LINE_ROWS = ON_LINE + LINE + 10 + LABEL.lineHeight!;
const MIN_BEER = 16;

/** The biggest Archivo Black size at which "0,4 %" stays on one line and the card still fits a short phone. */
function heroSize(width: number, height: number, bottom: number, top: string): number {
  if (width <= 0) return MAX_SIZE;
  let em = GAP + PERCENT;
  for (const ch of top) em += /\d/.test(ch) ? ARCHIVO_DIGIT : COMMA;
  const byHeight = height > 0 && bottom > 0 ? (height - ABOVE_SHARE - LINE_ROWS - bottom - MIN_BEER) / (HERO_LINE - UNDER_DIGITS) : MAX_SIZE;
  return Math.max(48, Math.floor(Math.min(MAX_SIZE, width / em, byHeight)));
}

/** The head of foam: paper from the top of the screen down to a bubbly edge under the heading, over the share as it drops. */
function Foam({ width, bleed }: { width: number; bleed: number }) {
  const w = width + 2 * bleed + 2;
  const edge = useMemo(() => {
    const random = seeded(4);
    const circles: [number, number, number][] = [];
    for (let x = -10; x < w + 20; ) {
      const r = 13 + random() * 11;
      circles.push([x, FOAM_ABOVE + FOAM - r * 0.35, r]);
      x += r * 1.45;
    }
    return circles;
  }, [w]);
  return (
    <Svg pointerEvents="none" width={w} height={FOAM_ABOVE + FOAM + 20} style={{ position: 'absolute', left: -bleed - 1, top: -FOAM_ABOVE, zIndex: 1 }}>
      <Rect x={0} y={0} width={w} height={FOAM_ABOVE + FOAM - 8} fill={W.paper} />
      {edge.map(([cx, cy, r], i) => (
        <Circle key={i} cx={cx} cy={cy} r={r} fill={W.paper} />
      ))}
    </Svg>
  );
}

/** One column of bubbles under the line, growing and spreading out as they rise, as bubbles in a glass do. */
const RISING = [
  { right: 60, top: 10, r: 6 },
  { right: 66, top: 42, r: 5 },
  { right: 61, top: 68, r: 4 },
  { right: 65, top: 89, r: 3.2 },
  { right: 62, top: 106, r: 2.6 },
  { right: 64, top: 120, r: 2 },
].reverse();

/** Printed from the bottom up, as if each had just risen. Only the bubbles that fit whole under the line are drawn. */
function Bubbles({ t }: { t: SharedValue<number> }) {
  const [height, setHeight] = useState(0);
  return (
    <View pointerEvents="none" style={{ position: 'absolute', right: 0, top: 0, bottom: 0, width: 110 }} onLayout={(e) => setHeight(e.nativeEvent.layout.height)}>
      {RISING.filter((b) => b.top + b.r + 2 <= height).map((b, i) => (
        <Appear key={i} t={t} start={BUBBLES_AT + i * 55} duration={260} dy={14} style={{ position: 'absolute', right: b.right - b.r, top: b.top - b.r }}>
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
 * the cejch drawn across it. The person's share lands on the line, everyone else
 * is under it.
 */
export function CompareCard({ data, t, story }: CardProps) {
  const rank = data.compare!.beers!;
  const top = topShare(rank.topPercent);
  const [box, setBox] = useState({ width: 0, height: 0 });
  const [bottom, setBottom] = useState(0);
  const size = heroSize(box.width, box.height, bottom, top);
  useHapticMarks(t, [LANDED], 'hit');
  useSoundMarks(t, [LANDED - 20], 'thud');
  const drop = useAnimatedStyle(() => {
    if (t.value < DROP_AT) return HIDDEN;
    if (t.value >= LANDED + SQUASH_MS) return REST;
    const s = squash(t.value, LANDED, SQUASH_MS, 0.06);
    return { opacity: 1, transform: [{ translateY: mix(-56, 0, seg(t.value, DROP_AT, DROP_MS, ease.in)) }, { scaleX: 1 + s }, { scaleY: 1 - s }] };
  });
  const bleed = story ? STORY_BLEED : BLEED;
  return (
    <View style={{ flex: 1 }} onLayout={(e) => setBox({ width: e.nativeEvent.layout.width, height: e.nativeEvent.layout.height })}>
      {box.width > 0 ? <Foam width={box.width} bleed={bleed} /> : null}
      <View style={{ zIndex: 2 }}>
        <Kicker t={t} surface="yellow">
          {tr.nv.wrapped.compare.kicker}
        </Kicker>
      </View>
      <Animated.View accessible accessibilityLabel={tr.nv.wrapped.compare.top(top)} style={[{ marginTop: FOAM + 6, alignSelf: 'flex-start', transformOrigin: 'left bottom' }, drop]}>
        <WText style={archivo(44, W.ink)}>{tr.nv.wrapped.compare.topWord}</WText>
        <View style={{ flexDirection: 'row', marginTop: 4, marginBottom: -Math.round(size * UNDER_DIGITS) }}>
          <WText style={archivo(size, W.ink, HERO_LINE)}>{top}</WText>
          <WText style={[archivo(size, W.ink, HERO_LINE), { marginLeft: size * GAP }]}>%</WText>
        </View>
      </Animated.View>
      <View style={{ marginHorizontal: -bleed, marginTop: ON_LINE }}>
        <Rule t={t} start={LINE_AT} duration={LINE_MS} color={W.ink} height={LINE} />
        <Appear t={t} start={LINE_AT + LINE_MS - 40} duration={160} dy={-4} style={{ position: 'absolute', right: bleed + 34, top: LINE - 1 }}>
          <View style={{ width: 4, height: 16, backgroundColor: W.ink }} />
        </Appear>
      </View>
      <Appear t={t} start={LABEL_AT} duration={240} dy={-6} style={{ marginTop: 10 }}>
        <WText style={LABEL}>{keepShortWords(tr.nv.wrapped.compare.below(belowShare(rank.topPercent)))}</WText>
      </Appear>
      <View style={{ flex: 1 }}>
        <Bubbles t={t} />
      </View>
      <View onLayout={(e) => setBottom(e.nativeEvent.layout.height)}>
        <Appear t={t} start={LANDED + 120} duration={300} dy={10}>
          <WText style={archivo(34, W.ink, 1.12)}>{tr.nv.wrapped.compare.title}</WText>
        </Appear>
        <Appear t={t} start={LANDED + 280} duration={300} dy={8} style={{ marginTop: 12 }}>
          <WText style={mono(15, W.ink, 1.2)}>{keepShortWords(tr.nv.wrapped.compare.beers(data.beers, top, rank.people, whole(rank.people)))}</WText>
        </Appear>
      </View>
    </View>
  );
}
