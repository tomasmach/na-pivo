import React, { useMemo, useState } from 'react';
import { Platform, View } from 'react-native';
import Animated, { useAnimatedStyle } from 'react-native-reanimated';

import { t as tr } from '@/i18n';

import { Icon } from '../../../components/Icon';
import { Button, Press } from '../../../components/ui';
import { useStickerShare } from '../../sdileni/useStickerShare';
import { Label, STORY_H, STORY_W } from '../Label';
import { Appear, burst, Kicker, Specks, W, WText } from '../parts';
import { ease, mix, pendulum, seg, shake, useHapticMarks, useSoundMarks } from '../timeline';
import type { CardProps } from './shared';

const SLAP_AT = 60;
const SLAP_MS = 200;
const IMPACT = SLAP_AT + SLAP_MS;
const SHEEN_AT = IMPACT + 300;
const SHEEN_MS = 760;
const SHEEN_W = 110;

export type TypeCardProps = CardProps & { pub: string | null; beer: string | null };

export function TypeCard({ data, t, index, count, pub, beer }: TypeCardProps) {
  const { ref: shareRef, onLayout: onShareLayout, busy, toInstagram, shareImage, saveToPhotos } = useStickerShare(tr.nv.wrapped.shareSheet);
  const [box, setBox] = useState({ w: 0, h: 0 });
  const k = Math.min(box.w / STORY_W, box.h / STORY_H);
  useHapticMarks(t, [IMPACT], 'hit');
  useSoundMarks(t, [IMPACT - 20], 'slap');

  const slap = useAnimatedStyle(() => {
    const p = seg(t.value, SLAP_AT, SLAP_MS, ease.in);
    const settle = seg(t.value, IMPACT, 700, ease.linear);
    const squash = Math.sin(Math.PI * seg(t.value, IMPACT, 160, ease.linear)) * 0.022;
    return {
      opacity: t.value > SLAP_AT ? 1 : 0,
      transform: [
        { translateY: mix(-30, 0, p) },
        { rotate: `${mix(-6, -2.5, p) * (1 - seg(t.value, IMPACT, 520, ease.out)) + pendulum(settle, 1.4, 2)}deg` },
        { scale: mix(1.12, 1, p) - squash },
      ],
    };
  });

  const jolt = useAnimatedStyle(() => ({ transform: [{ translateY: shake(t.value, IMPACT, 360, 6, 2.5) }] }));
  const labelW = STORY_W * k;
  const labelH = STORY_H * k;
  const sheen = useAnimatedStyle(() => {
    const p = seg(t.value, SHEEN_AT, SHEEN_MS, ease.inOut);
    return { opacity: p > 0 && p < 1 ? 1 : 0, transform: [{ translateX: mix(-SHEEN_W * 1.6, labelW + SHEEN_W * 0.6, p) }, { rotate: '16deg' }] };
  });
  const gust = useMemo(() => {
    const y = (box.h + labelH) / 2 - 6;
    const left = (box.w - labelW) / 2;
    const common = { at: IMPACT - 10, y, count: 12, spread: 40, speed: [200, 380] as [number, number], size: [3, 6] as [number, number], life: [300, 520] as [number, number], jitter: 30 };
    return [...burst({ ...common, seed: 3, x: left + 8, angle: 190 }), ...burst({ ...common, seed: 4, x: left + labelW - 8, angle: -10 })];
  }, [box.w, box.h, labelW, labelH]);

  return (
    <Animated.View style={[{ flex: 1 }, jolt]}>
      <Kicker t={t} surface="ink">
        {tr.nv.wrapped.type.kicker}
      </Kicker>
      <View style={{ flex: 1, marginTop: 16, marginBottom: 18, alignItems: 'center', justifyContent: 'center' }} onLayout={(e) => setBox({ w: e.nativeEvent.layout.width, h: e.nativeEvent.layout.height })}>
        {k > 0 ? <Specks t={t} specks={gust} color="#F7F7F2E6" gravity={500} stretch={1.6} /> : null}
        {k > 0 ? (
          <Animated.View style={[{ width: labelW, height: labelH, borderRadius: 18, overflow: 'hidden', boxShadow: '0 24px 40px #000000A6' }, slap]}>
            <View
              ref={shareRef}
              collapsable={false}
              onLayout={onShareLayout}
              style={{ position: 'absolute', left: 0, top: 0, width: STORY_W, height: STORY_H, transform: [{ scale: k }], transformOrigin: 'top left' }}
            >
              <Label data={data} t={t} index={index} count={count} pub={pub} beer={beer} />
            </View>
            <Animated.View
              pointerEvents="none"
              style={[
                {
                  position: 'absolute',
                  left: 0,
                  top: -labelH * 0.2,
                  width: SHEEN_W,
                  height: labelH * 1.4,
                  experimental_backgroundImage: 'linear-gradient(90deg, #FFFFFF00 0%, #FFFFFF59 50%, #FFFFFF00 100%)',
                },
                sheen,
              ]}
            />
          </Animated.View>
        ) : null}
      </View>
      <Appear t={t} start={IMPACT + 620} duration={320} dy={10}>
        <Button
          label={tr.nv.wrapped.shareSheet.story}
          icon="share"
          disabled={busy}
          onPress={Platform.OS === 'ios' ? toInstagram : shareImage}
          testID="wrapped-share-story"
        />
        <Press
          haptic
          disabled={busy}
          onPress={saveToPhotos}
          accessibilityRole="button"
          style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8, height: 48, marginTop: 6 }}
        >
          <Icon name="download" size={18} color={W.paper} />
          <WText style={{ fontFamily: 'SofiaSans-SemiBold', fontSize: 16, color: W.paper }}>{tr.nv.wrapped.shareSheet.save}</WText>
        </Press>
      </Appear>
    </Animated.View>
  );
}
