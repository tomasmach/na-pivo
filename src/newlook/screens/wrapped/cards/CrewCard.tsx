import React, { useMemo, useState } from 'react';
import { Image, View, type LayoutChangeEvent } from 'react-native';
import Animated, { useAnimatedStyle, type SharedValue } from 'react-native-reanimated';

import { locale, t as tr } from '@/i18n';

import { czechInstrumental, keepShortWords } from '../czech';
import { Appear, archivo, burst, fitSize, Kicker, mono, Specks, W, WText } from '../parts';
import { ease, mix, pendulum, seg, useHapticMarks, useSoundMarks } from '../timeline';
import type { CardProps } from './shared';

const TABLE = require('../../../../../assets/images/wrapped/stul-pro-dva-zluty.png');
const MUG = require('../../../../../assets/images/wrapped/pullitr-zluty.png');
const TABLE_RATIO = 957 / 740;
const MUG_RATIO = 300 / 330;

const STAND_AT = 120;
const STAND_MS = 520;
const MARK_AT = 720;
const TABLE_AT = 420;
const MUGS_AT = 880;
const MUGS_MS = 360;
/** The two mugs meet over the table. */
const CLINK = MUGS_AT + MUGS_MS;
const TILT = 12;
/** Average Archivo Black glyph of a capitalised name, so a long name shrinks onto one line with its preposition. */
const NAME_EM = 0.68;

export function crewLine(name: string): string {
  const instrumental = locale === 'cs' ? czechInstrumental(name) : name;
  return keepShortWords(instrumental ? tr.nv.wrapped.crew.with(instrumental) : tr.nv.wrapped.crew.you(name));
}

/**
 * Slides across the table top, speeding up, leaning into the other mug so only
 * the rims meet, clinks, recoils and rocks back upright.
 */
function Mug({ t, side, size, left, top }: { t: SharedValue<number>; side: -1 | 1; size: number; left: number; top: number }) {
  const height = size / MUG_RATIO;
  const animated = useAnimatedStyle(() => {
    const p = seg(t.value, MUGS_AT, MUGS_MS, ease.inQuad);
    const lean = seg(t.value, MUGS_AT + MUGS_MS * 0.45, MUGS_MS * 0.55, ease.inOut);
    const after = seg(t.value, CLINK, 620, ease.linear);
    const tilt = t.value < CLINK ? TILT * lean : pendulum(after, TILT, 2.4);
    const apart = height * Math.sin((Math.abs(tilt) * Math.PI) / 180) * 0.85;
    const recoil = t.value < CLINK ? 0 : 6 * Math.sin(Math.PI * Math.min(1, after * 3)) * (1 - after);
    return {
      opacity: seg(t.value, MUGS_AT, 90, ease.linear),
      transform: [{ translateX: mix(side * size * 0.55, 0, p) + side * (apart + recoil) }, { rotate: `${-side * tilt}deg` }, { scaleX: side === -1 ? -1 : 1 }],
    };
  });
  return <Animated.Image source={MUG} resizeMode="contain" style={[{ position: 'absolute', left, top, width: size, height: size / MUG_RATIO, transformOrigin: 'bottom' }, animated]} />;
}

function Table({ t }: { t: SharedValue<number> }) {
  const [box, setBox] = useState({ w: 0, h: 0 });
  const onLayout = (e: LayoutChangeEvent) => setBox({ w: e.nativeEvent.layout.width, h: e.nativeEvent.layout.height });
  const drawW = Math.min(box.w, box.h * TABLE_RATIO);
  const drawH = drawW / TABLE_RATIO;
  const x0 = (box.w - drawW) / 2;
  const y0 = (box.h - drawH) / 2;
  const mug = drawW * 0.185;
  const mugTop = y0 + drawH * 0.345 - mug / MUG_RATIO;
  const splash = useMemo(() => {
    const at = { at: CLINK - 10, y: mugTop + mug * 0.1, life: [380, 560] as [number, number], jitter: 30, spread: 60 };
    const rim = (side: -1 | 1, seed: number) => burst({ ...at, seed, x: x0 + drawW * 0.5 + side * mug * 0.12, angle: -90 + side * 32, count: 5, speed: [200, 380], size: [3.5, 6] });
    return {
      beer: [...rim(-1, 5), ...rim(1, 6)],
      foam: burst({ ...at, seed: 11, x: x0 + drawW * 0.5, angle: -90, count: 5, speed: [120, 240], size: [3, 6] }),
    };
  }, [x0, drawW, mugTop, mug]);
  return (
    <View style={{ flex: 1 }} onLayout={onLayout}>
      {box.w > 0 ? (
        <>
          <Appear t={t} start={TABLE_AT} duration={380} dy={16} style={{ position: 'absolute', left: x0, top: y0, width: drawW, height: drawH }}>
            <Image source={TABLE} resizeMode="contain" style={{ width: drawW, height: drawH }} />
          </Appear>
          <Mug t={t} side={-1} size={mug} left={x0 + drawW * 0.41 - mug / 2} top={mugTop} />
          <Mug t={t} side={1} size={mug} left={x0 + drawW * 0.59 - mug / 2} top={mugTop} />
          <Specks t={t} specks={splash.beer} color={W.yellow} gravity={1800} stretch={2} />
          <Specks t={t} specks={splash.foam} color={W.paper} gravity={1500} />
        </>
      ) : null}
    </View>
  );
}

function Highlight({ t, children }: { t: SharedValue<number>; children: React.ReactNode }) {
  const marker = useAnimatedStyle(() => ({ transform: [{ scaleX: seg(t.value, MARK_AT, 260, ease.inOut) }] }));
  return (
    <View style={{ alignSelf: 'center', paddingHorizontal: 10, paddingVertical: 2 }}>
      <Animated.View style={[{ position: 'absolute', left: 0, right: 0, top: 4, bottom: 4, backgroundColor: W.yellow, transformOrigin: 'left' }, marker]} />
      {children}
    </View>
  );
}

export function CrewCard({ data, t, story }: CardProps) {
  const crew = data.crew!;
  useHapticMarks(t, [STAND_AT + STAND_MS * 0.7], 'tick');
  useHapticMarks(t, [CLINK], 'hit');
  useSoundMarks(t, [STAND_AT + STAND_MS * 0.7], 'coaster');
  useSoundMarks(t, [CLINK - 15], 'clink');
  const stand = useAnimatedStyle(() => {
    const p = seg(t.value, STAND_AT, STAND_MS, ease.out);
    const settle = seg(t.value, STAND_AT + STAND_MS * 0.6, 520, ease.linear);
    return {
      opacity: seg(t.value, STAND_AT, 80, ease.linear),
      transform: [{ perspective: 700 }, { rotateX: `${mix(84, 0, p) + pendulum(settle, -6, 2.2)}deg` }, { rotate: '-1.5deg' }],
    };
  });
  const scale = story ? 0.82 : 1;
  const [signWidth, setSignWidth] = useState(0);
  const line = crewLine(crew.name);
  const lineSize = fitSize(signWidth - 36, line.length, NAME_EM, 40 * scale, 24 * scale);

  return (
    <View style={{ flex: 1 }}>
      <Kicker t={t} surface="ink">
        {tr.nv.wrapped.crew.kicker}
      </Kicker>
      <Animated.View onLayout={(e) => setSignWidth(e.nativeEvent.layout.width)} style={[{ marginTop: 40 * scale, marginHorizontal: 6, transformOrigin: 'bottom' }, stand]}>
        <View style={{ position: 'absolute', top: -10, left: 18, right: 18, height: 40, backgroundColor: '#CFCABE', borderRadius: 3 }} />
        <View
          style={{
            borderRadius: 3,
            paddingHorizontal: 18,
            paddingTop: 26 * scale,
            paddingBottom: 30 * scale,
            alignItems: 'center',
            experimental_backgroundImage: 'linear-gradient(180deg, #F4F1EA 0%, #E9E5DB 70%, #D9D4C8 100%)',
            boxShadow: '0 18px 30px #00000080',
          }}
        >
          <WText style={archivo(30 * scale, W.ink, 1.1)}>{tr.nv.wrapped.crew.reserved}</WText>
          <View style={{ alignSelf: 'stretch', height: 2, backgroundColor: W.ink, marginTop: 14 * scale, marginBottom: 16 * scale }} />
          <WText style={[archivo(lineSize, W.ink, 1.1), { textAlign: 'center' }]}>{line}</WText>
          <View style={{ marginTop: 12 * scale }}>
            <Highlight t={t}>
              <WText style={archivo(54 * scale, W.ink, 1.12)}>{tr.nv.wrapped.crew.evenings(crew.evenings)}</WText>
            </Highlight>
          </View>
          <Appear t={t} start={MARK_AT + 200} duration={300} dy={6} style={{ marginTop: 14 * scale }}>
            <WText style={mono(17 * scale, W.ink, 0.5)}>{tr.nv.wrapped.crew.samePub}</WText>
          </Appear>
        </View>
      </Animated.View>
      <View style={{ flex: 1, minHeight: 110, marginTop: 30 * scale }}>
        <Table t={t} />
      </View>
    </View>
  );
}
