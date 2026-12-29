import React, { useEffect, useRef } from 'react';
import { View } from 'react-native';
import { useRouter } from 'expo-router';

import { BUNDLED_NOTE_VERSION } from '@/data/localReleaseNote';
import { t } from '@/i18n';
import { nvBack } from '@/newlook/navigation';
import { useReleaseStore } from '@/stores/releaseStore';

import { Screen } from '../../components/chrome';
import { Button, D, T } from '../../components/ui';
import { C } from '../../theme';

/** What the bundled version brought, shown once after the update. */
export function NovinkyScreen() {
  const router = useRouter();
  const left = useRef(false);
  const copy = t.nv.profil.news;

  useEffect(() => () => useReleaseStore.getState().dismissNote(), []);

  const leave = () => {
    if (left.current) return;
    left.current = true;
    nvBack(router);
  };

  return (
    <Screen footer={<Button label={copy.done} onPress={leave} />} gap={24} padTop={24}>
      <View style={{ gap: 4 }}>
        <D s={52} accessibilityRole="header">
          {copy.title}
        </D>
        <T s={14} c={C.muted}>
          {t.nv.profil.about.version(BUNDLED_NOTE_VERSION)}
        </T>
      </View>
      {copy.items.map((item) => (
        <View key={item.title} style={{ gap: 4 }}>
          <D s={30}>{item.title}</D>
          <T s={16} c={C.text2} lh={1.45}>
            {item.text}
          </T>
        </View>
      ))}
    </Screen>
  );
}
