/**
 * Sync of personal pub ratings with the backend.
 *
 * PUSH: `savePubRating` is the user's edit from the rating sheet. It writes the
 * store and queues exactly that change, so loading storage, a pull or an
 * account wipe never sends anything. Stars and tags go out only when this
 * client knows them; a released app's copy without them leaves the server's.
 *
 * PULL: `restorePubRatings` fetches the server set on launch and foreground,
 * merges it (last write wins by updatedAt; on a tie the server copy wins),
 * pushes local ratings the server is missing or has older, and flushes the
 * queue. It does not run across an account change and drops an answer that
 * straddles one, and it skips pubs edited while it was out.
 *
 * The store keys ratings by geohash-8 `pubKey`; lat/lng come from the cell
 * centre (the server re-derives the same cache_key) and the name from the
 * rating or the tally history.
 */

import { decodeGeohash8 } from './geohash';
import {
  enqueueRatingOp,
  flushPubRatingsQueue,
  getQueuedRatingPubKeys,
  type RatingQueueItem,
} from './pubRatingsQueue';
import { fetchRatings, type WireRatingUpsert } from './pubRatingsClient';
import {
  cleanStars,
  pubRatingsStorageSettled,
  isPubTag,
  usePubRatingsStore,
  type PubRating,
  type PubRatingInput,
} from '@/stores/pubRatingsStore';
import { tourBoundary } from './toursBoundary';
import { useTallyStore } from '@/stores/tallyStore';

/** Wipe this device's pub ratings at an account boundary, unsynced. */
export function clearLocalPubRatings(): void {
  usePubRatingsStore.setState({ ratings: {} });
}

/** Pubs the user saved while a pull was out; that pull keeps their local copy. */
const editedDuringPull = new Set<string>();
let pullsInFlight = 0;

/** The user's edit from the rating sheet: save it here and send exactly it. */
export function savePubRating(pubKey: string, input: PubRatingInput): void {
  if (pullsInFlight > 0) editedDuringPull.add(pubKey);
  const before = usePubRatingsStore.getState().ratings[pubKey];
  usePubRatingsStore.getState().setRating(pubKey, input);
  const rating = usePubRatingsStore.getState().ratings[pubKey];
  if (rating) enqueueUpsert(pubKey, rating, true);
  else if (before) enqueueDelete(pubKey);
}

/** Best-effort pub name for a pubKey from the tally history (any session at the
 *  same cell), or '' when we have never counted a beer there. */
function pubNameForKey(pubKey: string): string {
  const { current, history } = useTallyStore.getState();
  if (current?.pubKey === pubKey && current.pubName) return current.pubName;
  const match = history.find((session) => session.pubKey === pubKey);
  return match?.pubName ?? '';
}

/** Build the upsert wire payload for a local rating at `pubKey`. */
function buildUpsertPayload(pubKey: string, rating: PubRating, knowsStars: boolean): WireRatingUpsert {
  const { lat, lng } = decodeGeohash8(pubKey);
  const starFields = knowsStars || rating.stars != null ? { stars: rating.stars ?? null, tags: rating.tags ?? [] } : {};
  return {
    name: rating.name || pubNameForKey(pubKey),
    lat,
    lng,
    verdict: rating.verdict ?? null,
    tag: rating.tag ?? null,
    note: rating.note ?? null,
    ...starFields,
    updated_at: rating.updatedAt,
  };
}

/** Build a timestamped empty rating tombstone for LWW-safe deletes. */
function buildDeletePayload(pubKey: string): WireRatingUpsert {
  const { lat, lng } = decodeGeohash8(pubKey);
  return {
    name: pubNameForKey(pubKey),
    lat,
    lng,
    verdict: null,
    tag: null,
    note: null,
    stars: null,
    tags: [],
    updated_at: new Date().toISOString(),
  };
}

/** Enqueue an upsert for a single local rating. */
function enqueueUpsert(pubKey: string, rating: PubRating, knowsStars = false): void {
  const item: RatingQueueItem = {
    op: 'upsert',
    pubKey,
    payload: buildUpsertPayload(pubKey, rating, knowsStars),
  };
  void enqueueRatingOp(item);
}

/** Enqueue a delete for a removed rating. */
function enqueueDelete(pubKey: string): void {
  void enqueueRatingOp({ op: 'delete', pubKey, payload: buildDeletePayload(pubKey) });
}

/**
 * Pull + merge the server's ratings, then push anything the server is missing or
 * has an older copy of, and flush the queue. Best-effort, never throws.
 *
 * Merge correctness:
 *   - The server omits empty ratings (they get deleted), so a missing key just
 *     means "server has nothing here" — we push our local copy, unless the
 *     server lists it in `removed` with a time at or after our copy.
 *   - Server verdict null maps to an ABSENT verdict in the local PubRating shape.
 *   - A pub with an edit still queued right before the GET or after it, or
 *     saved by the user while the GET was out, keeps its local copy and is not
 *     re-queued.
 *   - hydrateRatings does the actual last-write-wins.
 */
export async function restorePubRatings(signal?: AbortSignal): Promise<boolean> {
  const boundary = tourBoundary();
  if (boundary.changing) return false;
  await pubRatingsStorageSettled();
  await flushPubRatingsQueue();
  pullsInFlight += 1;
  try {
    return await pullAndMerge(boundary, signal);
  } finally {
    pullsInFlight -= 1;
    if (pullsInFlight === 0) editedDuringPull.clear();
  }
}

async function pullAndMerge(boundary: ReturnType<typeof tourBoundary>, signal?: AbortSignal): Promise<boolean> {
  const held = await getQueuedRatingPubKeys();
  const server = await fetchRatings(signal);
  if (server === null) return false;
  for (const pubKey of await getQueuedRatingPubKeys()) held.add(pubKey);
  for (const pubKey of editedDuringPull) held.add(pubKey);
  const after = tourBoundary();
  if (after.changing || after.generation !== boundary.generation) return false;

  // Map wire → local PubRating, keyed by pubKey (= cache_key).
  const serverByKey = new Map<string, PubRating>();
  const merged: { pubKey: string; rating: PubRating }[] = [];
  for (const wire of server.ratings) {
    if (held.has(wire.cache_key)) continue;
    const rating: PubRating = { updatedAt: wire.updated_at };
    if (wire.verdict === 'like' || wire.verdict === 'dislike') rating.verdict = wire.verdict;
    if (wire.tag) rating.tag = wire.tag;
    if (wire.note) rating.note = wire.note;
    const stars = cleanStars(wire.stars);
    if (stars) rating.stars = stars;
    const tags = Array.isArray(wire.tags) ? wire.tags.filter(isPubTag) : [];
    if (tags.length) rating.tags = tags;
    if (wire.name) rating.name = wire.name;
    serverByKey.set(wire.cache_key, rating);
    merged.push({ pubKey: wire.cache_key, rating });
  }

  const removed = server.removed
    .filter((wire) => !held.has(wire.cache_key))
    .map((wire) => ({ pubKey: wire.cache_key, updatedAt: wire.updated_at }));

  // Merge server → local (LWW). A rating removed on another device leaves this
  // one too, so it is not pushed back below.
  usePubRatingsStore.getState().hydrateRatings(merged, removed);

  // Push local ratings the server is missing, or where the local copy is newer.
  const localRatings = usePubRatingsStore.getState().ratings;
  for (const [pubKey, local] of Object.entries(localRatings)) {
    if (held.has(pubKey)) continue;
    const server = serverByKey.get(pubKey);
    if (!server) {
      enqueueUpsert(pubKey, local);
      continue;
    }
    const localMs = Date.parse(local.updatedAt);
    const serverMs = Date.parse(server.updatedAt);
    if (Number.isFinite(localMs) && localMs > serverMs) {
      enqueueUpsert(pubKey, local);
    }
  }

  await flushPubRatingsQueue();
  return true;
}
