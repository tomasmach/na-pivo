/**
 * Personal, private pub ratings — the "Stálo to za návrat?" memory.
 *
 * This is local-first: the user marks a pub they have been to with a thumbs up /
 * down, an optional quick memory tag and an optional free-text note in their own
 * words. It is NOT a public review,
 * not aggregated, and not shared — it is just the user's own memory of whether a
 * place was worth coming back to.
 *
 * It DOES sync to the backend now, but stays PRIVATE and per-account: a rating
 * moves to the server only so the SAME anonymous account sees the same ratings
 * across devices / after a reinstall. It is never exposed to other users. The
 * sync is bidirectional and runs entirely outside this store:
 *   - PUSH: pubRatingsSync.ts subscribes to `ratings` and diffs each change into
 *     an upsert/delete on pubRatingsQueue (a persistent best-effort retry queue).
 *   - PULL: restorePubRatings() fetches the server set on launch and calls
 *     `hydrateRatings` to merge it in (last-write-wins by updatedAt).
 * To stop a pull from echoing straight back out as a push, hydrate runs under a
 * module-level suppress flag in pubRatingsSync (see `hydrateRatings`).
 *
 * Ratings are keyed by `pubKey` (the geohash-8 cell), the exact same durable
 * place key the tally store uses for a session, so a rating made here lines up
 * with every evening at that pub. The backend re-derives the same geohash-8
 * cache_key from the lat/lng we send, so the keys line up across the wire.
 */

import { create } from 'zustand';
import { persist, createJSONStorage } from 'zustand/middleware';
import AsyncStorage from '@react-native-async-storage/async-storage';

/** Longest private note on a pub, the same in the old and the new look. */
export const PUB_NOTE_MAX_LENGTH = 280;

/** The personal verdict on a pub. */
export type PubVerdict = 'like' | 'dislike';

/** What a pub can be tagged with when rated with stars. */
export const PUB_TAGS = ['well_poured', 'fast_service', 'seating', 'noisy', 'slow_service', 'overpriced', 'regulars', 'never_again'] as const;
export type PubTag = (typeof PUB_TAGS)[number];
export const MAX_PUB_TAGS = 3;

/** A single private rating of one pub. */
export interface PubRating {
  /** Thumbs up / down. Optional so a user can leave only a tag or a note. */
  verdict?: PubVerdict;
  /** A quick preset tag value from the old thumbs sheet, kept for released apps. */
  tag?: string;
  /** A free-text note in the user's own words. */
  note?: string;
  /** 1–5 stars; these count, without the name of who gave them, into the pub ranking. */
  stars?: number;
  tags?: PubTag[];
  /** The pub's name as the rater saw it, for lists of rated pubs. */
  name?: string;
  /** ISO-8601 timestamp of the last change. */
  updatedAt: string;
}

/** What a single edit can change. */
export interface PubRatingInput {
  verdict?: PubVerdict;
  tag?: string;
  note?: string;
  stars?: number;
  tags?: PubTag[];
  name?: string;
}

interface PubRatingsState {
  /** Ratings keyed by pubKey (geohash-8 cell). */
  ratings: Record<string, PubRating>;
  /**
   * Merge a change into a pub's rating. Passing a field clears it when the value
   * is null/undefined/blank. When the resulting rating is empty (no verdict, tag
   * or note) the entry is removed entirely, so an "undone" rating leaves no
   * trace.
   */
  setRating: (pubKey: string, input: PubRatingInput) => void;
  /** Remove a pub's rating completely. */
  clearRating: (pubKey: string) => void;
  /**
   * Merge a batch of server ratings into local state (the PULL side of sync).
   * Last-write-wins by `updatedAt`: a server entry only overwrites the local one
   * when its `updatedAt` is strictly newer; local-only ratings are left
   * untouched (so a freshly-made local rating the server hasn't seen survives).
   * `removed` lists ratings removed on another device: the local copy goes away
   * unless it is newer than the removal.
   * Pure state merge — it does NOT enqueue anything; pubRatingsSync runs it under
   * the suppress flag so the resulting state change is not echoed back out.
   */
  hydrateRatings: (
    serverRatings: { pubKey: string; rating: PubRating }[],
    removed?: { pubKey: string; updatedAt: string }[],
  ) => void;
}

/** Trim a note to something worth keeping, or `undefined` when it is blank. */
function cleanText(value: string | undefined): string | undefined {
  if (value == null) return undefined;
  const trimmed = value.trim();
  return trimmed === '' ? undefined : trimmed;
}

/** True when a rating carries any signal worth persisting. */
function hasSignal(rating: Pick<PubRating, 'verdict' | 'tag' | 'note' | 'stars' | 'tags'>): boolean {
  return rating.verdict != null || !!cleanText(rating.tag) || !!cleanText(rating.note) || rating.stars != null || !!rating.tags?.length;
}

export function isPubTag(value: unknown): value is PubTag {
  return typeof value === 'string' && (PUB_TAGS as readonly string[]).includes(value);
}

/** Whole stars 1–5, or undefined for anything else. */
export function cleanStars(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isInteger(value) && value >= 1 && value <= 5 ? value : undefined;
}

function cleanTags(value: unknown): PubTag[] | undefined {
  if (!Array.isArray(value)) return undefined;
  const tags = [...new Set(value.filter(isPubTag))].slice(0, MAX_PUB_TAGS);
  return tags.length ? tags : undefined;
}

/**
 * The legacy preset tags. Before tag/note were split, the single `note` field
 * held one of these strings, so on migration a `note` matching one of them
 * becomes a `tag`; anything else is kept as a free-text `note`.
 */
const LEGACY_PRESET_TAGS = ['Sem se vrátit', 'Nic moc', 'Dobrý tankový'];

/**
 * Migrate persisted ratings to the current shape. v0 stored a single `note`
 * field that doubled as the tag; v1 splits it into `tag` + `note`; v2 drops
 * what a released app kept of a stars-only rating it could not read, so the
 * next pull brings the stars back. Exported so the migration is unit-testable.
 */
export function migratePubRatings(persisted: unknown, version: number): PubRatingsState {
  const base = (persisted ?? {}) as Partial<PubRatingsState>;
  const stored = (base.ratings && typeof base.ratings === 'object' ? base.ratings : {}) as Record<string, Partial<PubRating>>;
  const ratings: Record<string, PubRating> = {};
  for (const [pubKey, raw] of Object.entries(stored)) {
    if (!raw || typeof raw !== 'object') continue;
    const next: PubRating = {
      updatedAt: typeof raw.updatedAt === 'string' ? raw.updatedAt : new Date(0).toISOString(),
    };
    if (raw.verdict === 'like' || raw.verdict === 'dislike') next.verdict = raw.verdict;
    const tag = cleanText(typeof raw.tag === 'string' ? raw.tag : undefined);
    const note = cleanText(typeof raw.note === 'string' ? raw.note : undefined);
    if (version < 1 && note && LEGACY_PRESET_TAGS.includes(note)) next.tag = note;
    else if (note) next.note = note;
    if (version >= 1 && tag) next.tag = tag;
    const stars = cleanStars(raw.stars);
    if (stars) next.stars = stars;
    const tags = cleanTags(raw.tags);
    if (tags) next.tags = tags;
    const name = cleanText(typeof raw.name === 'string' ? raw.name : undefined);
    if (name) next.name = name;
    if (hasSignal(next)) ratings[pubKey] = next;
  }
  return { ...(base as PubRatingsState), ratings };
}

export const usePubRatingsStore = create<PubRatingsState>()(
  persist(
    (set, get) => ({
      ratings: {},

      setRating: (pubKey, input) =>
        set((state) => {
          const prev = state.ratings[pubKey];
          // Merge only the fields present in `input`; absent fields are kept.
          const merged: PubRating = {
            verdict: 'verdict' in input ? input.verdict : prev?.verdict,
            tag: 'tag' in input ? input.tag : prev?.tag,
            note: 'note' in input ? input.note : prev?.note,
            stars: cleanStars('stars' in input ? input.stars : prev?.stars),
            tags: cleanTags('tags' in input ? input.tags : prev?.tags),
            name: cleanText('name' in input ? input.name : prev?.name),
            updatedAt: new Date().toISOString(),
          };
          if (merged.verdict == null) delete merged.verdict;
          merged.tag = cleanText(merged.tag);
          merged.note = cleanText(merged.note);
          for (const key of ['tag', 'note', 'stars', 'tags', 'name'] as const) {
            if (merged[key] == null) delete merged[key];
          }

          if (!hasSignal(merged)) {
            // Nothing left to remember → drop the entry.
            if (!prev) return state;
            const next = { ...state.ratings };
            delete next[pubKey];
            return { ratings: next };
          }

          return { ratings: { ...state.ratings, [pubKey]: merged } };
        }),

      clearRating: (pubKey) =>
        set((state) => {
          if (!state.ratings[pubKey]) return state;
          const next = { ...state.ratings };
          delete next[pubKey];
          return { ratings: next };
        }),

      hydrateRatings: (serverRatings, removed = []) => {
        let changed = false;
        const next = { ...get().ratings };
        for (const { pubKey, rating } of serverRatings) {
          const local = next[pubKey];
          // LWW: keep local unless the server copy is strictly newer. Compare
          // by parsed ISO time so timezone/format differences don't matter.
          if (local) {
            const localMs = Date.parse(local.updatedAt);
            const serverMs = Date.parse(rating.updatedAt);
            if (!(Number.isFinite(serverMs) && serverMs > localMs)) continue;
          }
          next[pubKey] = rating;
          changed = true;
        }
        // A removal wins a tie, the same as on the server.
        for (const { pubKey, updatedAt } of removed) {
          const local = next[pubKey];
          const removedMs = Date.parse(updatedAt);
          if (!local || !Number.isFinite(removedMs)) continue;
          if (Date.parse(local.updatedAt) > removedMs) continue;
          delete next[pubKey];
          changed = true;
        }
        // Runs on every foreground; skip set() (and the persisted rewrite) when
        // the server had nothing newer.
        if (changed) set({ ratings: next });
      },
    }),
    {
      name: 'na-pivo-pub-ratings',
      version: 2,
      storage: createJSONStorage(() => AsyncStorage),
      partialize: (state) => ({ ratings: state.ratings }),
      migrate: migratePubRatings,
    },
  ),
);

/** Read a pub's rating (undefined when unrated). Stable selector for `useStore`. */
export function selectPubRating(pubKey: string) {
  return (state: PubRatingsState): PubRating | undefined => state.ratings[pubKey];
}
