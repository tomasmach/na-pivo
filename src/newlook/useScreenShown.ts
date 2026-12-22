import { useLayoutEffect, useState } from 'react';
import { useNavigation } from 'expo-router';

type TransitionEvents = {
  addListener(type: 'transitionEnd', listener: (event: { data?: { closing?: boolean } }) => void): () => void;
};

/**
 * True once the route is really on screen. iOS refuses a system picker opened while the route's own
 * modal is still being presented, and expo-image-picker then never settles its promise.
 */
export function useScreenShown(): boolean {
  const navigation = useNavigation<TransitionEvents>();
  const [shown, setShown] = useState(false);
  useLayoutEffect(
    () =>
      navigation.addListener('transitionEnd', (event) => {
        if (!event.data?.closing) setShown(true);
      }),
    [navigation],
  );
  return shown;
}
