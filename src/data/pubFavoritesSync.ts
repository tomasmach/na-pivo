/** Two-way sync of favourite pubs; see pubMarksSync. */

import {
  enqueueFavoriteOp,
  flushPubFavoritesQueue,
  getQueuedFavoriteRemovalKeys,
} from './pubFavoritesQueue';
import { fetchFavorites } from './pubFavoritesClient';
import { createPubMarksSync } from './pubMarksSync';
import {
  isFavoritesStorageSettled,
  usePubFavoritesStore,
  waitForFavoritesStorage,
  wipeFavoritesForAccountBoundary,
} from '@/stores/pubFavoritesStore';

const sync = createPubMarksSync<'favorite'>({
  flag: 'favorite',
  sendsCity: false,
  fetchAll: async (signal) => {
    const server = await fetchFavorites(signal);
    return server && { marks: server.favorites, removed: server.removed };
  },
  enqueue: enqueueFavoriteOp,
  flush: flushPubFavoritesQueue,
  getRemovalKeys: getQueuedFavoriteRemovalKeys,
  getMarks: () => usePubFavoritesStore.getState().favorites,
  subscribe: (listener) => usePubFavoritesStore.subscribe((state) => listener(state.favorites)),
  hydrate: (server, removed) =>
    usePubFavoritesStore
      .getState()
      .hydrateFavorites(server.map(({ pubKey, mark }) => ({ pubKey, favorite: mark })), removed),
  wipe: wipeFavoritesForAccountBoundary,
  isStorageSettled: isFavoritesStorageSettled,
  waitForStorage: waitForFavoritesStorage,
});

export const clearLocalPubFavorites = sync.clearLocal;
export const runWithoutPubFavoritesSync = sync.runWithoutSync;
export const installPubFavoritesSync = sync.install;
export const restorePubFavorites = sync.restore;
