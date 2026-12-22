/**
 * Pubs ticked off as visited, without a date or a drink. Private to the
 * account; rules in pubMarks, sync in visitedMarksSync. A tick never becomes a
 * diary visit, so it stays out of statistics, XP and leaderboards.
 */

import AsyncStorage from '@react-native-async-storage/async-storage';
import { create } from 'zustand';
import { createJSONStorage, persist } from 'zustand/middleware';

import { geohash8 } from '@/data/geohash';
import {
  createStorageGate,
  mergeServerPubMarks,
  movePubMark,
  newPubMark,
  sanitizePubMarks,
  withoutPubMark,
  type PubMarkInput,
  type PubMarks,
  type ServerPubMark,
  type ServerPubMarkRemoval,
} from './pubMarks';

interface VisitedMarksState {
  marks: PubMarks;
  addMark: (pub: PubMarkInput) => void;
  removeMark: (pubKey: string) => void;
  /** Move the tick of a pub whose id changed with its pin (a pub added in the app). */
  moveMark: (fromId: string, pub: PubMarkInput) => void;
  hydrateMarks: (server: ServerPubMark[], removed: ServerPubMarkRemoval[]) => void;
}

export const visitedMarksStorage = createStorageGate();

/** Wipe ticks at an account boundary, including a launch read still in flight. */
export function wipeVisitedMarksForAccountBoundary(): void {
  visitedMarksStorage.discard();
  useVisitedMarksStore.setState({ marks: {} });
}

export const useVisitedMarksStore = create<VisitedMarksState>()(
  persist(
    (set, get) => {
      const apply = (next: PubMarks) => {
        if (next !== get().marks) set({ marks: next });
      };
      return {
        marks: {},
        addMark: (pub) => apply({ ...get().marks, [geohash8(pub.lat, pub.lng)]: newPubMark(pub) }),
        removeMark: (pubKey) => apply(withoutPubMark(get().marks, pubKey)),
        moveMark: (fromId, pub) => apply(movePubMark(get().marks, fromId, pub)),
        hydrateMarks: (server, removed) => apply(mergeServerPubMarks(get().marks, server, removed)),
      };
    },
    {
      name: 'na-pivo-visited-marks',
      version: 0,
      storage: createJSONStorage(() => AsyncStorage),
      partialize: (state) => ({ marks: state.marks }),
      merge: (persisted, current) =>
        visitedMarksStorage.isDiscarded()
          ? current
          : { ...current, marks: sanitizePubMarks((persisted as { marks?: unknown } | null)?.marks) },
      onRehydrateStorage: visitedMarksStorage.onRehydrateStorage,
    },
  ),
);
