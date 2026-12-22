/** Two-way sync of pubs ticked off as visited; see pubMarksSync. */

import { createPubMarksClient } from './pubMarksClient';
import { createPubMarksQueue } from './pubMarksQueue';
import { createPubMarksSync } from './pubMarksSync';
import {
  useVisitedMarksStore,
  visitedMarksStorage,
  wipeVisitedMarksForAccountBoundary,
} from '@/stores/visitedMarksStore';

const client = createPubMarksClient<'visited'>({
  endpoint: '/v1/pub-visited-marks',
  listKey: 'visited',
  submitSource: 'visited_mark_submit',
  fetchSource: 'visited_marks_fetch',
});

const queue = createPubMarksQueue<'visited'>({
  storageKey: 'na-pivo-visited-marks-queue',
  flag: 'visited',
  submit: client.submit,
});

const sync = createPubMarksSync<'visited'>({
  flag: 'visited',
  sendsCity: true,
  fetchAll: client.fetchAll,
  enqueue: queue.enqueue,
  flush: queue.flush,
  getRemovalKeys: queue.getRemovalKeys,
  getMarks: () => useVisitedMarksStore.getState().marks,
  subscribe: (listener) => useVisitedMarksStore.subscribe((state) => listener(state.marks)),
  hydrate: (server, removed) => useVisitedMarksStore.getState().hydrateMarks(server, removed),
  wipe: wipeVisitedMarksForAccountBoundary,
  isStorageSettled: visitedMarksStorage.isSettled,
  waitForStorage: visitedMarksStorage.wait,
});

export const flushVisitedMarksQueue = queue.flush;
export const clearVisitedMarksQueue = queue.clear;
export const clearLocalVisitedMarks = sync.clearLocal;
export const installVisitedMarksSync = sync.install;
export const restoreVisitedMarks = sync.restore;
