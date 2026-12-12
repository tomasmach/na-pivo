import React from 'react';
import { Platform, Share, View } from 'react-native';
import { requireOptionalNativeModule } from 'expo';

import { trackUiInteraction } from '@/data/uxTelemetry';
import { t } from '@/i18n';

import { Button } from '../../components/ui';
import { useStickerShare } from '../sdileni/useStickerShare';

type ImageShare = { share: (uri: string, message: string) => Promise<void> };

function trackShare() {
  trackUiInteraction('beer_year_share', 'share', 'image');
}

export function useWrappedShare() {
  const { shareSheet, type } = t.nv.wrapped;
  const message = shareSheet.message(type.web);
  const androidShare = Platform.OS === 'android' ? requireOptionalNativeModule<ImageShare>('ImageShare') : null;
  const send = Platform.OS === 'ios'
    ? (url: string) => Share.share({ url, message })
    : androidShare ? (uri: string) => androidShare.share(uri, message) : undefined;
  return useStickerShare(shareSheet, trackShare, send);
}

type Actions = Pick<ReturnType<typeof useWrappedShare>, 'busy' | 'toInstagram' | 'shareImage' | 'saveToPhotos'>;

export function WrappedShareActions({ busy, toInstagram, shareImage, saveToPhotos, testID }: Actions & { testID: string }) {
  const copy = t.nv.wrapped.shareSheet;
  return (
    <View style={{ gap: 10 }}>
      <Button label={copy.story} icon="share" disabled={busy} onPress={Platform.OS === 'ios' ? toInstagram : shareImage} testID={testID} />
      <View style={{ flexDirection: 'row', gap: 10 }}>
        <Button flex label={copy.save} icon="download" kind="raised" disabled={busy} onPress={saveToPhotos} />
        {Platform.OS === 'ios' ? <Button flex label={copy.more} icon="send" kind="raised" disabled={busy} onPress={shareImage} /> : null}
      </View>
    </View>
  );
}
