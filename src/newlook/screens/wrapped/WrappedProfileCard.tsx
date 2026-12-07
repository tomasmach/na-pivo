import React from 'react';
import { View } from 'react-native';
import Svg, { Line } from 'react-native-svg';

import { t } from '@/i18n';

import { Icon } from '../../components/Icon';
import { Press } from '../../components/ui';
import { useNvRouter } from '../../duo/details';
import { C, s } from '../../theme';
import { ARCHIVO_ACCENTED_LINE, archivo, useWrappedFonts, WText } from './parts';
import { tallyLayout } from './tally';

const TALLY_W = 80;
const TALLY_H = 60;

/** The way into the beer year from the profile: its first card in small, the year's beers as a barman's tally. */
export function WrappedProfileCard({ beers }: { beers: number }) {
  const router = useNvRouter();
  const fonts = useWrappedFonts();
  const tally = tallyLayout(beers, TALLY_W, TALLY_H);
  const cols = Math.min(tally.groups, Math.ceil(Math.sqrt(tally.groups * 1.6)));
  const strokeWidth = Math.min(6, Math.max(1, (TALLY_W / Math.max(1, cols)) * 0.13));
  return (
    <Press
      haptic
      onPress={() => router.push('/nv/wrapped')}
      accessibilityRole="button"
      accessibilityLabel={t.nv.wrapped.entry}
      testID="wrapped-profile-entry"
      style={[s.row, { minHeight: 96, paddingVertical: 16, paddingLeft: 20, paddingRight: 16, gap: 12, borderRadius: 24, backgroundColor: C.yellow }]}
    >
      <View style={s.fill}>{fonts ? <WText style={archivo(26, C.black, ARCHIVO_ACCENTED_LINE)}>{t.nv.wrapped.entry.toUpperCase()}</WText> : null}</View>
      <Svg width={TALLY_W} height={TALLY_H}>
        {tally.strokes.map((stroke, i) => (
          <Line key={i} x1={stroke.x1} y1={stroke.y1} x2={stroke.x2} y2={stroke.y2} stroke={C.black} strokeWidth={strokeWidth} strokeLinecap="round" />
        ))}
      </Svg>
      <Icon name="chevron-right" size={20} color={C.black} />
    </Press>
  );
}
