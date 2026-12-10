import { useEffect, useState } from 'react';
import {
  cancelAnimation,
  Easing,
  runOnJS,
  runOnUI,
  useAnimatedReaction,
  useReducedMotion,
  useSharedValue,
  withTiming,
  type DerivedValue,
  type SharedValue,
} from 'react-native-reanimated';

import { fireRigidImpactHaptic, fireSelectionHaptic, fireSuccessHaptic } from '@/utils/haptics';
import { useSettingsStore } from '@/stores/settingsStore';

import { playSfx, stopSfx, type Sfx } from './sfx';

/** Every Wrapped card plays its one entrance inside this window and then stands still. */
export const ENTRANCE_MS = 2000;

/** A finished timeline: what a still card, the export and Reduce Motion show. */
export const END = ENTRANCE_MS;

type Ease = (x: number) => number;

/** Plain worklet curves, so every layer can read them straight from the clock on the UI thread. */
export const ease: Record<'linear' | 'out' | 'outSoft' | 'in' | 'inQuad' | 'inOut' | 'chalk', Ease> = {
  linear: (x) => {
    'worklet';
    return x;
  },
  out: (x) => {
    'worklet';
    return 1 - Math.pow(1 - x, 4);
  },
  outSoft: (x) => {
    'worklet';
    return 1 - Math.pow(1 - x, 3);
  },
  in: (x) => {
    'worklet';
    return x * x * x;
  },
  inQuad: (x) => {
    'worklet';
    return x * x;
  },
  inOut: (x) => {
    'worklet';
    return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2;
  },
  chalk: (x) => {
    'worklet';
    return -(Math.cos(Math.PI * x) - 1) / 2;
  },
};

/** 0 before `start`, 1 after `start + duration`, eased in between. */
export function seg(t: number, start: number, duration: number, easing: Ease = ease.out): number {
  'worklet';
  if (t <= start) return 0;
  if (t >= start + duration) return 1;
  return easing((t - start) / duration);
}

export function mix(from: number, to: number, p: number): number {
  'worklet';
  return from + (to - from) * p;
}

/**
 * A hanging thing let go at `amplitude` degrees: a damped pendulum that ends at 0.
 * `p` is 0..1 of the swing, `swings` the number of half periods it takes.
 */
export function pendulum(p: number, amplitude: number, swings = 3.2): number {
  'worklet';
  if (p >= 1) return 0;
  const decay = Math.exp(-4.2 * p);
  return amplitude * decay * Math.cos(Math.PI * swings * p) * (1 - p * p);
}

/** A hanging thing caught by its chains: kicks out from rest, two half swings, settles at 0. */
export function catchSwing(p: number, amplitude: number): number {
  'worklet';
  if (p <= 0 || p >= 1) return 0;
  return amplitude * Math.sin(Math.PI * 2 * p) * (1 - p) * (1 - p);
}

/** A hit that rattles the frame: a few fast swings that die out inside `duration`. */
export function shake(t: number, at: number, duration: number, amplitude: number, swings = 3.5): number {
  'worklet';
  if (t <= at || t >= at + duration) return 0;
  const k = (t - at) / duration;
  return amplitude * (1 - k) * (1 - k) * Math.sin(Math.PI * 2 * swings * k);
}

/**
 * Squash and stretch of something heavy landing: returns `s` for
 * `scaleX: 1 + s, scaleY: 1 - s`, first flattened, then stretched, then still.
 */
export function squash(t: number, at: number, duration: number, amount: number): number {
  'worklet';
  if (t <= at || t >= at + duration) return 0;
  const k = (t - at) / duration;
  return amount * Math.sin(Math.PI * 2 * k) * (1 - k);
}

/**
 * The card's master clock in milliseconds, 0 → ENTRANCE_MS once on mount.
 * Every element reads its own window from it, like layers on a timeline.
 * Reduce Motion and still renders start at the end. With a `gate`, the clock
 * waits on the UI thread until the gate reaches 1, so the entrance starts the
 * frame the card is fully in.
 */
export function useTimeline(still = false, paused = false, gate?: DerivedValue<number>): SharedValue<number> {
  const reduced = useReducedMotion();
  const t = useSharedValue(still || reduced ? END : 0);
  const live = useSharedValue(0);
  useEffect(() => {
    if (still || !reduced) return;
    t.value = END;
    fireWrappedHaptic('land');
  }, [reduced, still, t]);
  useEffect(() => {
    if (still || reduced) return;
    if (paused) {
      live.value = 0;
      cancelAnimation(t);
      return;
    }
    runOnUI(() => {
      'worklet';
      live.value = 1;
      if ((!gate || gate.value >= 1) && t.value < END) t.value = withTiming(END, { duration: END - t.value, easing: Easing.linear });
    })();
    return () => cancelAnimation(t);
  }, [paused, reduced, still, t, live, gate]);
  useAnimatedReaction(
    () => (gate ? gate.value >= 1 : true),
    (open, was) => {
      if (open && was === false && live.get() === 1 && t.get() < END) t.set(withTiming(END, { duration: END - t.get(), easing: Easing.linear }));
    },
  );
  return t;
}

export type WrappedHaptic = 'tick' | 'hit' | 'land';

export function fireWrappedHaptic(kind: WrappedHaptic): void {
  if (!useSettingsStore.getState().hapticEnabled) return;
  if (kind === 'tick') fireSelectionHaptic();
  else if (kind === 'hit') fireRigidImpactHaptic();
  else fireSuccessHaptic();
}

/** Fires a haptic each time the clock passes one of `marks` (ms). */
export function useHapticMarks(t: SharedValue<number>, marks: readonly number[], kind: WrappedHaptic): void {
  useAnimatedReaction(
    () => {
      let passed = 0;
      for (let i = 0; i < marks.length; i++) if (t.value >= marks[i]) passed++;
      return passed;
    },
    (passed, previous) => {
      if (previous !== null && passed > previous && t.value < END) runOnJS(fireWrappedHaptic)(kind);
    },
  );
}

/** Plays (or stops) an effect each time the clock passes one of `marks` (ms) while the card is playing. */
export function useSoundMarks(t: SharedValue<number>, marks: readonly number[], sound: Sfx, action: 'play' | 'stop' = 'play'): void {
  useAnimatedReaction(
    () => {
      let passed = 0;
      for (let i = 0; i < marks.length; i++) if (t.value >= marks[i]) passed++;
      return passed;
    },
    (passed, previous) => {
      if (previous !== null && passed > previous && t.value < END) runOnJS(action === 'play' ? playSfx : stopSfx)(sound);
    },
  );
}

/** A number that counts with the clock, rendered from JS only when the integer changes. */
export function useCountUp(t: SharedValue<number>, target: number, start: number, duration: number, easing = ease.outSoft): number {
  const [value, setValue] = useState(() => (t.value >= start + duration ? target : 0));
  useAnimatedReaction(
    () => Math.round(target * seg(t.value, start, duration, easing)),
    (next, previous) => {
      if (next !== previous) runOnJS(setValue)(next);
    },
  );
  return value;
}
