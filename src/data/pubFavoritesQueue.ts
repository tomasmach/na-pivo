/** Offline retry queue of favourite pubs; see pubMarksQueue. */

import { submitFavorite } from './pubFavoritesClient';
import { createPubMarksQueue } from './pubMarksQueue';

const queue = createPubMarksQueue<'favorite'>({
  storageKey: 'na-pivo-pub-favorites-queue',
  flag: 'favorite',
  submit: submitFavorite,
});

export const getQueuedFavoriteRemovalKeys = queue.getRemovalKeys;
export const enqueueFavoriteOp = queue.enqueue;
export const clearPubFavoritesQueue = queue.clear;
export const flushPubFavoritesQueue = queue.flush;
