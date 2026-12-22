/**
 * Two-way sync shared by the private per-pub marks, wired like pubRatingsSync.
 *
 * PUSH: `install` diffs every store change into a queued save or removal, so
 * the button only touches the store.
 * PULL: `restore` merges the server set on launch (last write wins), drops
 * marks removed on another device, pushes local marks the server lacks or has
 * older, and flushes.
 * Hydration runs under `suppressSync` so pulled data is not echoed back.
 */

import type { FetchedPubMarks, PubMarkFlag, WirePubMarkUpsert } from './pubMarksClient';
import type { PubMarkQueueItem } from './pubMarksQueue';
import type { PubMark, PubMarks, ServerPubMark, ServerPubMarkRemoval } from '@/stores/pubMarks';

export interface PubMarksSyncSource<F extends PubMarkFlag> {
  flag: F;
  sendsCity: boolean;
  fetchAll: (signal?: AbortSignal) => Promise<FetchedPubMarks | null>;
  enqueue: (item: PubMarkQueueItem<F>) => Promise<void>;
  flush: () => Promise<void>;
  getRemovalKeys: () => Promise<Set<string>>;
  getMarks: () => PubMarks;
  subscribe: (listener: (marks: PubMarks) => void) => () => void;
  hydrate: (server: ServerPubMark[], removed: ServerPubMarkRemoval[]) => void;
  wipe: () => void;
  isStorageSettled: () => boolean;
  waitForStorage: () => Promise<void>;
}

export function createPubMarksSync<F extends PubMarkFlag>(source: PubMarksSyncSource<F>) {
  let suppressSync = false;
  /** Bumped by every account-boundary wipe; a pull that straddles one is dropped. */
  let boundaryGeneration = 0;
  /** Marks removed on this phone while a pull is in flight. */
  const removedDuringPull = new Set<string>();
  let pullsInFlight = 0;

  function payload(mark: PubMark, saved: boolean, updatedAt: string): WirePubMarkUpsert<F> {
    return {
      name: mark.name,
      lat: mark.lat,
      lng: mark.lng,
      ...(source.sendsCity && mark.city ? { city: mark.city } : {}),
      external_id: mark.externalId ?? null,
      [source.flag]: saved,
      updated_at: updatedAt,
    } as WirePubMarkUpsert<F>;
  }

  function enqueueSave(pubKey: string, mark: PubMark): void {
    void source.enqueue({ pubKey, payload: payload(mark, true, mark.updatedAt) });
  }

  function enqueueRemoval(pubKey: string, mark: PubMark): void {
    void source.enqueue({ pubKey, payload: payload(mark, false, new Date().toISOString()) });
  }

  /** Run local-only changes without syncing them. */
  function runWithoutSync(task: () => void): void {
    const previous = suppressSync;
    suppressSync = true;
    try {
      task();
    } finally {
      suppressSync = previous;
    }
  }

  /**
   * Wipe this device's marks at an account boundary (logout, deletion, reset
   * sign-in) without syncing the wipe, and void any pull already under way so
   * the outgoing account's marks never land under the next one.
   */
  function clearLocal(): void {
    boundaryGeneration += 1;
    runWithoutSync(source.wipe);
  }

  /** Subscribe to the store and push every change. Installed once per process. */
  function install(): () => void {
    let prev = source.getMarks();
    return source.subscribe((next) => {
      if (next === prev) return;
      // Marks loaded from the phone's storage are not a change to push.
      if (suppressSync || !source.isStorageSettled()) {
        prev = next;
        return;
      }
      const before = prev;
      prev = next;
      for (const [pubKey, mark] of Object.entries(next)) {
        if (before[pubKey] !== mark) enqueueSave(pubKey, mark);
      }
      for (const [pubKey, mark] of Object.entries(before)) {
        if (pubKey in next) continue;
        if (pullsInFlight > 0) removedDuringPull.add(pubKey);
        enqueueRemoval(pubKey, mark);
      }
    });
  }

  async function restoreOnce(signal?: AbortSignal): Promise<boolean> {
    const generation = boundaryGeneration;
    // Merge into the stored marks: a storage read landing after the pull would
    // replace the server's rows and push them back as removals.
    await source.waitForStorage();
    await source.flush();
    const server = await source.fetchAll(signal);
    if (server === null) return false;
    // The account changed while we waited: this answer belongs to someone else.
    if (generation !== boundaryGeneration) return false;
    // Read removals after the pull too, so a mark taken off meanwhile stays off.
    const pendingRemovals = await source.getRemovalKeys();
    for (const pubKey of removedDuringPull) pendingRemovals.add(pubKey);
    if (generation !== boundaryGeneration) return false;

    const serverByKey = new Map<string, PubMark>();
    for (const wire of server.marks) {
      if (pendingRemovals.has(wire.cache_key)) continue;
      serverByKey.set(wire.cache_key, {
        name: wire.name,
        lat: wire.lat,
        lng: wire.lng,
        ...(wire.city ? { city: wire.city } : {}),
        ...(wire.external_id ? { externalId: wire.external_id } : {}),
        updatedAt: wire.updated_at,
      });
    }
    const removed = server.removed
      .filter((wire) => !pendingRemovals.has(wire.cache_key))
      .map((wire) => ({ pubKey: wire.cache_key, updatedAt: wire.updated_at }));

    // A mark removed on another device leaves this one too, so it is not
    // pushed back below.
    runWithoutSync(() => {
      source.hydrate([...serverByKey].map(([pubKey, mark]) => ({ pubKey, mark })), removed);
    });

    for (const [pubKey, local] of Object.entries(source.getMarks())) {
      if (pendingRemovals.has(pubKey)) continue;
      const remote = serverByKey.get(pubKey);
      if (!remote || Date.parse(local.updatedAt) > Date.parse(remote.updatedAt)) {
        enqueueSave(pubKey, local);
      }
    }

    await source.flush();
    return true;
  }

  /** Pull + merge the server marks, push what the server lacks, flush. */
  async function restore(signal?: AbortSignal): Promise<boolean> {
    pullsInFlight += 1;
    try {
      return await restoreOnce(signal);
    } finally {
      pullsInFlight -= 1;
      if (pullsInFlight === 0) removedDuringPull.clear();
    }
  }

  return { install, restore, runWithoutSync, clearLocal };
}
