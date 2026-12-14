import React, { useEffect, useRef } from 'react';
import { View, type LayoutChangeEvent } from 'react-native';
import Animated from 'react-native-reanimated';
import { useIsFocused, useRouter } from 'expo-router';

import { trackUiInteraction } from '@/data/uxTelemetry';
import { t } from '@/i18n';
import { useAccountStore } from '@/stores/accountStore';
import { useOnboardingStore } from '@/stores/onboardingStore';
import { useTallyStore } from '@/stores/tallyStore';

import { Icon } from '../../components/Icon';
import { Press, T } from '../../components/ui';
import { riseIn, sinkOut } from '../../motion';
import { C, s, shadow } from '../../theme';
import { useCounterSegment } from '../stamgast/counterSegment';

/** Owed after the onboarding until the first drink lands here or on the account. */
export function useFirstBeerPrompt(): boolean {
  const owed = useOnboardingStore((st) => st.firstBeerPrompt && st.completed);
  const logged = useTallyStore((st) => (st.current?.drinks.length ?? 0) > 0 || st.history.some((session) => session.drinks.length > 0));
  const onAccount = useAccountStore((st) => (st.profile?.stats?.totalBeers ?? 0) > 0);
  const done = logged || onAccount;
  useEffect(() => {
    if (owed && done) useOnboardingStore.getState().closeFirstBeerPrompt();
  }, [owed, done]);
  return owed && !done;
}

export function FirstBeerPrompt({ onLayout }: { onLayout?: (e: LayoutChangeEvent) => void }) {
  const router = useRouter();
  const copy = t.nv.kompas;
  const focused = useIsFocused();
  const shown = useRef(false);
  useEffect(() => {
    if (!focused || shown.current) return;
    shown.current = true;
    trackUiInteraction('first_beer_prompt', 'shown');
  }, [focused]);

  const open = () => {
    trackUiInteraction('first_beer_prompt', 'tap');
    useCounterSegment.getState().open();
    router.navigate('/nv/stamgast');
  };

  const close = () => {
    trackUiInteraction('first_beer_prompt', 'decline');
    useOnboardingStore.getState().closeFirstBeerPrompt();
  };

  return (
    <Animated.View
      entering={riseIn}
      exiting={sinkOut}
      onLayout={onLayout}
      style={[s.row, { padding: 14, paddingRight: 16, borderRadius: 22, backgroundColor: C.card, gap: 12 }, shadow.raised]}
    >
      <View style={[s.fill, { gap: 2 }]}>
        <T s={15} w={700}>
          {copy.firstBeerTitle}
        </T>
        <T s={13} c={C.muted} numberOfLines={2}>
          {copy.firstBeerSub}
        </T>
      </View>
      <Press
        haptic
        testID="first-beer-prompt"
        onPress={open}
        accessibilityRole="button"
        accessibilityLabel={copy.firstBeerTitle}
        style={[s.row, { height: 44, borderRadius: 22, paddingHorizontal: 14, gap: 6, backgroundColor: C.control }]}
      >
        <Icon name="beer" size={16} color={C.yellow} />
        <T s={15} w={700}>
          {copy.firstBeerCta}
        </T>
        <Icon name="chevron-right" size={14} color={C.text2} />
      </Press>
      <Press onPress={close} hitSlop={14} accessibilityRole="button" accessibilityLabel={t.nv.common.close}>
        <Icon name="x" size={16} color={C.muted} />
      </Press>
    </Animated.View>
  );
}
