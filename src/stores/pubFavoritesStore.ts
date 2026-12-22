/**
 * Srdcovky — the pubs a user saved with the heart on the pub page. Private to
 * the account; rules in pubMarks, sync in pubFavoritesSync.
 */

import AsyncStorage from '@react-native-async-storage/async-storage';
import { create } from 'zustand';
import { createJSONStorage, persist } from 'zustand/middleware';

import {
  createStorageGate,
  mergeServerPubMarks,
  movePubMark,
  newPubMark,
  sanitizePubMarks,
  withoutPubMark,
  type PubMark,
  type PubMarkInput,
} from './pubMarks';

export { findPubMarkKey as findFavoriteKey, isSameVenue } from './pubMarks';
export type PubFavorite = PubMark;
export type PubFavoriteInput = PubMarkInput;

interface PubFavoritesState {
  favorites: Record<string, PubFavorite>;
  /** Save or remove a pub; returns true when the pub is saved afterwards. */
  toggleFavorite: (pubKey: string, pub: PubFavoriteInput) => boolean;
  /** Save a pub, replacing whatever heart its cell held. */
  saveFavorite: (pubKey: string, pub: PubFavoriteInput) => void;
  /** Move the heart of a pub whose id changed with its pin (a pub added in the app). */
  movePubFavorite: (fromId: string, pub: PubFavoriteInput) => void;
  /**
   * Merge server favourites (the PULL side of sync). Last write wins. `removed`
   * drops local hearts removed on another device unless the local one is newer.
   */
  hydrateFavorites: (
    serverFavorites: { pubKey: string; favorite: PubFavorite }[],
    removed?: { pubKey: string; updatedAt: string }[],
  ) => void;
}

/** Keep only well-formed entries from persisted storage. Exported for tests. */
export function sanitizeFavorites(persisted: unknown): Record<string, PubFavorite> {
  return sanitizePubMarks((persisted as { favorites?: unknown } | null)?.favorites);
}

const storage = createStorageGate();

/** Wipe favourites at an account boundary, including a launch read still in flight. */
export function wipeFavoritesForAccountBoundary(): void {
  storage.discard();
  usePubFavoritesStore.setState({ favorites: {} });
}

export const usePubFavoritesStore = create<PubFavoritesState>()(
  persist(
    (set, get) => ({
      favorites: {},

      toggleFavorite: (pubKey, pub) => {
        const current = get().favorites;
        if (current[pubKey]) {
          set({ favorites: withoutPubMark(current, pubKey) });
          return false;
        }
        set({ favorites: { ...current, [pubKey]: newPubMark(pub) } });
        return true;
      },

      saveFavorite: (pubKey, pub) => set({ favorites: { ...get().favorites, [pubKey]: newPubMark(pub) } }),

      movePubFavorite: (fromId, pub) => {
        const current = get().favorites;
        const next = movePubMark(current, fromId, pub);
        if (next !== current) set({ favorites: next });
      },

      hydrateFavorites: (serverFavorites, removed = []) => {
        const current = get().favorites;
        const server = serverFavorites.map(({ pubKey, favorite }) => ({ pubKey, mark: favorite }));
        const next = mergeServerPubMarks(current, server, removed);
        if (next !== current) set({ favorites: next });
      },
    }),
    {
      name: 'na-pivo-pub-favorites',
      version: 0,
      storage: createJSONStorage(() => AsyncStorage),
      partialize: (state) => ({ favorites: state.favorites }),
      merge: (persisted, current) =>
        storage.isDiscarded() ? current : { ...current, favorites: sanitizeFavorites(persisted) },
      onRehydrateStorage: storage.onRehydrateStorage,
    },
  ),
);

export const isFavoritesStorageSettled = storage.isSettled;
export const waitForFavoritesStorage = storage.wait;
