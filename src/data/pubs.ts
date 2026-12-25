import KDBush from "kdbush";
import * as geokdbush from "geokdbush";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { searchPubsNear } from "./mapyClient";
import { fetchBlockedPubReports } from "./pubReportsClient";
import { geohash8 } from "./geohash";
import type { CommunityBeer, WeeklyHours } from "./communityHours";
import type { WireAmenityAggregate } from "./pubAmenitiesClient";
import { usePubStore } from "@/stores/pubStore";

/**
 * Lifecycle of an opening-hours lookup for a single pub.
 *
 * - 'ok'      — hours were resolved (openingHours / isOpenNow may still be null
 *               if the source had no schedule, but the lookup itself succeeded).
 * - 'unknown' — the backend looked but found no usable hours.
 * - 'pending' — the backend accepted the request but is still resolving it
 *               (lazy fill in progress); the client may retry later.
 * - 'error'   — the backend reported a failure for this pub.
 * - 'loading' — client-side state while the request is in flight.
 *
 * Opening hours are a non-blocking enrichment: when the backend is unset or a
 * request fails, hours fields simply stay undefined and the app behaves exactly
 * as it does without a backend.
 */
export type HoursStatus = 'ok' | 'unknown' | 'pending' | 'error' | 'loading';

/**
 * Backend verdict on whether a place is actually a pub, derived from Firmy.cz
 * categories (community beer reports override to 'pub' server-side).
 *
 * - 'pub'     — confidently a pub.
 * - 'maybe'   — possibly a pub (half-restaurant, etc.) — kept.
 * - 'not_pub' — confidently NOT a pub — hidden entirely; the compass never
 *               targets it (see useCompass auto-exclusion).
 * - 'unknown' — no verdict (also the default for older backends) — kept.
 */
export type VenueKind = 'pub' | 'maybe' | 'not_pub' | 'unknown';
export type PubDiscoveryKind = 'pub' | 'seasonal_stand' | 'campsite' | 'sports_venue';
export type PlaceKind = 'pub' | 'restaurant';

/**
 * Reference beer price of a pub — the cheapest large beer (≥ 0.4 l) known for
 * the current tap list, attached additively by the backend nearby endpoint.
 * The server never attaches observations older than a year, so a present value
 * is at most 12 months old; the client still surfaces its age (see priceAge).
 */
export interface PubPrice {
  czk: number;
  /** Serving volume behind the price; null when the menu row had no volume (≈ 0.5 l). */
  volumeMl: number | null;
  /** ISO-8601 timestamp of the observation this price comes from. */
  observedAt: string;
  /** Origin of the observation: 'community' | 'drink' | 'external'. */
  source: string;
}

export type Pub = {
  id: string;
  name: string;
  lat: number;
  lng: number;
  address?: string;
  city?: string;
  /** Client id of a pub this device/account added. Presence unlocks owner-only
   * address and pin correction; never inferred from coordinates or name. */
  userAddedClientId?: string;
  /** Google Place ID from the backend nearby endpoint — lets external map links
   *  open the exact business (place card) instead of bare coordinates. */
  googlePlaceId?: string;
  /** Human-readable opening hours (e.g. "Po–Pá 11:00–23:00"), or null if none. */
  openingHours?: string | null;
  /** Whether the pub is open at the moment the lookup resolved, or null/unknown. */
  isOpenNow?: boolean | null;
  /** ISO-8601 timestamp of the next open/close transition, or null if unknown. */
  nextChange?: string | null;
  /** Lifecycle of the opening-hours lookup for this pub. */
  hoursStatus?: HoursStatus;
  /** Origin of the resolved hours (e.g. "community", "firmy"); undefined if none. */
  hoursSource?: string;
  /** Structured weekly hours when the source is community — used for form prefill. */
  communityHours?: WeeklyHours;
  /** Beers on tap, when known (community-sourced). */
  beers?: CommunityBeer[];
  /** Previously confirmed beers no longer on the current tap list. */
  historicalBeers?: CommunityBeer[];
  /** Latest server-confirmed update of the current tap list. */
  beersUpdatedAt?: string | null;
  /** The listed beers are a latest snapshot because this pub rotates its taps. */
  beerMenuRotates?: boolean;
  /** ISO timestamp of the community's latest opening-hours contribution. */
  hoursUpdatedAt?: string | null;
  /** Public star rating from the enrichment source, on a 0-5 scale. */
  rating?: number | null;
  /** Number of user ratings behind `rating`, when known. */
  ratingCount?: number | null;
  /** Human rating label from the source, e.g. "Velmi dobré". */
  ratingLabel?: string | null;
  /** Whether the backend source explicitly marks this pub as having a garden. */
  hasGarden?: boolean | null;
  /** Reference large-beer price from the nearby endpoint; null/undefined = unknown. */
  price?: PubPrice | null;
  /**
   * Backend verdict on whether this place is a pub. Resolved asynchronously with
   * opening hours; 'not_pub' places are auto-excluded from compass targeting.
   * Undefined until hours resolve (or when the backend is dormant) → treated as
   * 'unknown' (shown).
   */
  venueKind?: VenueKind;
  /** Primary pub or a reviewed opt-in place with an explicit beer signal. */
  discoveryKind?: PubDiscoveryKind;
  /** A restaurant that pours beer: offered where you log a beer, left out of the evening compass. */
  placeKind?: PlaceKind;
  /**
   * "Zmapuj hospodu" community amenity truth (spec §4.6). Server-owned + cached,
   * NEVER written by the client. `undefined` = unresolved / backend dormant. These
   * fields are deliberately STRIPPED before saveSnapshot so there is only one
   * source per aggregate (a dedicated short-TTL amenities snapshot, not the 24h
   * pubs snapshot) — see stripAmenitySummary.
   */
  amenities?: WireAmenityAggregate[];
  /** Community completeness meter, 0..1. */
  amenityCompleteness?: number;
  /** Distinct active amenities with a non-unknown status. */
  amenityMappedCount?: number;
  /** Active amenity count = the server-authoritative completeness denominator. */
  amenityTotalKinds?: number;
};

/**
 * Strip the server-owned amenity-summary fields from a pub before it is persisted
 * into the 24h pubs snapshot. Serializing them here would create a second,
 * longer-TTL copy that disagrees with the sheet's dedicated short-TTL amenities
 * cache (spec §4.6: ONE source per aggregate).
 */
export function stripAmenitySummary(pub: Pub): Pub {
  if (
    pub.amenities === undefined &&
    pub.amenityCompleteness === undefined &&
    pub.amenityMappedCount === undefined &&
    pub.amenityTotalKinds === undefined
  ) {
    return pub;
  }
  const { amenities, amenityCompleteness, amenityMappedCount, amenityTotalKinds, ...rest } = pub;
  void amenities;
  void amenityCompleteness;
  void amenityMappedCount;
  void amenityTotalKinds;
  return rest;
}

let _pubs: Pub[] = [];
let _basePubs: Pub[] = [];
let _lastUnfilteredPubs: Pub[] = [];
let _lastUnfilteredCenter: { lat: number; lng: number } | null = null;
let _lastUnfilteredRadiusKm: number | null = null;
let _currentIndexIsFiltered = false;
let _localPubOverrides: Map<string, Pub> = new Map();
let _index: KDBush | null = null;
let _idMap: Map<string, Pub> = new Map();
/** geohash-8 cell per pub, parallel to _pubs — precomputed so selection-time
 *  cache-key exclusion does not re-encode coordinates on every query. */
let _cacheKeys: string[] = [];
let _loaded = false;
let _lastFetchCenter: { lat: number; lng: number } | null = null;
let _lastFetchRadiusKm: number | null = null;
/** Honest covered radius of the last fetch — equals the requested radius unless
 *  the backend cap truncated the result (dense areas). */
let _lastFetchCoveredKm: number | null = null;
let _lastFetchBeerBrandKey = "";
let _lastFetchAmenityKey = "";
let _lastFetchIncludeOtherPlaces = false;
let _inflight: Promise<void> | null = null;
let _inflightRequestKey = "";
let _lastPositionArea: FetchedArea | null = null;
let _positionAreaVersion = 0;
let _savedArea: SavedArea | null = null;
let _positionIsKnown = false;
/** Whether we have already attempted to hydrate from AsyncStorage this session.
 *  The persisted snapshot is only consulted once, on the first fetchPubsNear
 *  call — afterwards the in-memory state is authoritative. */
let _hydrationAttempted = false;
let _indexIsStale = false;
let _outdatedPubs = new WeakSet<Pub>();
let _refreshingStaleIndex = false;
let _staleIndexRequest: Promise<void> | null = null;

interface FetchedArea {
  pubs: Pub[];
  lat: number;
  lng: number;
  radiusKm: number;
  coveredKm: number;
  beerBrandKey: string;
  amenityKey: string;
  includeOtherPlaces: boolean;
  isViewport: boolean;
  fetchedAt: number;
}

type SavedArea = Pick<FetchedArea, "lat" | "lng" | "radiusKm" | "coveredKm" | "fetchedAt">;

interface FetchPubsNearOptions {
  force?: boolean;
  radiusKm?: number;
  /** Radius (km) the caller actually needs covered around (lat, lng) — e.g. the
   *  visible map viewport. When set, the fetch gate switches from the fixed
   *  move threshold to true circle containment, so a short pan that reveals
   *  uncovered map still triggers a fetch. */
  coverageKm?: number;
  beerBrandKey?: string | null;
  amenityKeys?: readonly string[];
  includeOtherPlaces?: boolean;
}

/** Re-fetch nearby pubs when the user has moved more than this distance from
 *  the previous fetch center (km). */
const REFETCH_THRESHOLD_KM = 2;
const DEFAULT_FETCH_RADIUS_KM = 25;
const POSITION_AREA_TTL_MS = 10 * 60 * 1000;
/** The backend caps /v1/pubs/near responses (300 by default). A result at the
 *  cap does NOT cover the full requested radius — in dense areas the data ends
 *  at the farthest returned pub, so coverage gating must use that distance. */
const RESULT_CAP_HINT = 300;
/** Matches backend _PUB_RELEVANCE_DISTANCE_BAND_KM: confirmed pubs win only
 * within the nearest occupied walking-distance band. */
const PUB_RELEVANCE_DISTANCE_BAND_KM = 0.25;

/** AsyncStorage key for the persisted result snapshot. */
const SNAPSHOT_KEY = "na-pivo-pubs-snapshot";
const SNAPSHOT_TTL_MS = 24 * 60 * 60 * 1000;
const STALE_SNAPSHOT_MAX_AGE_MS = 30 * SNAPSHOT_TTL_MS;
/** Persisted fetch centers are only a cache gate, so keep them coarse. */
const SNAPSHOT_CENTER_DECIMALS = 3;

/** Persisted shape of the last successful fetch — the block-filtered pubs plus
 *  the fetch center/radius gate values, so a cold start can skip the network. */
interface PubsSnapshot {
  pubs: Pub[];
  centerLat: number;
  centerLng: number;
  radiusKm: number;
  /** Honest covered radius (km) — smaller than radiusKm when the backend cap
   *  truncated the result. Absent in snapshots written by older builds. */
  coveredKm?: number;
  savedAt: number;
}

function isSnapshotPub(value: unknown): value is Pub {
  if (!value || typeof value !== "object") return false;
  const pub = value as Partial<Pub>;
  return (
    typeof pub.id === "string" &&
    typeof pub.name === "string" &&
    Number.isFinite(pub.lat) &&
    Number.isFinite(pub.lng)
  );
}

/** Persist the post-block-filtering result set. Degrades silently on any
 *  storage failure (quota, serialization) — caching must never throw. */
async function saveSnapshot(snapshot: PubsSnapshot): Promise<void> {
  try {
    await AsyncStorage.setItem(
      SNAPSHOT_KEY,
      JSON.stringify({
        ...snapshot,
        centerLat: Number(snapshot.centerLat.toFixed(SNAPSHOT_CENTER_DECIMALS)),
        centerLng: Number(snapshot.centerLng.toFixed(SNAPSHOT_CENTER_DECIMALS)),
      }),
    );
  } catch {
    // Best-effort cache: a failed write just means the next cold start fetches.
  }
}

function forgetPositionArea(): void {
  _lastPositionArea = null;
  _positionAreaVersion += 1;
}

/** Clear the persisted nearby-pubs snapshot so the next cold start refetches.
 * Used after a user adds a missing pub; otherwise a stale 24h snapshot could
 * hide the server-side addition on this device. */
export async function clearPubsSnapshot(): Promise<void> {
  forgetPositionArea();
  if (_hydrating) await _hydrating;
  _savedArea = null;
  try {
    await AsyncStorage.removeItem(SNAPSHOT_KEY);
  } catch {
    // Best-effort cache invalidation; the in-memory index remains authoritative.
  }
}

/** Read and validate the persisted snapshot. Returns null when absent, corrupt,
 *  expired, or unreadable — never throws. */
async function loadSnapshot(maxAgeMs: number): Promise<PubsSnapshot | null> {
  try {
    const raw = await AsyncStorage.getItem(SNAPSHOT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as PubsSnapshot;
    if (
      !Array.isArray(parsed.pubs) ||
      !parsed.pubs.every(isSnapshotPub) ||
      !Number.isFinite(parsed.centerLat) ||
      !Number.isFinite(parsed.centerLng) ||
      !Number.isFinite(parsed.radiusKm) ||
      (parsed.coveredKm !== undefined && !Number.isFinite(parsed.coveredKm)) ||
      !Number.isFinite(parsed.savedAt)
    ) {
      return null;
    }
    const { centerLat: lat, centerLng: lng, radiusKm, coveredKm = radiusKm, savedAt: fetchedAt } = parsed;
    _savedArea ??= { lat, lng, radiusKm, coveredKm, fetchedAt };
    if (Date.now() - parsed.savedAt > maxAgeMs) return null;
    return parsed;
  } catch {
    // Missing, corrupt JSON, or storage error → behave as if nothing was cached.
    return null;
  }
}

/** mulberry32 seeded PRNG — returns a function that yields floats in [0, 1) */
function mulberry32(seed: number): () => number {
  let s = seed >>> 0;
  return function () {
    s += 0x6d2b79f5;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function haversineKm(aLat: number, aLng: number, bLat: number, bLng: number): number {
  const R = 6371;
  const dLat = ((bLat - aLat) * Math.PI) / 180;
  const dLng = ((bLng - aLng) * Math.PI) / 180;
  const lat1 = (aLat * Math.PI) / 180;
  const lat2 = (bLat * Math.PI) / 180;
  const h =
    Math.sin(dLat / 2) ** 2 + Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLng / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}

export function pubIdForCoords(lat: number, lng: number): string {
  return `mapy:${lat.toFixed(5)},${lng.toFixed(5)}`;
}

function rebuildIndex(pubs: Pub[]): void {
  _pubs = pubs.slice();
  _idMap = new Map(_pubs.map((p) => [p.id, p]));
  _cacheKeys = _pubs.map((p) => geohash8(p.lat, p.lng));

  if (_pubs.length === 0) {
    _index = null;
    _loaded = true;
    return;
  }

  const idx = new KDBush(_pubs.length);
  for (const pub of _pubs) {
    idx.add(pub.lng, pub.lat);
  }
  idx.finish();
  _index = idx;
  _loaded = true;
}

function mergeLocalPubOverrides(pubs: Pub[]): Pub[] {
  if (_localPubOverrides.size === 0) return pubs;

  const localPubs = Array.from(_localPubOverrides.values());
  const localIds = new Set(localPubs.map((pub) => pub.id));
  const localCacheKeys = new Set(localPubs.map((pub) => geohash8(pub.lat, pub.lng)));
  return [
    ...localPubs,
    ...pubs.filter((pub) => !localIds.has(pub.id) && !localCacheKeys.has(geohash8(pub.lat, pub.lng))),
  ];
}

function replaceBasePubs(pubs: Pub[], includeLocalOverrides = true): void {
  _basePubs = pubs.slice();
  rebuildIndex(includeLocalOverrides ? mergeLocalPubOverrides(_basePubs) : _basePubs);
}

function rebuildCurrentIndex(): void {
  rebuildIndex(_currentIndexIsFiltered ? _basePubs : mergeLocalPubOverrides(_basePubs));
}

/**
 * Builds a KDBush index from the given pubs array.
 * Exposed so tests can inject synthetic data without hitting the network.
 */
export function _init(syntheticPubs: Pub[]): void {
  _localPubOverrides = new Map();
  _lastUnfilteredPubs = syntheticPubs.slice();
  _currentIndexIsFiltered = false;
  replaceBasePubs(syntheticPubs);
}

/** Insert or replace a pub in the in-memory index. The geohash-8 replacement
 * keeps one visible entry per physical place, matching the backend cache key. */
export function upsertLocalPub(pub: Pub): void {
  const cacheKey = geohash8(pub.lat, pub.lng);
  const nextOverrides = new Map<string, Pub>();
  for (const [id, existing] of _localPubOverrides.entries()) {
    if (id === pub.id) continue;
    if (geohash8(existing.lat, existing.lng) === cacheKey) continue;
    nextOverrides.set(id, existing);
  }
  nextOverrides.set(pub.id, pub);
  _localPubOverrides = nextOverrides;
  rebuildCurrentIndex();
}

export function removeLocalPub(pubId: string): void {
  if (!_localPubOverrides.has(pubId)) return;
  const nextOverrides = new Map(_localPubOverrides);
  nextOverrides.delete(pubId);
  _localPubOverrides = nextOverrides;
  rebuildCurrentIndex();
}

/** Rename one already-loaded pub without collapsing neighbouring pubs that may
 * share the same geohash-8 cell. */
export function renameLocalPub(pubId: string, name: string): Pub | null {
  let renamed: Pub | null = null;
  _basePubs = _basePubs.map((pub) => {
    if (pub.id !== pubId) return pub;
    renamed = { ...pub, name };
    return renamed;
  });
  _lastUnfilteredPubs = _lastUnfilteredPubs.map((pub) =>
    pub.id === pubId ? { ...pub, name } : pub,
  );

  if (_localPubOverrides.has(pubId)) {
    const pub = _localPubOverrides.get(pubId)!;
    renamed = { ...pub, name };
    _localPubOverrides = new Map(_localPubOverrides).set(pubId, renamed);
  }

  if (!renamed) return null;
  rebuildCurrentIndex();
  return renamed;
}

/**
 * Reset the module state to a fresh-launch baseline. Exposed for tests so each
 * case can exercise the one-shot cold-start hydration in isolation; clears the
 * in-memory index, the fetch gate, and the "hydration already attempted" latch.
 */
export function _reset(): void {
  _pubs = [];
  _basePubs = [];
  _lastUnfilteredPubs = [];
  _lastUnfilteredCenter = null;
  _lastUnfilteredRadiusKm = null;
  _currentIndexIsFiltered = false;
  _localPubOverrides = new Map();
  _index = null;
  _idMap = new Map();
  _cacheKeys = [];
  _loaded = false;
  _lastFetchCenter = null;
  _lastFetchRadiusKm = null;
  _lastFetchCoveredKm = null;
  _lastFetchBeerBrandKey = "";
  _lastFetchAmenityKey = "";
  _lastFetchIncludeOtherPlaces = false;
  _inflight = null;
  _inflightRequestKey = "";
  _hydrationAttempted = false;
  _indexIsStale = false;
  _savedArea = null;
  _positionIsKnown = false;
  forgetPositionArea();
}

/**
 * Returns true if a fetch center/radius covers a request at (lat, lng, radiusKm):
 * the request is within REFETCH_THRESHOLD_KM of the center and the cached radius
 * is at least as large. Shared by the in-memory short-circuit and the persisted
 * snapshot hydration gate so both apply the identical move-threshold rule.
 */
function gateCovers(
  centerLat: number,
  centerLng: number,
  cachedRadiusKm: number,
  lat: number,
  lng: number,
  radiusKm: number,
): boolean {
  const movedKm = haversineKm(centerLat, centerLng, lat, lng);
  return movedKm < REFETCH_THRESHOLD_KM && cachedRadiusKm >= radiusKm;
}

/**
 * True circle containment used by viewport callers (options.coverageKm): the
 * cached data circle must cover EVERYTHING within coverageKm of the new center.
 * Unlike gateCovers, a sub-threshold pan that reveals uncovered map refetches.
 */
function coverageContains(
  centerLat: number,
  centerLng: number,
  cachedCoveredKm: number,
  lat: number,
  lng: number,
  coverageKm: number,
): boolean {
  const movedKm = haversineKm(centerLat, centerLng, lat, lng);
  return movedKm + coverageKm <= cachedCoveredKm;
}

/**
 * Whether a cached data circle still covers a request. Viewport callers
 * (coverageKm set) need true circle containment over the covered radius;
 * compass callers use the fixed move-threshold gate.
 */
function cacheCovers(
  cached: { lat: number; lng: number; radiusKm: number; coveredKm?: number | null },
  lat: number,
  lng: number,
  radiusKm: number,
  coverageKm: number | undefined,
): boolean {
  return coverageKm !== undefined
    ? coverageContains(cached.lat, cached.lng, cached.coveredKm ?? cached.radiusKm, lat, lng, coverageKm)
    : gateCovers(cached.lat, cached.lng, cached.radiusKm, lat, lng, radiusKm);
}

function savedAreaIsBetter(area: FetchedArea): boolean {
  if (!_savedArea || area.radiusKm >= _savedArea.radiusKm) return false;
  const maxAgeMs = _positionIsKnown ? STALE_SNAPSHOT_MAX_AGE_MS : SNAPSHOT_TTL_MS;
  if (Date.now() - _savedArea.fetchedAt > maxAgeMs) return false;
  return area.isViewport || stillKnowsNearestPub(_savedArea, area.lat, area.lng);
}

async function saveArea(area: FetchedArea): Promise<void> {
  if (_hydrating) await _hydrating;
  if (savedAreaIsBetter(area)) return;
  _savedArea = area.isViewport ? null : area;
  await saveSnapshot({
    pubs: area.pubs.map(stripAmenitySummary),
    centerLat: area.lat,
    centerLng: area.lng,
    radiusKm: area.radiusKm,
    coveredKm: area.coveredKm,
    savedAt: area.fetchedAt,
  });
}

function showArea(area: FetchedArea): void {
  const { pubs, lat, lng, radiusKm, coveredKm, beerBrandKey, amenityKey, includeOtherPlaces } = area;
  const isFiltered = Boolean(beerBrandKey || amenityKey);
  _currentIndexIsFiltered = isFiltered;
  replaceBasePubs(pubs, !isFiltered);
  _lastFetchCenter = { lat, lng };
  _lastFetchRadiusKm = radiusKm;
  _lastFetchCoveredKm = coveredKm;
  _lastFetchBeerBrandKey = beerBrandKey;
  _lastFetchAmenityKey = amenityKey;
  _lastFetchIncludeOtherPlaces = includeOtherPlaces;
  _indexIsStale = false;
  if (isFiltered || includeOtherPlaces) return;
  _lastUnfilteredPubs = pubs.slice();
  _lastUnfilteredCenter = { lat, lng };
  _lastUnfilteredRadiusKm = radiusKm;
  void saveArea(area);
}

/**
 * A result cut off at the backend cap ends at coveredKm, so in a dense city the
 * nearest pub of someone near that edge may be missing from it.
 */
function stillKnowsNearestPub(
  area: Pick<FetchedArea, "lat" | "lng" | "radiusKm" | "coveredKm">,
  lat: number,
  lng: number,
): boolean {
  if (!gateCovers(area.lat, area.lng, area.radiusKm, lat, lng, area.radiusKm)) return false;
  return (
    area.coveredKm >= area.radiusKm ||
    haversineKm(area.lat, area.lng, lat, lng) <= area.coveredKm / 2
  );
}

function letWaitingScreensReadTheIndex(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

/** True for a pub from an old snapshot that a refresh has since replaced. */
export function isOutdatedPub(pub: Pub): boolean {
  return _outdatedPubs.has(pub);
}

async function refreshStaleIndex(lat: number, lng: number, coverageKm?: number): Promise<void> {
  if (!_indexIsStale || _refreshingStaleIndex) return;
  _refreshingStaleIndex = true;
  try {
    while (_inflight) await _inflight.catch(() => undefined);
    if (!_indexIsStale) return;
    const stalePubs = _basePubs;
    const center = (coverageKm !== undefined && _lastFetchCenter) || { lat, lng };
    const refresh = fetchPubsNear(center.lat, center.lng, undefined, {
      force: true,
      radiusKm: _lastFetchRadiusKm ?? undefined,
      coverageKm,
    });
    _staleIndexRequest = _inflight;
    await refresh;
    _outdatedPubs = new WeakSet(stalePubs);
    usePubStore.getState().bumpCatalogRevision();
  } catch {
    return;
  } finally {
    _refreshingStaleIndex = false;
    _staleIndexRequest = null;
  }
}

/**
 * Fetch pubs near (lat, lng) through the local-directory backend and rebuild the
 * spatial index.
 * Short-circuits when the user is within REFETCH_THRESHOLD_KM of the last
 * fetch center, so it is safe to call on every GPS update.
 *
 * On the FIRST call of a session it also tries a persisted snapshot before the
 * network: a snapshot whose center/radius covers the request hydrates the index
 * and skips the wait. One older than a day is refreshed in the background, which
 * bumps catalogRevision. A force refetch always bypasses both caches.
 *
 * The map asks for its viewport (coverageKm), everyone else for the area around
 * the person. The last area around the person is kept next to the current one, so
 * a map pan does not make the compass download the same pubs again.
 */
export async function fetchPubsNear(
  lat: number,
  lng: number,
  signal?: AbortSignal,
  options: FetchPubsNearOptions = {},
): Promise<void> {
  const radiusKm = Number.isFinite(options.radiusKm)
    ? Math.max(options.radiusKm ?? DEFAULT_FETCH_RADIUS_KM, 0.1)
    : DEFAULT_FETCH_RADIUS_KM;
  const coverageKm = Number.isFinite(options.coverageKm)
    ? Math.max(options.coverageKm ?? 0, 0)
    : undefined;
  if (coverageKm === undefined) _positionIsKnown = true;
  const beerBrandKey = (options.beerBrandKey ?? "").trim();
  const amenityKeys = Array.from(new Set(options.amenityKeys ?? [])).sort();
  const amenityKey = amenityKeys.join(',');
  const includeOtherPlaces = options.includeOtherPlaces === true;
  const requestKey = `${lat}:${lng}:${radiusKm}:${beerBrandKey}:${amenityKey}:${includeOtherPlaces}`;

  // In-memory short-circuit (also covers the post-hydration session).
  if (!options.force && _loaded && _lastFetchCenter) {
    const cacheStillValid = cacheCovers(
      {
        lat: _lastFetchCenter.lat,
        lng: _lastFetchCenter.lng,
        radiusKm: _lastFetchRadiusKm ?? 0,
        coveredKm: _lastFetchCoveredKm,
      },
      lat,
      lng,
      radiusKm,
      coverageKm,
    );
    if (
      beerBrandKey === _lastFetchBeerBrandKey &&
      amenityKey === _lastFetchAmenityKey &&
      includeOtherPlaces === _lastFetchIncludeOtherPlaces &&
      cacheStillValid
    ) {
      void refreshStaleIndex(lat, lng, coverageKm);
      return;
    }
  }
  if (_inflight) {
    if (!options.force && requestKey === _inflightRequestKey) return _inflight;
    const previous =
      _inflight === _staleIndexRequest ? _inflight.catch(() => undefined) : _inflight;
    return previous.then(() => {
      if (signal?.aborted) return;
      return fetchPubsNear(lat, lng, signal, options);
    });
  }

  if (options.force) forgetPositionArea();
  const kept = _lastPositionArea;
  if (
    kept &&
    coverageKm === undefined &&
    kept.radiusKm === radiusKm &&
    kept.beerBrandKey === beerBrandKey &&
    kept.amenityKey === amenityKey &&
    kept.includeOtherPlaces === includeOtherPlaces &&
    Date.now() - kept.fetchedAt < POSITION_AREA_TTL_MS &&
    stillKnowsNearestPub(kept, lat, lng)
  ) {
    _inflightRequestKey = requestKey;
    _inflight = letWaitingScreensReadTheIndex()
      .then(() => {
        if (!signal?.aborted && kept === _lastPositionArea) showArea(kept);
      })
      .finally(() => {
        _inflight = null;
        _inflightRequestKey = "";
      });
    return _inflight;
  }

  const positionAreaVersion = _positionAreaVersion;
  _inflightRequestKey = requestKey;
  _inflight = (async () => {
    try {
      if (!options.force && !beerBrandKey && !amenityKey && !_hydrationAttempted) {
        const snapshot = await loadSnapshot(STALE_SNAPSHOT_MAX_AGE_MS);
        if (signal?.aborted) return;
        _hydrationAttempted = true;
        const snapshotCovers =
          snapshot &&
          cacheCovers(
            {
              lat: snapshot.centerLat,
              lng: snapshot.centerLng,
              radiusKm: snapshot.radiusKm,
              coveredKm: snapshot.coveredKm,
            },
            lat,
            lng,
            radiusKm,
            coverageKm,
          );
        if (snapshot && snapshotCovers) {
          _lastUnfilteredPubs = snapshot.pubs.slice();
          _lastUnfilteredCenter = {
            lat: snapshot.centerLat,
            lng: snapshot.centerLng,
          };
          _lastUnfilteredRadiusKm = snapshot.radiusKm;
          _currentIndexIsFiltered = false;
          replaceBasePubs(snapshot.pubs);
          _lastFetchCenter = { lat: snapshot.centerLat, lng: snapshot.centerLng };
          _lastFetchRadiusKm = snapshot.radiusKm;
          _lastFetchCoveredKm = snapshot.coveredKm ?? snapshot.radiusKm;
          _lastFetchBeerBrandKey = "";
          _lastFetchAmenityKey = "";
          _lastFetchIncludeOtherPlaces = false;
          _indexIsStale = Date.now() - snapshot.savedAt > SNAPSHOT_TTL_MS;
          if (!includeOtherPlaces) {
            void refreshStaleIndex(lat, lng, coverageKm);
            return;
          }
        }
      }

      // Fetch pubs and blocked reports CONCURRENTLY — the blocked lookup is
      // fail-open (returns [] on any failure) and must never add a sequential
      // round trip before markers can appear on the map.
      const [pubs, blockedReports] = await Promise.all([
        searchPubsNear(lat, lng, radiusKm, signal, {
          beerBrandKey,
          amenityKeys,
          ...(includeOtherPlaces ? { includeOtherPlaces: true } : {}),
        }),
        fetchBlockedPubReports(lat, lng, radiusKm, signal),
      ]);
      if (signal?.aborted) return;
      // A place is hidden if it matches a report by either signal:
      //  - external_id: the exact Mapy.cz item id that was reported, or
      //  - cache_key: the geohash-8 cell of the report, which still catches the
      //    same physical place when Mapy.cz returns a different id for it.
      const blockedExternalIds = new Set(
        blockedReports.flatMap((report) => (report.externalId ? [report.externalId] : [])),
      );
      const blockedCacheKeys = new Set(blockedReports.map((report) => report.cacheKey));
      const filtered = pubs.filter(
        (pub) =>
          !blockedExternalIds.has(pub.id) &&
          !blockedCacheKeys.has(geohash8(pub.lat, pub.lng)),
      );
      // A result at the backend cap does not cover the full requested radius:
      // in dense areas the data honestly ends at the farthest returned pub.
      // Record that distance so the coverage gate refetches once the user pans
      // past the truncation edge instead of showing a silently empty map.
      let coveredKm = radiusKm;
      if (pubs.length >= RESULT_CAP_HINT) {
        let farthestKm = 0;
        for (const pub of pubs) {
          const distanceKm = haversineKm(lat, lng, pub.lat, pub.lng);
          if (distanceKm > farthestKm) farthestKm = distanceKm;
        }
        coveredKm = Math.min(radiusKm, farthestKm);
      }
      const area: FetchedArea = {
        pubs: filtered,
        lat,
        lng,
        radiusKm,
        coveredKm,
        beerBrandKey,
        amenityKey,
        includeOtherPlaces,
        isViewport: coverageKm !== undefined && !options.force,
        fetchedAt: Date.now(),
      };
      showArea(area);
      if (coverageKm === undefined && positionAreaVersion === _positionAreaVersion) {
        _lastPositionArea = area;
      }
    } catch (error) {
      // A failed filtered lookup must never leave the previous unfiltered index
      // looking like a valid match. Keep local work intact in its own override
      // map, but expose no result until the user retries or clears the filters.
      if (beerBrandKey || amenityKey) {
        _currentIndexIsFiltered = true;
        replaceBasePubs([], false);
        if (_indexIsStale) _lastFetchCenter = null;
        _indexIsStale = false;
      } else if (_currentIndexIsFiltered || (!includeOtherPlaces && _lastFetchIncludeOtherPlaces)) {
        // Clearing filters while offline must not leave the last filtered index
        // presented as an unfiltered result. Restore the last known unfiltered
        // catalogue only when it still covers this location; otherwise an old
        // city's pubs would be worse than an honest empty state.
        _lastFetchBeerBrandKey = "";
        _lastFetchAmenityKey = "";
        _lastFetchIncludeOtherPlaces = false;
        _lastFetchCenter = null;
        _lastFetchRadiusKm = null;
        _lastFetchCoveredKm = null;
        const canRestore = Boolean(
          _lastUnfilteredCenter &&
          _lastUnfilteredRadiusKm != null &&
          gateCovers(
            _lastUnfilteredCenter.lat,
            _lastUnfilteredCenter.lng,
            _lastUnfilteredRadiusKm,
            lat,
            lng,
            radiusKm,
          ),
        );
        _currentIndexIsFiltered = false;
        replaceBasePubs(canRestore ? _lastUnfilteredPubs : [], true);
      }
      throw error;
    } finally {
      _inflight = null;
      _inflightRequestKey = "";
    }
  })();
  return _inflight;
}

export function isLoaded(): boolean {
  return _loaded;
}

let _hydrating: Promise<boolean> | null = null;

/**
 * Hydrate the last public nearby-pubs snapshot without requiring a fresh GPS
 * fix. The map uses this to remain useful when location permission is off or
 * the device is offline. No fetch center is exposed to callers. Callers that
 * ask while a read is out share it.
 */
export function hydratePubsSnapshot(): Promise<boolean> {
  if (_loaded) return Promise.resolve(true);
  _hydrating ??= readPubsSnapshot().finally(() => {
    _hydrating = null;
  });
  return _hydrating;
}

async function readPubsSnapshot(): Promise<boolean> {
  // A prior GPS fetch may have inspected the snapshot but rejected it because
  // its saved area did not cover the current fix. The map-without-location path
  // can still use that last area, so intentionally read it again here.
  _hydrationAttempted = true;
  const snapshot = await loadSnapshot(SNAPSHOT_TTL_MS);
  if (!snapshot) {
    _hydrationAttempted = false;
    return false;
  }
  replaceBasePubs(snapshot.pubs);
  _lastFetchCenter = { lat: snapshot.centerLat, lng: snapshot.centerLng };
  _lastFetchRadiusKm = snapshot.radiusKm;
  _lastFetchCoveredKm = snapshot.coveredKm ?? snapshot.radiusKm;
  _lastFetchBeerBrandKey = "";
  _lastFetchIncludeOtherPlaces = false;
  return true;
}

/** A defensive copy of every pub currently held by the spatial index. */
export function getAllLoadedPubs(): Pub[] {
  return _pubs.slice();
}

/** Builds an index predicate excluding pubs by id and/or geohash-8 cell. The
 *  cell match hides a reported place even when a later Mapy.cz fetch returns
 *  it under a fresh provider id (the ids are coordinate-derived and unstable).
 *  `filterPub` additionally gates candidates by pub content (e.g. the local
 *  price filter, which has no backend query counterpart). */
function buildExcludePredicate(
  excludeIds?: string[],
  excludeCacheKeys?: string[],
  filterPub?: (pub: Pub) => boolean,
): ((i: number) => boolean) | undefined {
  const idSet = excludeIds?.length ? new Set(excludeIds) : null;
  const keySet = excludeCacheKeys?.length ? new Set(excludeCacheKeys) : null;
  if (!idSet && !keySet && !filterPub) return undefined;
  return (i: number) =>
    !(idSet?.has(_pubs[i].id) || keySet?.has(_cacheKeys[i])) &&
    (filterPub ? filterPub(_pubs[i]) : true);
}

export function isRestaurant(pub: Pick<Pub, 'placeKind'>): boolean {
  return pub.placeKind === 'restaurant';
}

function isPrimaryDiscoveryPub(pub: Pub): boolean {
  return pub.discoveryKind === undefined || pub.discoveryKind === 'pub';
}

/**
 * Returns the nearest pub, preferring a confirmed pub within the same 250m
 * distance band as the nearest eligible result, matching the backend ranking.
 * When maxKm is omitted, there is no distance limit.
 * Returns null if no pub is found within the radius.
 */
export function findNearestPub(opts: {
  lat: number;
  lng: number;
  maxKm?: number;
  excludeIds?: string[];
  excludeCacheKeys?: string[];
  filterPub?: (pub: Pub) => boolean;
  includeOtherPlaces?: boolean;
}): Pub | null {
  if (!_loaded || !_index || _pubs.length === 0) return null;

  const { lat, lng, maxKm, excludeIds, excludeCacheKeys, filterPub } = opts;
  const maxDistance = Number.isFinite(maxKm) ? maxKm : undefined;
  const contentFilter = (pub: Pub) =>
    (opts.includeOtherPlaces === true || isPrimaryDiscoveryPub(pub)) &&
    (filterPub ? filterPub(pub) : true);
  const predicate = buildExcludePredicate(excludeIds, excludeCacheKeys, contentFilter);

  const selectNearest = (eligible: ((i: number) => boolean) | undefined): Pub | null => {
    const [nearestIndex] = geokdbush.around(_index!, lng, lat, 1, maxDistance, eligible);
    if (nearestIndex === undefined) return null;
    const nearest = _pubs[nearestIndex];
    if (nearest.venueKind === 'pub') return nearest;

    const distanceBand = (pub: Pub) => Math.floor(
      haversineKm(lat, lng, pub.lat, pub.lng) / PUB_RELEVANCE_DISTANCE_BAND_KM,
    );
    const nearestBand = distanceBand(nearest);
    const bandRadius = Math.min(
      maxDistance ?? Infinity,
      (nearestBand + 1) * PUB_RELEVANCE_DISTANCE_BAND_KM,
    );
    const [confirmedIndex] = geokdbush.around(_index!, lng, lat, 1, bandRadius, (i) =>
      (!eligible || eligible(i)) && _pubs[i].venueKind === 'pub' && distanceBand(_pubs[i]) === nearestBand,
    );
    return confirmedIndex === undefined ? nearest : _pubs[confirmedIndex];
  };

  if (opts.includeOtherPlaces) {
    const primaryPredicate = buildExcludePredicate(
      excludeIds,
      excludeCacheKeys,
      (pub) => isPrimaryDiscoveryPub(pub) && (filterPub ? filterPub(pub) : true),
    );
    const primary = selectNearest(primaryPredicate);
    if (primary) return primary;
  }

  return selectNearest(predicate);
}

/**
 * Returns a random pub within maxKm kilometers.
 * When maxKm is omitted, there is no distance limit.
 * When seed is provided, selection is deterministic for that seed value.
 * Returns null if no pub is found within the radius.
 */
export function findRandomPubInRadius(opts: {
  lat: number;
  lng: number;
  maxKm?: number;
  seed?: number;
  excludeIds?: string[];
  excludeCacheKeys?: string[];
  filterPub?: (pub: Pub) => boolean;
  includeOtherPlaces?: boolean;
}): Pub | null {
  if (!_loaded || !_index || _pubs.length === 0) return null;

  const { lat, lng, maxKm, seed, excludeIds, excludeCacheKeys, filterPub } = opts;
  const maxDistance = Number.isFinite(maxKm) ? maxKm : undefined;
  const eligible = (pub: Pub) =>
    (opts.includeOtherPlaces === true || isPrimaryDiscoveryPub(pub)) &&
    (filterPub ? filterPub(pub) : true);
  let predicate = buildExcludePredicate(excludeIds, excludeCacheKeys, eligible);

  if (opts.includeOtherPlaces) {
    const primaryPredicate = buildExcludePredicate(
      excludeIds,
      excludeCacheKeys,
      (pub) => isPrimaryDiscoveryPub(pub) && (filterPub ? filterPub(pub) : true),
    );
    const primary = geokdbush.around(_index, lng, lat, Infinity, maxDistance, primaryPredicate);
    if (primary.length > 0) {
      predicate = primaryPredicate;
    }
  }

  const results = geokdbush.around(_index, lng, lat, Infinity, maxDistance, predicate);
  if (results.length === 0) return null;

  const rng = seed !== undefined ? mulberry32(seed) : () => Math.random();
  const chosen = Math.floor(rng() * results.length);
  return _pubs[results[chosen]];
}

/**
 * Returns the nearest `limit` pubs to (lat, lng), each with its distance in
 * meters, sorted nearest-first. Used by the beer counter to build a "where are
 * you?" picker and to auto-detect the pub the user is sitting in. Respects
 * maxKm when provided; returns [] when nothing is loaded / in range.
 */
export function findNearbyPubs(opts: {
  lat: number;
  lng: number;
  limit: number;
  maxKm?: number;
}): { pub: Pub; distanceMeters: number }[] {
  if (!_loaded || !_index || _pubs.length === 0) return [];

  const { lat, lng, limit, maxKm } = opts;
  const maxDistance = Number.isFinite(maxKm) ? maxKm : undefined;
  const results = geokdbush.around(
    _index,
    lng,
    lat,
    limit,
    maxDistance,
    (index) => isPrimaryDiscoveryPub(_pubs[index]),
  );
  return results.map((i) => ({
    pub: _pubs[i],
    // geokdbush returns results sorted by distance; recompute meters for the UI.
    distanceMeters: haversineKm(lat, lng, _pubs[i].lat, _pubs[i].lng) * 1000,
  }));
}

/**
 * Returns a pub by its id string, or null if not found.
 */
export function getPubById(id: string): Pub | null {
  if (!_loaded) return null;
  return _idMap.get(id) ?? null;
}
