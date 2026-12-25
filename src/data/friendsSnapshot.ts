/**
 * Persisted snapshot of the last successful Parta dashboard.
 *
 * The social graph (friends, shared evenings, live cards) is expensive to
 * refetch and useless when offline. On every successful `fetchFriendsDashboard`
 * we stash the already-parsed dashboard here; on mount the Parta tab hydrates
 * from it BEFORE the network resolves, so an offline cold start shows the graph
 * instead of an empty tab.
 *
 * The blob is the user's social graph → sensitive. The storage key is registered
 * in `PRIVATE_STORAGE_KEYS` (privateAccountData.ts) so logout / account-switch
 * wipes it alongside the queues. Best-effort throughout: a failed read/write just
 * means the app falls back to a network fetch.
 */

import AsyncStorage from '@react-native-async-storage/async-storage';

import type { FriendPresence, FriendsDashboard } from './friendsClient';
import type { PartaPlan } from './partaPlansClient';

export const FRIENDS_DASHBOARD_SNAPSHOT_KEY = 'na-pivo-friends-dashboard';
/** Last-known Parta invitations, so they show with the rest of the tab instead of waiting for the network. */
export const PARTA_PLANS_SNAPSHOT_KEY = 'na-pivo-parta-plans';

interface StoredSnapshot {
  savedAt: number;
  dashboard: FriendsDashboard;
}

export interface FriendsDashboardSnapshot {
  /** Epoch ms when the snapshot was written — lets the UI show a "stale" cue. */
  savedAt: number;
  dashboard: FriendsDashboard;
}

/**
 * Account-boundary generation. `clearFriendsDashboardSnapshot()` bumps it (called
 * from clearLocalPrivateAccountData on logout / delete / password reset). A
 * dashboard fetch captures the generation via {@link snapshotGeneration} BEFORE it
 * begins; its fire-and-forget write is dropped if the generation moved in the
 * meantime, so an in-flight fetch that resolves after the session rotates cannot
 * re-persist the previous account's social graph under the next account. This
 * mirrors the queue `abortInFlight` guard (see createQueue.ts).
 */
let boundaryGeneration = 0;

/** The current account-boundary generation, captured before a dashboard fetch. */
export function snapshotGeneration(): number {
  return boundaryGeneration;
}

/**
 * Persist the latest dashboard. Never throws. `generation` is the value
 * {@link snapshotGeneration} returned before the fetch started; the write is
 * suppressed (and any blob that raced in is removed) once an account-boundary
 * clear has bumped the generation.
 */
export async function saveFriendsDashboardSnapshot(
  dashboard: FriendsDashboard,
  generation: number,
): Promise<void> {
  if (generation !== boundaryGeneration) return;
  try {
    const payload: StoredSnapshot = { savedAt: Date.now(), dashboard };
    await AsyncStorage.setItem(FRIENDS_DASHBOARD_SNAPSHOT_KEY, JSON.stringify(payload));
    // A boundary clear that landed while we were writing would otherwise leave our
    // just-written blob behind — undo it if the generation moved mid-write.
    if (generation !== boundaryGeneration) {
      await AsyncStorage.removeItem(FRIENDS_DASHBOARD_SNAPSHOT_KEY);
    }
  } catch {
    // Snapshot is a convenience cache; a write failure just means no offline seed.
  }
}

/** The server's "Teď venku" window; a sitting last seen before it says nothing about tonight. */
export const PRESENCE_WINDOW_MS = 180 * 60_000;

/** Load the last persisted dashboard without sittings that have ended since, or null when absent / unreadable. */
export async function loadFriendsDashboardSnapshot(now = Date.now()): Promise<FriendsDashboardSnapshot | null> {
  try {
    const raw = await AsyncStorage.getItem(FRIENDS_DASHBOARD_SNAPSHOT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<StoredSnapshot>;
    if (
      !parsed ||
      typeof parsed.savedAt !== 'number' ||
      !parsed.dashboard ||
      !Array.isArray((parsed.dashboard as FriendsDashboard).friends)
    ) {
      return null;
    }
    const dashboard = parsed.dashboard as FriendsDashboard;
    const isRecent = (row: FriendPresence) => now - Date.parse(row.lastSeenAt) < PRESENCE_WINDOW_MS;
    return {
      savedAt: parsed.savedAt,
      dashboard: {
        // A snapshot written by an older build has no presence keys at all, and
        // the screen reads them unconditionally. Backfill rather than reject —
        // a cold start offline should still show the last-known graph.
        ...dashboard,
        presence: Array.isArray(dashboard.presence) ? dashboard.presence.filter(isRecent) : [],
        myPresence: dashboard.myPresence && isRecent(dashboard.myPresence) ? dashboard.myPresence : null,
      },
    };
  } catch {
    return null;
  }
}

/** Persist the shown invitations under the same account-boundary guard as the dashboard. Never throws. */
export async function savePartaPlansSnapshot(plans: PartaPlan[], generation: number): Promise<void> {
  if (generation !== boundaryGeneration) return;
  try {
    await AsyncStorage.setItem(PARTA_PLANS_SNAPSHOT_KEY, JSON.stringify(plans));
    if (generation !== boundaryGeneration) await AsyncStorage.removeItem(PARTA_PLANS_SNAPSHOT_KEY);
  } catch {
    // Without a saved copy the invitations just wait for the network.
  }
}

function isProfile(value: unknown): boolean {
  return !!value && typeof (value as { displayName?: unknown }).displayName === 'string';
}

function isRenderablePlan(value: unknown): value is PartaPlan {
  const plan = value as Partial<PartaPlan> | null;
  return (
    !!plan &&
    typeof plan.id === 'string' &&
    isProfile(plan.account) &&
    typeof plan.expiresAt === 'string' &&
    Array.isArray(plan.responses?.goingProfiles) &&
    plan.responses.goingProfiles.every(isProfile)
  );
}

/** The saved invitations that have not expired yet, or null when absent / unreadable. */
export async function loadPartaPlansSnapshot(now = Date.now()): Promise<PartaPlan[] | null> {
  try {
    const raw = await AsyncStorage.getItem(PARTA_PLANS_SNAPSHOT_KEY);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return null;
    return parsed.filter(isRenderablePlan).filter((plan) => {
      const expires = Date.parse(plan.expiresAt);
      return Number.isNaN(expires) || expires > now;
    });
  } catch {
    return null;
  }
}

/**
 * Drop the persisted snapshot at an account boundary. Bumps the generation FIRST
 * so any in-flight dashboard fetch's pending write is suppressed rather than
 * re-creating the file after the session rotates. Never throws.
 */
export async function clearFriendsDashboardSnapshot(): Promise<void> {
  boundaryGeneration += 1;
  try {
    await AsyncStorage.multiRemove([FRIENDS_DASHBOARD_SNAPSHOT_KEY, PARTA_PLANS_SNAPSHOT_KEY]);
  } catch {
    // Nothing to do — the write guard above already blocks a stale re-persist.
  }
}
