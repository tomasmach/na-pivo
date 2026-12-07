import React, { useMemo, useState } from 'react';
import { Platform, StyleSheet, View, type StyleProp, type TextLayoutEvent, type TextStyle } from 'react-native';
import Animated, { useAnimatedProps, useAnimatedStyle, type SharedValue } from 'react-native-reanimated';
import Svg, { Path } from 'react-native-svg';

import { t as tr } from '@/i18n';

import { HAND_FONT } from '../../../theme';
import { Appear, DashLine, Kicker, type Speck, Specks, W, WText } from '../parts';
import { seeded } from '../tally';
import { ease, seg, useSoundMarks } from '../timeline';
import { keepShortWords } from '../czech';
import { topShare, type CardProps } from './shared';

const AnimatedPath = Animated.createAnimatedComponent(Path);

const NAME_AT = 90;
const NAME_MS = 760;
const UNDERLINE_MS = 260;
const COUNT_MS = 300;
/** Caveat leans right; the clip keeps room for the overhang. */
const overhang = (style: StyleProp<TextStyle>) => Math.round((StyleSheet.flatten(style)?.fontSize ?? 36) * 0.25);

function chalk(size: number, color: string = W.chalk, lineHeight = 1.05): TextStyle {
  return {
    fontFamily: HAND_FONT,
    fontSize: size,
    color,
    lineHeight: Math.round(size * lineHeight),
    textShadowColor: '#F2F0EA33',
    textShadowRadius: 2,
    ...(Platform.OS === 'android' ? { includeFontPadding: false } : null),
  };
}

/** Text that appears as if written left to right with chalk. */
function ChalkWrite({ t, start, duration, style, children }: { t: SharedValue<number>; start: number; duration: number; style: StyleProp<TextStyle>; children: React.ReactNode }) {
  const [width, setWidth] = useState(0);
  const room = width + overhang(style);
  const clip = useAnimatedStyle(() => ({ width: room * seg(t.value, start, duration, ease.chalk) }));
  return (
    <View style={{ alignSelf: 'flex-start' }}>
      <WText style={[style, { opacity: 0 }]} numberOfLines={1} onLayout={(e) => setWidth(e.nativeEvent.layout.width)}>
        {children}
      </WText>
      <Animated.View style={[{ position: 'absolute', left: 0, top: 0, bottom: 0, overflow: 'hidden' }, clip]}>
        <WText style={[style, { width: room }]} numberOfLines={1}>
          {children}
        </WText>
      </Animated.View>
    </View>
  );
}

/** A hand-drawn wobble under the name, drawn from the left. */
function ChalkUnderline({ t, start, width }: { t: SharedValue<number>; start: number; width: number }) {
  const d = useMemo(() => {
    const y = 8;
    const segments = 6;
    let path = `M 2 ${y + 1}`;
    for (let i = 1; i <= segments; i++) {
      const x = 2 + ((width - 4) * i) / segments;
      const wobble = i % 2 === 0 ? -1.6 : 1.4;
      path += ` Q ${x - (width - 4) / segments / 2} ${y + wobble} ${x} ${y + (i === segments ? -2 : 0)}`;
    }
    return path;
  }, [width]);
  const length = width * 1.02;
  const animatedProps = useAnimatedProps(() => {
    const p = seg(t.value, start, UNDERLINE_MS, ease.inOut);
    return { strokeDashoffset: length * (1 - p), opacity: p > 0 ? 1 : 0 };
  });
  return (
    <Svg width={width} height={16}>
      <AnimatedPath d={d} stroke={W.yellow} strokeWidth={5} strokeLinecap="round" fill="none" strokeDasharray={[length, length]} animatedProps={animatedProps} />
    </Svg>
  );
}

/**
 * Dust that comes off the chalk as it writes `width` points of text between
 * `start` and `start + duration`, falling slowly from the line it was written on.
 */
function chalkDust(seed: number, start: number, duration: number, width: number, top: number, height: number, count: number): Speck[] {
  const random = seeded(seed);
  return Array.from({ length: count }, (_, i) => {
    const k = (i + random() * 0.8) / count;
    return {
      at: start + duration * k,
      x: width * ease.chalk(k) + (random() - 0.5) * 10,
      y: top + height * (0.35 + random() * 0.55),
      vx: (random() - 0.5) * 60,
      vy: -20 + random() * 50,
      size: 2.5 + random() * 1.8,
      life: 520 + random() * 520,
    };
  });
}

/** Each line of the name gets a share of the writing time by its length. */
function writingTimes(lines: { text: string }[]): { at: number; duration: number }[] {
  const totalChars = Math.max(1, lines.reduce((n, l) => n + l.text.length, 0));
  let cursor = NAME_AT;
  return lines.map((l) => {
    const duration = Math.max(180, (NAME_MS * l.text.length) / totalChars);
    const at = cursor;
    cursor += duration;
    return { at, duration };
  });
}

const NOTE_MS = 280;
const RING_MS = 260;

/** A side note chalked under the count and circled, as a barman marks a record on the board. */
function FansNote({ t, start, text }: { t: SharedValue<number>; start: number; text: string }) {
  const [box, setBox] = useState({ w: 0, h: 0 });
  const { d, length } = useMemo(() => {
    const cx = box.w / 2;
    const cy = box.h / 2;
    const rx = box.w / 2 - 3;
    const ry = box.h / 2 - 3;
    return {
      d: `M ${cx - rx} ${cy + 2} C ${cx - rx} ${cy - ry * 1.1}, ${cx + rx} ${cy - ry * 1.1}, ${cx + rx} ${cy} C ${cx + rx} ${cy + ry * 1.15}, ${cx - rx * 0.9} ${cy + ry * 1.1}, ${cx - rx * 0.86} ${cy - ry * 0.35}`,
      length: Math.PI * (rx + ry) * 1.2,
    };
  }, [box.w, box.h]);
  const ring = useAnimatedProps(() => {
    const p = seg(t.value, start + NOTE_MS, RING_MS, ease.inOut);
    return { strokeDashoffset: length * (1 - p), opacity: p > 0 ? 1 : 0 };
  });
  return (
    <View style={{ alignSelf: 'flex-start', marginTop: 8, marginLeft: 14, paddingHorizontal: 16, paddingVertical: 8 }} onLayout={(e) => setBox({ w: e.nativeEvent.layout.width, h: e.nativeEvent.layout.height })}>
      <ChalkWrite t={t} start={start} duration={NOTE_MS} style={chalk(32, W.yellow)}>
        {text}
      </ChalkWrite>
      {box.w > 0 ? (
        <Svg width={box.w} height={box.h} style={{ position: 'absolute', left: 0, top: 0 }}>
          <AnimatedPath d={d} stroke={W.yellow} strokeWidth={3.5} strokeLinecap="round" fill="none" strokeDasharray={[length, length]} animatedProps={ring} />
        </Svg>
      ) : null}
    </View>
  );
}

function MenuRow({ t, start, name, count }: { t: SharedValue<number>; start: number; name: string; count: string }) {
  const leader = useAnimatedStyle(() => ({ transform: [{ scaleX: seg(t.value, start + 100, 200, ease.out) }] }));
  return (
    <View style={{ flexDirection: 'row', alignItems: 'flex-end', gap: 10 }}>
      <View style={{ flexShrink: 1 }}>
        <ChalkWrite t={t} start={start} duration={220} style={chalk(36)}>
          {name}
        </ChalkWrite>
      </View>
      <Animated.View style={[{ flex: 1, minWidth: 24, marginBottom: 11, transformOrigin: 'left' }, leader]}>
        <DashLine color="#F2F0EA80" dash={[2, 7]} width={2.5} />
      </Animated.View>
      <Appear t={t} start={start + 200} duration={140} dy={0}>
        <WText style={chalk(36)}>{count}</WText>
      </Appear>
    </View>
  );
}

export function BeerCard({ data, t, story }: CardProps) {
  const beer = data.beer!;
  const beerName = keepShortWords(beer.name);
  const fans = data.compare?.beerFans ?? null;
  const [lines, setLines] = useState<{ text: string; width: number; y: number; height: number }[] | null>(null);
  const [countBox, setCountBox] = useState({ w: 0, h: 0 });
  const [boxWidth, setBoxWidth] = useState(0);
  const nameSize = beer.name.length > 16 ? 50 : story ? 80 : 104;
  const countSize = story || beer.count >= 100 ? 150 : beer.count >= 10 ? 170 : 200;

  const onNameLayout = (e: TextLayoutEvent) => setLines(e.nativeEvent.lines.map((l) => ({ text: l.text.trimEnd(), width: l.width, y: l.y, height: l.height })));
  const lineTimes = useMemo(() => writingTimes(lines ?? []), [lines]);
  const nameDone = NAME_AT + NAME_MS;
  const underlineWidth = Math.min(boxWidth, Math.max(80, ...(lines ?? []).map((l) => l.width)) + 24);
  const countAt = nameDone + UNDERLINE_MS - 60;
  const menuAt = countAt + COUNT_MS - 40;

  const nameDust = useMemo(
    () => (lines ?? []).flatMap((l, i) => chalkDust(31 + i, lineTimes[i].at, lineTimes[i].duration, l.width, l.y, l.height, Math.min(48, 14 + l.text.length * 4))),
    [lines, lineTimes],
  );
  const countDust = useMemo(() => chalkDust(97, countAt, COUNT_MS, countBox.w, 0, countBox.h, 28), [countAt, countBox.w, countBox.h]);

  const menuDone = menuAt + 60 + (beer.others.length + (beer.rest ? 1 : 0)) * 90 + 220;
  useSoundMarks(t, [NAME_AT, countAt, menuAt], 'chalk');
  useSoundMarks(t, [nameDone, countAt + COUNT_MS, menuDone], 'chalk', 'stop');

  const rows = [...beer.others.map((o) => ({ name: o.name, count: tr.nv.wrapped.beer.times(o.count) }))];
  if (beer.rest) rows.push({ name: tr.nv.wrapped.beer.rest(beer.rest.kinds), count: tr.nv.wrapped.beer.times(beer.rest.count) });

  return (
    <View style={{ flex: 1 }} onLayout={(e) => setBoxWidth(e.nativeEvent.layout.width)}>
      <Kicker t={t} surface="board">
        {tr.nv.wrapped.beer.kicker}
      </Kicker>
      <View style={{ marginTop: 22 }}>
        <WText style={[chalk(nameSize), { position: 'absolute', opacity: 0, left: 0, right: 0 }]} onTextLayout={onNameLayout}>
          {beerName}
        </WText>
        {lines?.map((line, i) => (
          <ChalkWrite key={i} t={t} start={lineTimes[i].at} duration={lineTimes[i].duration} style={chalk(nameSize)}>
            {line.text}
          </ChalkWrite>
        ))}
        {lines ? (
          <View style={{ marginTop: 2 }}>
            <ChalkUnderline t={t} start={nameDone} width={underlineWidth} />
          </View>
        ) : null}
        <Specks t={t} specks={nameDust} color="#F2F0EAE6" gravity={260} />
      </View>
      <View style={{ flex: 1, justifyContent: 'center', minHeight: countSize * 0.9 }}>
        <View style={{ flexDirection: 'row', alignItems: 'flex-end', paddingLeft: 8 }}>
          <View onLayout={(e) => setCountBox({ w: e.nativeEvent.layout.width, h: e.nativeEvent.layout.height })}>
            <ChalkWrite t={t} start={countAt} duration={COUNT_MS} style={chalk(countSize, W.yellow, 1)}>
              {beer.count}
            </ChalkWrite>
            <Specks t={t} specks={countDust} color="#FFC400E6" gravity={300} />
          </View>
          <Appear t={t} start={countAt + COUNT_MS - 40} duration={200} dy={0} style={{ flex: 1, marginLeft: 12, marginBottom: countSize * 0.14 }}>
            <WText numberOfLines={1} adjustsFontSizeToFit minimumFontScale={0.7} style={chalk(36)}>
              {tr.nv.wrapped.beer.of(beer.total)}
            </WText>
          </Appear>
        </View>
        {fans ? <FansNote t={t} start={countAt + COUNT_MS + 40} text={tr.nv.wrapped.compare.beerFans(topShare(fans.topPercent))} /> : null}
      </View>
      {rows.length > 0 ? (
        <View style={{ gap: 6 }}>
          <ChalkWrite t={t} start={menuAt} duration={160} style={chalk(30)}>
            {tr.nv.wrapped.beer.more}
          </ChalkWrite>
          {rows.map((row, i) => (
            <MenuRow key={row.name} t={t} start={menuAt + 60 + i * 90} name={row.name} count={row.count} />
          ))}
        </View>
      ) : null}
    </View>
  );
}
