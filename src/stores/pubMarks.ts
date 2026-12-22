/**
 * Pure rules shared by the private per-pub marks (favourite heart, visited
 * tick). Marks are kept by geohash-8 `pubKey`, one per cell, with the name and
 * position so they work offline without the pub catalog.
 */

import { geohash8 } from '@/data/geohash';
import { isSamePubRecord } from '@/pubPage/pubPageModel';

export interface PubMark {
  name: string;
  lat: number;
  lng: number;
  city?: string;
  externalId?: string;
  /** ISO-8601 time of the last local change, the sync's last-write-wins clock. */
  updatedAt: string;
}

export type PubMarkInput = Omit<PubMark, 'updatedAt'>;
export type PubMarks = Record<string, PubMark>;
export type ServerPubMark = { pubKey: string; mark: PubMark };
export type ServerPubMarkRemoval = { pubKey: string; updatedAt: string };

export function newPubMark(pub: PubMarkInput): PubMark {
  return {
    name: pub.name,
    lat: pub.lat,
    lng: pub.lng,
    ...(pub.city ? { city: pub.city } : {}),
    ...(pub.externalId ? { externalId: pub.externalId } : {}),
    updatedAt: new Date().toISOString(),
  };
}

export function withoutPubMark(marks: PubMarks, pubKey: string): PubMarks {
  const next = { ...marks };
  delete next[pubKey];
  return next;
}

/** Move the mark of a pub whose id changed with its pin; the same object when it has none. */
export function movePubMark(marks: PubMarks, fromId: string, pub: PubMarkInput): PubMarks {
  const from = Object.keys(marks).find((key) => marks[key].externalId === fromId);
  if (!from) return marks;
  return { ...withoutPubMark(marks, from), [geohash8(pub.lat, pub.lng)]: newPubMark(pub) };
}

/** Merge the server's marks and removals, last write wins; the same object when nothing changed. */
export function mergeServerPubMarks(
  marks: PubMarks,
  server: ServerPubMark[],
  removed: ServerPubMarkRemoval[],
): PubMarks {
  let changed = false;
  const next = { ...marks };
  for (const { pubKey, mark } of server) {
    const local = next[pubKey];
    if (local) {
      const localMs = Date.parse(local.updatedAt);
      const serverMs = Date.parse(mark.updatedAt);
      if (!(Number.isFinite(serverMs) && serverMs > localMs)) continue;
    }
    next[pubKey] = mark;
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
  return changed ? next : marks;
}

function isPubMark(value: unknown): value is PubMark {
  const m = value as PubMark;
  return (
    !!m &&
    typeof m.name === 'string' &&
    typeof m.lat === 'number' &&
    Math.abs(m.lat) <= 90 &&
    typeof m.lng === 'number' &&
    Math.abs(m.lng) <= 180 &&
    typeof m.updatedAt === 'string' &&
    Number.isFinite(Date.parse(m.updatedAt)) &&
    (m.city === undefined || typeof m.city === 'string') &&
    (m.externalId === undefined || typeof m.externalId === 'string')
  );
}

/** Keep only well-formed entries from persisted storage. */
export function sanitizePubMarks(raw: unknown): PubMarks {
  if (!raw || typeof raw !== 'object') return {};
  const out: PubMarks = {};
  for (const [pubKey, value] of Object.entries(raw as Record<string, unknown>)) {
    // The key must be the cell of the stored point, or a removal would target
    // another cell and the server copy would come back.
    if (isPubMark(value) && geohash8(value.lat, value.lng) === pubKey) out[pubKey] = value;
  }
  return out;
}

/**
 * Whether a mark belongs to this pub. The server keeps one mark per map cell,
 * and a cell can hold two businesses, so the pub page's identity rule applies:
 * known provider ids decide, the name otherwise.
 */
export function isSameVenue(
  mark: Pick<PubMark, 'name' | 'externalId'>,
  pub: { id?: string; name: string },
): boolean {
  const pubId = pub.id && !pub.id.startsWith('favorite:') ? pub.id : '';
  return isSamePubRecord(mark, { id: pubId, name: pub.name });
}

/**
 * The key of the mark this pub has: its own cell when that mark is this pub, or
 * another cell whose mark carries the same provider id (a catalogue fix moved
 * the pin).
 */
export function findPubMarkKey(
  marks: PubMarks,
  pubKey: string,
  pub: { id?: string; name: string },
): string | undefined {
  const inCell = marks[pubKey];
  if (inCell && isSameVenue(inCell, pub)) return pubKey;
  if (!pub.id) return undefined;
  return Object.keys(marks).find((key) => marks[key].externalId === pub.id);
}

/**
 * Tracks the launch read of a persisted store. zustand's own flag stays false
 * after a failed read, which would stall sync. After `discard`, a read still in
 * flight holds the previous account's marks and must be ignored.
 */
export function createStorageGate() {
  let settled = false;
  let discarded = false;
  const listeners = new Set<() => void>();
  return {
    discard: (): void => {
      discarded = true;
    },
    isDiscarded: (): boolean => discarded,
    /** Whether the launch read has finished, even with an error. */
    isSettled: (): boolean => settled,
    wait: (): Promise<void> =>
      settled ? Promise.resolve() : new Promise((resolve) => listeners.add(resolve)),
    onRehydrateStorage: () => {
      settled = false;
      return () => {
        settled = true;
        for (const listener of listeners) listener();
        listeners.clear();
      };
    },
  };
}
