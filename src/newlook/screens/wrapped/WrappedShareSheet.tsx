import React from 'react';
import { Platform, View } from 'react-native';
import { useLocalSearchParams } from 'expo-router';

import { t as tr } from '@/i18n';
import { useHidePubNames } from '@/newlook/hiddenPubNames';
import { useAccountStore } from '@/stores/accountStore';

import { Sheet } from '../../components/overlays';
import { Button } from '../../components/ui';
import { useStickerShare } from '../sdileni/useStickerShare';
import { StoryFrame } from './Frame';
import { STORY_H, STORY_W } from './Label';
import { wrappedCards, type WrappedCardKind } from './model';
import { useWrappedFonts } from './parts';
import { useTimeline } from './timeline';
import { cachedWrapped } from './useWrapped';

const PREVIEW = 0.5;

/** One Wrapped card as a 1080 × 1920 image for an Instagram story, the Photos app or anywhere else. */
export function WrappedShareSheet() {
  const { card } = useLocalSearchParams<{ card?: string }>();
  const accountId = useAccountStore((st) => st.session?.accountId ?? null);
  const secret = useHidePubNames();
  const fonts = useWrappedFonts();
  const t = useTimeline(true);
  const { ref: shareRef, onLayout: onShareLayout, busy, toInstagram, shareImage, saveToPhotos } = useStickerShare(tr.nv.wrapped.shareSheet);
  const data = cachedWrapped(accountId);
  const cards = data ? wrappedCards(data) : [];
  const kind = cards.find((c) => c === card) as WrappedCardKind | undefined;

  return (
    <Sheet title={tr.nv.wrapped.share} scroll={false}>
      {data && kind && fonts ? (
        <View style={{ alignItems: 'center', paddingVertical: 4 }}>
          <View style={{ width: STORY_W * PREVIEW, height: STORY_H * PREVIEW, borderRadius: 14, overflow: 'hidden' }}>
            <View
              ref={shareRef}
              collapsable={false}
              onLayout={onShareLayout}
              style={{ position: 'absolute', left: 0, top: 0, width: STORY_W, height: STORY_H, transform: [{ scale: PREVIEW }], transformOrigin: 'top left' }}
            >
              <StoryFrame kind={kind} data={data} t={t} index={cards.indexOf(kind) + 1} count={cards.length} secret={secret} />
            </View>
          </View>
        </View>
      ) : null}
      <Button
        label={tr.nv.wrapped.shareSheet.story}
        icon="share"
        disabled={busy || !kind}
        onPress={Platform.OS === 'ios' ? toInstagram : shareImage}
        testID="wrapped-sheet-story"
      />
      <View style={{ flexDirection: 'row', gap: 10 }}>
        <Button flex label={tr.nv.wrapped.shareSheet.save} icon="download" kind="raised" disabled={busy || !kind} onPress={saveToPhotos} />
        {Platform.OS === 'ios' ? <Button flex label={tr.nv.wrapped.shareSheet.more} icon="send" kind="raised" disabled={busy || !kind} onPress={shareImage} /> : null}
      </View>
    </Sheet>
  );
}
