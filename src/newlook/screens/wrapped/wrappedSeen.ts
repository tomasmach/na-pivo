import AsyncStorage from '@react-native-async-storage/async-storage';

export const WRAPPED_SEEN_KEY = 'na-pivo-wrapped-2026-seen';

let seen = false;

/** Once per install. A failed read counts as seen, so broken storage never opens the recap on every launch. */
export async function wrappedSeen(): Promise<boolean> {
  if (seen) return true;
  try {
    seen = (await AsyncStorage.getItem(WRAPPED_SEEN_KEY)) != null;
  } catch {
    seen = true;
  }
  return seen;
}

/** Answers without storage: true once the stories have shown in this launch or were found seen. */
export function wrappedSeenNow(): boolean {
  return seen;
}

export function markWrappedSeen(): void {
  seen = true;
  void AsyncStorage.setItem(WRAPPED_SEEN_KEY, '1').catch(() => undefined);
}
