import React, { useState } from 'react';
import { View } from 'react-native';
import Animated, { useAnimatedStyle, type SharedValue } from 'react-native-reanimated';
import Svg, { Polygon } from 'react-native-svg';

import { t as tr } from '@/i18n';

import { DISPLAY_ACCENTED_LINE, display, DashLine, Halftone, Kicker, body, W, WText } from '../parts';
import { ease, mix, seg, squash, useHapticMarks, useSoundMarks } from '../timeline';
import { keepShortWords } from '../czech';
import { dayFull, topShare, type CardProps } from './shared';

const FEED_AT = 80;
const FEED_MS = 900;
const FEED_BURSTS = 5;
const TEAR_MS = 300;
const PRINT_AT = FEED_AT + FEED_MS + TEAR_MS - 80;
const PRINT_MS = 300;
const TOOTH = 9;

/** A thermal printer feeds paper in short pushes with a hitch between them. */
export function feed(p: number): number {
  'worklet';
  if (p >= 1) return 1;
  const scaled = p * FEED_BURSTS;
  const burst = Math.floor(scaled);
  const within = Math.min(1, (scaled - burst) * 1.35);
  return (burst + (1 - Math.pow(1 - within, 2))) / FEED_BURSTS;
}

function Teeth({ width, color, flip }: { width: number; color: string; flip?: boolean }) {
  const count = Math.max(4, Math.round(width / (TOOTH * 2)));
  const step = width / count;
  const points: string[] = [`0,${flip ? 0 : TOOTH}`];
  for (let i = 0; i < count; i++) {
    points.push(`${i * step + step / 2},${flip ? TOOTH : 0}`, `${(i + 1) * step},${flip ? 0 : TOOTH}`);
  }
  points.push(`${width},${flip ? 0 : TOOTH}`);
  return (
    <Svg width={width} height={TOOTH} style={{ marginTop: flip ? -1.5 : 0, marginBottom: flip ? 0 : -1.5 }}>
      <Polygon points={points.join(' ')} fill={color} />
    </Svg>
  );
}

function Dashes() {
  return <DashLine color="#1A171266" dash={[6, 5]} style={{ marginVertical: 14 }} />;
}

function PrintedNumber({ t, beers, size }: { t: SharedValue<number>; beers: number; size: number }) {
  const [h, setH] = useState(0);
  const clip = useAnimatedStyle(() => {
    const p = seg(t.value, PRINT_AT, PRINT_MS, ease.linear);
    return { height: h * (Math.ceil(p * 6) / 6) };
  });
  const thump = useAnimatedStyle(() => {
    const s = squash(t.value, PRINT_AT + PRINT_MS, 300, 0.06);
    return { transform: [{ scaleX: 1 + s }, { scaleY: 1 - s }] };
  });
  const row = (
    <WText style={display(size, W.receiptInk, 1)}>
      {beers}
      <WText style={display(size * 0.3, W.receiptInk)}>{` ${tr.nv.wrapped.night.unit(beers)}`}</WText>
    </WText>
  );
  return (
    <Animated.View style={[{ alignItems: 'center' }, thump]}>
      <View style={{ opacity: 0 }} onLayout={(e) => setH(e.nativeEvent.layout.height)}>
        {row}
      </View>
      <Animated.View style={[{ position: 'absolute', top: 0, overflow: 'hidden' }, clip]}>{row}</Animated.View>
    </Animated.View>
  );
}

export function NightCard({ data, t, secret, story }: CardProps) {
  const night = data.night!;
  const rank = data.compare?.night ?? null;
  const [width, setWidth] = useState(0);
  const [receiptH, setReceiptH] = useState(0);
  useHapticMarks(t, Array.from({ length: FEED_BURSTS }, (_, i) => FEED_AT + (FEED_MS * i) / FEED_BURSTS), 'tick');
  useHapticMarks(t, [FEED_AT + FEED_MS, PRINT_AT + PRINT_MS], 'hit');
  useSoundMarks(t, [FEED_AT, PRINT_AT], 'printer');
  useSoundMarks(t, [FEED_AT + FEED_MS, PRINT_AT + PRINT_MS], 'printer', 'stop');
  useSoundMarks(t, [FEED_AT + FEED_MS], 'tear');
  const pub = keepShortWords(night.pub ? (secret ? tr.nv.wrapped.pub.secret : night.pub.toUpperCase()) : tr.nv.wrapped.night.noPub);
  const receiptW = Math.min(width - 24, 320);
  const numberSize = story ? 96 : 120;

  const printed = useAnimatedStyle(() => {
    const p = feed(seg(t.value, FEED_AT, FEED_MS, ease.linear));
    const tear = seg(t.value, FEED_AT + FEED_MS, TEAR_MS, ease.out);
    const feeding = t.value > FEED_AT && t.value < FEED_AT + FEED_MS;
    const chatter = feeding ? Math.sin(t.value * 1.7) * 0.9 : 0;
    const yank = Math.sin(Math.PI * seg(t.value, FEED_AT + FEED_MS, 140, ease.linear)) * 10;
    return {
      transform: [{ translateX: chatter }, { translateY: mix(-receiptH - 20, 0, p) + tear * 14 + yank }, { rotate: `${tear * 2.5}deg` }],
    };
  });

  const slot = useAnimatedStyle(() => ({ opacity: 1 - seg(t.value, FEED_AT + FEED_MS + TEAR_MS, 200, ease.out) }));

  return (
    <View style={{ flex: 1 }} onLayout={(e) => setWidth(e.nativeEvent.layout.width)}>
      <Kicker t={t} surface="yellow">
        {tr.nv.wrapped.night.kicker}
      </Kicker>
      <View style={{ flex: 1, justifyContent: 'center', alignItems: 'center' }}>
        <Animated.View style={[{ height: 4, alignSelf: 'stretch', marginHorizontal: 30, backgroundColor: '#0A0A0A33', borderRadius: 2 }, slot]} />
        <View style={{ overflow: 'hidden', alignSelf: 'stretch', alignItems: 'center', paddingBottom: 48, marginHorizontal: -20, paddingHorizontal: 32 }}>
          {width > 0 ? (
            <Animated.View style={[{ width: receiptW, transformOrigin: 'top' }, printed]} onLayout={(e) => setReceiptH(e.nativeEvent.layout.height)}>
              <Teeth width={receiptW} color={W.receipt} />
              <View style={{ backgroundColor: W.receipt, paddingHorizontal: 26, paddingTop: 18, paddingBottom: 14, boxShadow: '0 18px 26px #0A0A0A40' }}>
                <WText style={[display(34, W.receiptInk, DISPLAY_ACCENTED_LINE), { textAlign: 'center' }]}>{pub}</WText>
                <WText style={[body(15, '#1A1712A6', 2), { textAlign: 'center', marginTop: 10 }]}>{dayFull(night.day)}</WText>
                <Dashes />
                <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
                  <WText style={body(16, W.receiptInk, 1.5)}>{tr.nv.wrapped.night.row}</WText>
                  <WText style={body(16, W.receiptInk, 1)}>{tr.nv.wrapped.beer.times(night.beers)}</WText>
                </View>
                {rank ? (
                  <View style={{ flexDirection: 'row', justifyContent: 'space-between', marginTop: 6 }}>
                    <WText style={body(16, W.receiptInk, 1.5)}>{tr.nv.wrapped.compare.rank}</WText>
                    <WText style={body(16, W.receiptInk, 1)}>{tr.nv.wrapped.compare.top(topShare(rank.topPercent))}</WText>
                  </View>
                ) : null}
                <Dashes />
                <PrintedNumber t={t} beers={night.beers} size={numberSize} />
              </View>
              <Teeth width={receiptW} color={W.receipt} flip />
            </Animated.View>
          ) : null}
        </View>
        {width > 0 ? <Halftone t={t} start={PRINT_AT + 80} width={width} height={56} color={W.ink} duration={360} /> : null}
      </View>
    </View>
  );
}
