/**
 * Persistent retry queue for private drink edits.
 *
 * A corrected beer name should apply locally immediately and eventually reach
 * the backend. Updates are keyed by client_id and deduped last-write-wins so a
 * user can fix the same typo twice while offline without building a backlog.
 */

import { updateDrink, type DrinkUpdate } from './drinksClient';
import { flushDrinksQueue } from './drinksQueue';
import { isDrinkType, isServingType } from '@/drinks/drinkTypes';
import { createQueueStorage, createQueueLock, createCoalescingFlush } from './createQueue';
import { registerDrinkRetryFlush, shouldPauseDrinkSync } from './drinksRateLimit';

const STORAGE_KEY = 'na-pivo-update-drinks-queue';
const MAX_QUEUE_LENGTH = 200;

export interface DrinkUpdateEntry extends DrinkUpdate {
  client_id: string;
}

const PLACE_KEYS = ['name', 'lat', 'lng', 'city', 'external_id'];
const UPDATE_KEYS = ['beer_name', 'drink_type', 'price_czk', 'volume_ml', 'serving_type', 'drank_at', ...PLACE_KEYS];

function isDrinkUpdateEntry(entry: unknown): entry is DrinkUpdateEntry {
  if (!entry || typeof entry !== 'object' || Array.isArray(entry)) return false;
  const e = entry as Record<string, unknown>;
  const keys = Object.keys(e).filter((key) => key !== 'client_id');
  if (
    typeof e.client_id !== 'string' || keys.length === 0 ||
    keys.some((key) => !UPDATE_KEYS.includes(key))
  ) return false;
  if ('beer_name' in e && (typeof e.beer_name !== 'string' || !e.beer_name.trim())) return false;
  if ('drink_type' in e && !isDrinkType(e.drink_type)) return false;
  if ('serving_type' in e && !isServingType(e.serving_type)) return false;
  if ('price_czk' in e && e.price_czk !== null &&
    (typeof e.price_czk !== 'number' || !Number.isFinite(e.price_czk) || e.price_czk < 0)) return false;
  if ('volume_ml' in e && e.volume_ml !== null &&
    (typeof e.volume_ml !== 'number' || !Number.isFinite(e.volume_ml) || e.volume_ml <= 0)) return false;
  if ('drank_at' in e && (typeof e.drank_at !== 'string' || !Number.isFinite(Date.parse(e.drank_at)))) return false;
  if (PLACE_KEYS.some((key) => key in e)) {
    if (typeof e.name !== 'string' || !e.name.trim()) return false;
    if (typeof e.lat !== 'number' || !Number.isFinite(e.lat) || typeof e.lng !== 'number' || !Number.isFinite(e.lng)) return false;
    if ('city' in e && typeof e.city !== 'string') return false;
    if ('external_id' in e && e.external_id !== null && typeof e.external_id !== 'string') return false;
  }
  return true;
}

const { load: loadQueue, save: saveQueue } = createQueueStorage<DrinkUpdateEntry>(
  STORAGE_KEY,
  isDrinkUpdateEntry,
);

/** Serializes only AsyncStorage mutations. Network delivery deliberately runs
 *  outside this lock so a slow/offline flush cannot block a fresh edit from
 *  being persisted immediately. */
const runMutation = createQueueLock();

function withoutPlace(entry: DrinkUpdateEntry): DrinkUpdateEntry {
  const rest: Record<string, unknown> = { ...entry };
  for (const key of PLACE_KEYS) delete rest[key];
  return rest as unknown as DrinkUpdateEntry;
}

function signature(entry: DrinkUpdateEntry): string {
  return JSON.stringify(entry);
}

async function flushUnlocked(signal: AbortSignal): Promise<void> {
  if (await shouldPauseDrinkSync()) return;
  await flushDrinksQueue();
  const queue = await runMutation(loadQueue);
  if (queue.length === 0) return;

  const attempted = new Map<string, string>();
  const settled = new Set<string>();
  for (const entry of queue) {
    // Stop before delivering the next update once an account-boundary clear has
    // aborted us, so a previous account's queued drink updates are never sent
    // under the session that replaces this one. (An update already in flight
    // keeps the token it captured before the boundary, so it still lands on the
    // right account.)
    if (signal.aborted) break;
    attempted.set(entry.client_id, signature(entry));
    const { client_id, ...update } = entry;
    const result = await updateDrink(client_id, update, signal);
    if (result !== 'retry') settled.add(entry.client_id);
    if (result === 'retry' && await shouldPauseDrinkSync()) break;
  }

  await runMutation(async () => {
    const current = await loadQueue();
    const remaining = current.filter((entry) => {
      const sig = attempted.get(entry.client_id);
      if (sig === undefined || sig !== signature(entry)) return true;
      return !settled.has(entry.client_id);
    });
    await saveQueue(remaining);
  });
}

export async function enqueueDrinkUpdate(entry: DrinkUpdateEntry): Promise<void> {
  await runMutation(async () => {
    const queue = await loadQueue();
    const deduped = queue.filter((queued) => queued.client_id !== entry.client_id);
    // A rename in the restored UI must preserve unsent price/type edits from 2.0.
    const previous = queue.find((queued) => queued.client_id === entry.client_id);
    const kept = previous && 'name' in entry ? withoutPlace(previous) : previous;
    deduped.push({ ...kept, ...entry });
    await saveQueue(deduped.slice(-MAX_QUEUE_LENGTH));
  });
  await flushUpdateDrinksQueue();
}

/** Drinks with an edit that has not reached the backend yet. */
export async function getQueuedUpdateIds(): Promise<Set<string>> {
  return new Set((await runMutation(loadQueue)).map((entry) => entry.client_id));
}

export function removeQueuedDrinkUpdate(clientId: string): Promise<boolean> {
  return runMutation(async () => {
    const queue = await loadQueue();
    const filtered = queue.filter((entry) => entry.client_id !== clientId);
    if (filtered.length === queue.length) return false;
    await saveQueue(filtered);
    return true;
  });
}

const { flush: _flush, abortInFlight } = createCoalescingFlush(flushUnlocked);

export function clearUpdateDrinksQueue(): Promise<void> {
  // Cancel any in-flight flush first: its network loop runs outside runMutation,
  // so without this it could keep sending the previous account's drink updates
  // under the session that replaces this one.
  abortInFlight();
  return runMutation(async () => {
    await saveQueue([]);
  });
}

/**
 * Retries all pending updates. Never throws. Trailing-edge coalesced (see
 * createCoalescingFlush): an update enqueued mid-flight is still delivered
 * without waiting for the next launch.
 */
export function flushUpdateDrinksQueue(): Promise<void> {
  return _flush();
}

registerDrinkRetryFlush(flushUpdateDrinksQueue);
