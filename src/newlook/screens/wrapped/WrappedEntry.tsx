import React from 'react';
import type { StyleProp, ViewStyle } from 'react-native';

import { t } from '@/i18n';

import { Icon } from '../../components/Icon';
import { Press, T } from '../../components/ui';
import { useNvRouter } from '../../duo/details';
import { C, s } from '../../theme';

export function WrappedEntry({ style }: { style?: StyleProp<ViewStyle> }) {
  const router = useNvRouter();
  return (
    <Press
      haptic
      onPress={() => router.push('/nv/wrapped')}
      accessibilityRole="button"
      testID="wrapped-entry"
      style={[s.row, { height: 40, borderRadius: 20, paddingHorizontal: 16, gap: 8, backgroundColor: C.yellow }, style]}
    >
      <Icon name="beer" size={16} color={C.black} />
      <T s={15} w={700} c={C.black}>
        {t.nv.wrapped.entry}
      </T>
      <Icon name="chevron-right" size={16} color={C.black} />
    </Press>
  );
}
