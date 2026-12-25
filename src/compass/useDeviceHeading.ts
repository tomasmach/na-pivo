/**
 * Subscribes to device heading. Smooths via wrap-aware EMA. Pauses on background
 * and, when `enabled` is false, whenever the consuming screen is not active (the
 * compass tab is blurred), so the magnetometer never runs for an off-screen tab.
 */

import { useEffect, useRef } from 'react';
import { AppState, AppStateStatus, Platform } from 'react-native';
import * as Location from 'expo-location';
import { useSharedValue, type SharedValue } from 'react-native-reanimated';
import { createAngleEMA, headingAlphaForPlatform } from './smoothing';

export interface UseDeviceHeadingResult {
  smoothedHeading: SharedValue<number | null>;
}

export function useDeviceHeading(enabled = true): UseDeviceHeadingResult {
  const smoothedHeading = useSharedValue<number | null>(null);

  const subscriptionRef = useRef<Location.LocationSubscription | null>(null);
  const startingRef = useRef(false);
  const emaRef = useRef(createAngleEMA(headingAlphaForPlatform(Platform.OS)));
  const isMountedRef = useRef(true);
  // Mirror of `enabled` so the AppState handler always reads the latest value
  // without re-subscribing on every toggle.
  const enabledRef = useRef(enabled);

  const startWatching = async (): Promise<void> => {
    if (!enabledRef.current) return;
    if (subscriptionRef.current) return;
    if (startingRef.current) return;

    emaRef.current.reset();
    smoothedHeading.value = null;

    try {
      startingRef.current = true;
      const sub = await Location.watchHeadingAsync((heading) => {
        if (!isMountedRef.current) return;

        const { trueHeading, magHeading } = heading;

        if (trueHeading === -1 && magHeading === -1) {
          return;
        }

        // Prefer magnetic heading for immediate compass response. trueHeading
        // can be slower or unavailable depending on CoreLocation calibration.
        const raw = magHeading >= 0 ? magHeading : trueHeading;
        const smoothed = emaRef.current(raw);

        smoothedHeading.value = smoothed;
      });

      if (
        !isMountedRef.current ||
        !enabledRef.current ||
        subscriptionRef.current ||
        AppState.currentState !== 'active'
      ) {
        sub.remove();
        return;
      }
      subscriptionRef.current = sub;
    } catch {
      // ignore — device may not support heading
    } finally {
      startingRef.current = false;
    }
  };

  const stopWatching = (): void => {
    subscriptionRef.current?.remove();
    subscriptionRef.current = null;
    smoothedHeading.value = null;
  };

  // Start/stop in response to the `enabled` flag (compass tab focus). Watching
  // only runs while enabled AND the app is foregrounded.
  useEffect(() => {
    enabledRef.current = enabled;

    if (enabled && AppState.currentState === 'active') {
      startWatching();
    } else {
      stopWatching();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled]);

  useEffect(() => {
    isMountedRef.current = true;

    const handleAppState = (nextState: AppStateStatus): void => {
      if (!enabledRef.current) {
        stopWatching();
        return;
      }

      if (nextState === 'active') {
        startWatching();
      } else {
        stopWatching();
      }
    };

    const subscription = AppState.addEventListener('change', handleAppState);

    return () => {
      isMountedRef.current = false;
      stopWatching();
      subscription.remove();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return { smoothedHeading };
}
