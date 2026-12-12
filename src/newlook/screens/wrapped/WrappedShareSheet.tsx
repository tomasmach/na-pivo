import React from 'react';
import { View } from 'react-native';
import { useLocalSearchParams } from 'expo-router';

import { t as tr } from '@/i18n';
import { useHidePubNames } from '@/newlook/hiddenPubNames';
import { useAccountStore } from '@/stores/accountStore';

import { Sheet } from '../../components/overlays';
import { StoryFrame } from './Frame';
import { STORY_H, STORY_W } from './Label';
import { wrappedCards, type WrappedCardKind } from './model';
import { useTimeline } from './timeline';
import { shownWrapped } from './useWrapped';
import { WrappedShareActions, useWrappedShare } from './WrappedShareActions';

const PREVIEW = 0.5;

/** One Wrapped card as a 1080 × 1920 image for an Instagram story, the Photos app or anywhere else. */
export function WrappedShareSheet() {
  const { card } = useLocalSearchParams<{ card?: string }>();
  const accountId = useAccountStore((st) => st.session?.accountId ?? null);
  const secret = useHidePubNames();
  const t = useTimeline(true);
  const { ref: shareRef, onLayout: onShareLayout, ...actions } = useWrappedShare();
  const data = shownWrapped(accountId);
  const cards = data ? wrappedCards(data) : [];
  const kind = cards.find((c) => c === card) as WrappedCardKind | undefined;

  return (
    <Sheet title={tr.nv.wrapped.share} scroll={false}>
      {data && kind ? (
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
      <WrappedShareActions {...actions} busy={actions.busy || !kind} testID="wrapped-sheet-story" />
    </Sheet>
  );
}
