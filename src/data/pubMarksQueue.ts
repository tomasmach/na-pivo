/**
 * Persistent retry queue shared by the private per-pub marks.
 *
 * Mirrors pubRatingsQueue: each save or removal is persisted to AsyncStorage
 * before the first send and retried on launch and foreground. A mark is state,
 * not an event, so a new operation for a pubKey replaces the pending one (last
 * write wins) and rapid taps collapse into one delivery.
 *
 * Keep/drop: 'ok' drops, 'permanent-error' (400/422) drops, 'retry' keeps. A
 * save over the account cap answers 409 and is retried, never lost.
 */

import { createCoalescingFlush, createQueueLock, createQueueStorage } from './createQueue';
import { geohash8 } from './geohash';
import type { PubMarkFlag, SubmitPubMarkResult, WirePubMarkUpsert } from './pubMarksClient';

/** One item per pub; only bites with hundreds of saves while offline. */
const MAX_QUEUE_LENGTH = 500;

export interface PubMarkQueueItem<F extends PubMarkFlag> {
  pubKey: string;
  payload: WirePubMarkUpsert<F>;
}

export function createPubMarksQueue<F extends PubMarkFlag>({
  storageKey,
  flag,
  submit,
}: {
  storageKey: string;
  flag: F;
  submit: (payload: WirePubMarkUpsert<F>, signal?: AbortSignal) => Promise<SubmitPubMarkResult>;
}) {
  type Item = PubMarkQueueItem<F>;

  function isQueueItem(value: unknown): value is Item {
    const item = value as Item;
    const p = item?.payload;
    return (
      !!item &&
      typeof item.pubKey === 'string' &&
      !!p &&
      typeof p.lat === 'number' &&
      Math.abs(p.lat) <= 90 &&
      typeof p.lng === 'number' &&
      Math.abs(p.lng) <= 180 &&
      typeof p[flag] === 'boolean' &&
      typeof p.updated_at === 'string' &&
      Number.isFinite(Date.parse(p.updated_at)) &&
      // The server deletes the cell of the point, so it must be the cell named here.
      geohash8(p.lat, p.lng) === item.pubKey
    );
  }

  /**
   * Cap the queue by dropping the oldest saves only. A lost removal would let
   * the next pull bring the mark back, so removals always stay.
   */
  function capped(queue: Item[]): Item[] {
    let excess = queue.length - MAX_QUEUE_LENGTH;
    return queue.filter((item) => {
      if (excess <= 0 || !item.payload[flag]) return true;
      excess -= 1;
      return false;
    });
  }

  const { load: loadQueue, save: saveQueue } = createQueueStorage<Item>(storageKey, isQueueItem);
  const runMutation = createQueueLock();

  /**
   * Deliver outside the storage lock, like the visits queue: a slow request must
   * not keep the next tap from being saved. An account-boundary clear aborts the
   * loop, so the previous account's marks are never sent under the next session.
   */
  async function flushUnlocked(signal: AbortSignal): Promise<void> {
    const queue = await runMutation(loadQueue);
    if (queue.length === 0) return;

    const attempted = new Map<string, string>();
    const settled = new Set<string>();
    for (const item of queue) {
      if (signal.aborted) break;
      attempted.set(item.pubKey, JSON.stringify(item));
      if ((await submit(item.payload, signal)) !== 'retry') settled.add(item.pubKey);
    }

    // Re-read: a newer change for a pubKey that landed mid-flush must survive.
    await runMutation(async () => {
      const current = await loadQueue();
      await saveQueue(
        current.filter((item) => {
          const sig = attempted.get(item.pubKey);
          if (sig === undefined || sig !== JSON.stringify(item)) return true;
          return !settled.has(item.pubKey);
        }),
      );
    });
  }

  const { flush, abortInFlight } = createCoalescingFlush(flushUnlocked);

  return {
    /** Retry pending operations. Called on launch and foreground. Never throws. */
    flush: (): Promise<void> => flush(),

    /** Pending removals, so a restore does not bring a removed mark back. */
    getRemovalKeys: async (): Promise<Set<string>> => {
      const queue = await runMutation(loadQueue);
      return new Set(queue.filter((item) => !item.payload[flag]).map((item) => item.pubKey));
    },

    /** Save one operation (replacing any pending one for the pub), then flush. */
    enqueue: async (item: Item): Promise<void> => {
      await runMutation(async () => {
        const queue = await loadQueue();
        const deduped = queue.filter((existing) => existing.pubKey !== item.pubKey);
        deduped.push(item);
        await saveQueue(capped(deduped));
      });
      await flush();
    },

    /** Drop pending operations without sending them (account boundary). */
    clear: (): Promise<void> => {
      abortInFlight();
      return runMutation(async () => {
        await saveQueue([]);
      });
    },
  };
}
