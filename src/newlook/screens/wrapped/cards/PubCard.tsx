import React, { useState } from 'react';
import { Image, View } from 'react-native';
import Animated, { useAnimatedStyle } from 'react-native-reanimated';

import { t as tr } from '@/i18n';

import { Appear, ARCHIVO_ACCENTED_LINE, ARCHIVO_UPPER, archivo, Kicker, mono, W, WordsUp, WText } from '../parts';
import { catchSwing, ease, mix, seg, shake, useHapticMarks, useSoundMarks } from '../timeline';
import { keepShortWords } from '../czech';
import { topShare, type CardProps } from './shared';

const DOOR = require('../../../../../assets/images/wrapped/hospoda-vchod.png');

const SIGN_IN = 60;
const SIGN_FALL = 220;
const SWING_MS = 900;
const COUNT_AT = 900;
const SIGN_PAD_X = 22;

/** Short names get the big sign, long ones step down so they never break inside a word. */
export function signSize(name: string, innerWidth: number): number {
  const longestWord = Math.max(...name.split(/\s+/).map((w) => w.length));
  for (const size of [46, 38, 30, 22]) {
    const perLine = innerWidth / (size * ARCHIVO_UPPER);
    if (longestWord <= perLine && Math.ceil(name.length / perLine) <= 3) return size;
  }
  return 22;
}

const LAND = SIGN_IN + SIGN_FALL;

function Sign({ t, name, width }: { t: Parameters<typeof Appear>[0]['t']; name: string; width: number }) {
  const size = signSize(name, width - SIGN_PAD_X * 2);
  const animated = useAnimatedStyle(() => {
    const fall = seg(t.value, SIGN_IN, SIGN_FALL, ease.inQuad);
    const catchUp = seg(t.value, LAND, 160, ease.out);
    const swing = seg(t.value, LAND, SWING_MS, ease.linear);
    const y = t.value < LAND ? mix(-90, 8, fall) : mix(8, 0, catchUp);
    const stretch = t.value < LAND ? 0.05 * fall : 0.05 * (1 - seg(t.value, LAND, 90, ease.out));
    return {
      opacity: t.value > SIGN_IN ? 1 : 0,
      transform: [{ translateY: y }, { rotate: `${-2 + catchSwing(swing, 9)}deg` }, { scaleY: 1 + stretch }, { scaleX: 1 - stretch / 2 }],
    };
  });
  return (
    <Animated.View
      style={[
        { backgroundColor: W.ink, borderRadius: 6, paddingHorizontal: SIGN_PAD_X, paddingVertical: size * 0.33, transformOrigin: 'top', boxShadow: '0 8px 18px #0A0A0A30' },
        animated,
      ]}
    >
      <WText style={[archivo(size, W.yellow, ARCHIVO_ACCENTED_LINE), { textAlign: 'center' }]}>{name}</WText>
    </Animated.View>
  );
}

export function PubCard({ data, t, secret, story }: CardProps) {
  const pub = data.pub!;
  const rank = data.compare?.pubRegulars ?? null;
  const [width, setWidth] = useState(0);
  useHapticMarks(t, [LAND], 'hit');
  useSoundMarks(t, [LAND - 40], 'chain');
  const name = keepShortWords((secret ? tr.nv.wrapped.pub.secret : pub.name).toUpperCase());
  const countSize = story ? 48 : 64;
  const jolt = useAnimatedStyle(() => ({ transform: [{ translateY: shake(t.value, LAND, 340, 5, 2.5) }] }));

  return (
    <Animated.View style={[{ flex: 1 }, jolt]} onLayout={(e) => setWidth(e.nativeEvent.layout.width)}>
      <Kicker t={t} surface="yellow">
        {tr.nv.wrapped.pub.kicker}
      </Kicker>
      <View style={{ marginTop: 26 }}>{width > 0 ? <Sign t={t} name={name} width={width} /> : null}</View>
      <Appear t={t} start={LAND + 60} duration={460} dy={26} style={{ flex: 1, minHeight: 90, marginVertical: 18, alignItems: 'center', justifyContent: 'center' }}>
        <Image source={DOOR} resizeMode="contain" style={{ width: '100%', height: '100%', maxWidth: 300 }} />
      </Appear>
      <WordsUp t={t} start={COUNT_AT} text={tr.nv.wrapped.pub.share(pub.evenings, pub.totalEvenings)} style={archivo(countSize, W.ink, 1.02)} gap={countSize * 0.26} />
      <Appear t={t} start={COUNT_AT + 420} duration={300} dy={8} style={{ marginTop: 14 }}>
        <WText style={mono(15, W.ink, 1.2)}>{keepShortWords(tr.nv.wrapped.pub.all(pub.pubs, pub.cities))}</WText>
      </Appear>
      {rank ? (
        <Appear t={t} start={COUNT_AT + 560} duration={300} dy={8} style={{ marginTop: 4 }}>
          <WText style={mono(15, W.ink, 1.2)}>{keepShortWords(tr.nv.wrapped.compare.pub(topShare(rank.topPercent)))}</WText>
        </Appear>
      ) : null}
    </Animated.View>
  );
}
