import React, { useState } from 'react';
import { Platform, View } from 'react-native';
import Animated, { useAnimatedStyle } from 'react-native-reanimated';

import { t as tr } from '@/i18n';

import { Icon } from '../../../components/Icon';
import { Button, Press } from '../../../components/ui';
import { useStickerShare } from '../../sdileni/useStickerShare';
import { Label, STORY_H, STORY_W } from '../Label';
import { Appear, Kicker, W, WText } from '../parts';
import { ease, mix, pendulum, seg, useHapticMarks } from '../timeline';
import type { CardProps } from './shared';

const SLAP_AT = 140;
const SLAP_MS = 240;
const IMPACT = SLAP_AT + SLAP_MS;

export type TypeCardProps = CardProps & { pub: string | null; beer: string | null };

export function TypeCard({ data, t, index, count, pub, beer }: TypeCardProps) {
  const { ref: shareRef, onLayout: onShareLayout, busy, toInstagram, shareImage, saveToPhotos } = useStickerShare(tr.nv.wrapped.shareSheet);
  const [box, setBox] = useState({ w: 0, h: 0 });
  const k = Math.min(box.w / STORY_W, box.h / STORY_H);
  useHapticMarks(t, [IMPACT], 'hit');

  const slap = useAnimatedStyle(() => {
    const p = seg(t.value, SLAP_AT, SLAP_MS, ease.in);
    const settle = seg(t.value, IMPACT, 700, ease.linear);
    const squash = Math.sin(Math.PI * seg(t.value, IMPACT, 160, ease.linear)) * 0.022;
    return {
      opacity: seg(t.value, SLAP_AT, 80, ease.linear),
      transform: [
        { translateY: mix(-46, 0, p) },
        { rotate: `${mix(-11, -2.5, p) * (1 - seg(t.value, IMPACT, 520, ease.out)) + pendulum(settle, 1.4, 2)}deg` },
        { scale: mix(1.32, 1, p) - squash },
      ],
    };
  });

  return (
    <View style={{ flex: 1 }}>
      <Kicker t={t} surface="ink">
        {tr.nv.wrapped.type.kicker}
      </Kicker>
      <View style={{ flex: 1, marginTop: 16, marginBottom: 18, alignItems: 'center', justifyContent: 'center' }} onLayout={(e) => setBox({ w: e.nativeEvent.layout.width, h: e.nativeEvent.layout.height })}>
        {k > 0 ? (
          <Animated.View style={[{ width: STORY_W * k, height: STORY_H * k, borderRadius: 18, overflow: 'hidden', boxShadow: '0 24px 40px #000000A6' }, slap]}>
            <View
              ref={shareRef}
              collapsable={false}
              onLayout={onShareLayout}
              style={{ position: 'absolute', left: 0, top: 0, width: STORY_W, height: STORY_H, transform: [{ scale: k }], transformOrigin: 'top left' }}
            >
              <Label data={data} t={t} index={index} count={count} pub={pub} beer={beer} />
            </View>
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
    </View>
  );
}
