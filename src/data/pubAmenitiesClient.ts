/**
 * "Zmapuj hospodu" amenities sync client — pushes per-amenity community votes to
 * the backend, pulls the account's own votes back down, fetches public aggregates
 * for visible pubs.
 *
 * Same conventions as pubRatingsClient: best-effort Bearer requests with an 8s
 * timeout that NEVER throw. Delivery guarantees live in pubAmenitiesQueue.ts
 * (persist-before-send + retry on launch/foreground). Restore/merge lives in
 * pubAmenitiesSync.ts.
 *
 * Unlike a private rating, an amenity vote is a PUBLIC contribution: the backend
 * folds every user's votes into a per-pub, per-amenity aggregate shown to
 * everyone and powering a future map filter. The vote itself is still per-account
 * (Bearer) and stays the user's own to edit/retract. lat/lng ride only in the
 * user-triggered PUT body and are NEVER logged; the backend re-derives the
 * geohash-8 cache_key from them.
 *
 * Wire format is snake_case; the store speaks camelCase and the sync layer maps
 * between the two. submitAmenityVotes returns the SAME three-state result the
 * ratings queue uses to decide keep/drop:
 *   - 'ok'              → 2xx: reached the backend, drop from queue.
 *   - 'permanent-error' → 400/422: this byte-stable payload will never succeed.
 *   - 'retry'           → network/timeout/5xx/429/401/dormant: keep + retry.
 * A 429 also pauses every vote PUT until Retry-After plus backoff has passed
 * (pubAmenitiesRateLimit.ts); a paused submit returns 'retry' without sending.
 *
 * The read sides (fetchMyAmenityVotes / fetchPubAmenities) return the
 * parsed value or null on ANY failure (never throw).
 */

import { clearCachedAnonymousAccount, ensureAccount } from './account';
import { getBackendEndpoint } from './backendConfig';
import { chainAbortSignal, classifyQueueHttpFailure } from './apiFetch';
import {
  getAmenityVotesRateLimitGeneration,
  getAmenityVotesRetryAt,
  isAmenityVotesPaused,
  noteAmenityVotesResponse,
} from './pubAmenitiesRateLimit';
import { trackClientEvent } from './telemetryClient';

/**
 * One PUT body row (the whole body is wrapped: { votes: [ WireAmenityVote, ... ] }).
 * cache_key is re-derived server-side from lat/lng (never sent). One amenity per row.
 */
export interface WireAmenityVote {
  name?: string;
  lat: number;
  lng: number;
  city?: string;
  external_id?: string | null;
  amenity_key: string;
  /** 'yes' | 'no' | null — null = clear/tombstone. */
  value: 'yes' | 'no' | null;
  taxonomy_version?: number;
  /** ISO-8601 — server-side per-amenity last-write-wins key. */
  client_updated_at: string;
}

/** One amenity's public truth for one pub. */
export interface WireAmenityAggregate {
  amenity_key: string;
  /** The aggregated verdict. */
  status: 'yes' | 'no' | 'disputed' | 'unknown';
  /** 0..1 (wire-rounded to 2 dp). */
  confidence: number;
  yes_count: number;
  no_count: number;
  /** distinct accounts with a live vote here. */
  distinct_voter_count: number;
  /** caller's own vote, exact overlay (no +1 heuristic); null/omitted when anon. */
  my_value?: 'yes' | 'no' | null;
}

/** Per-pub mapper completeness, nested in WirePubAmenities. */
export interface WireAmenityCompleteness {
  /** distinct ACTIVE amenities with status != 'unknown'. */
  mapped_count: number;
  /** active amenity count (server-authoritative denominator). */
  total_kinds: number;
  /** mapped_count / total_kinds, 0..1, clamped. */
  pct: number;
}

/** Full mapped-state of one pub (aggregates batch read item). */
export interface WirePubAmenities {
  cache_key: string;
  /** distinct accounts who voted any amenity at this pub. */
  mapper_count: number;
  completeness: WireAmenityCompleteness;
  amenities: WireAmenityAggregate[];
}

/** The account's own votes, for cross-device restore. */
export interface WireMyAmenityVote {
  cache_key: string;
  pub_identity_key?: string;
  name?: string;
  amenity_key: string;
  value: 'yes' | 'no' | null;
  client_updated_at: string;
}

/**
 * The COMPACT Mapér snapshot returned with a community contribution: no levels
 * or xp_rules, and the counters are optional.
 */
export interface WireMapperSnapshot {
  xp: number;
  level: number;
  title: string;
  xp_into_level: number;
  /** null at the top level. */
  xp_for_next_level: number | null;
  distinct_mapped_pubs?: number;
  amenity_votes_count?: number;
  first_mapper_count?: number;
  completed_pubs_count?: number;
}

/** Outcome of one submit attempt — drives queue keep/drop decisions. */
export type SubmitAmenityResult = 'ok' | 'permanent-error' | 'retry';

const REQUEST_TIMEOUT_MS = 8000;

type AmenityOperation = 'submit_votes' | 'fetch_votes' | 'fetch_aggregates';

function trackAmenitySynced(operation: 'submit_votes'): void {
  void trackClientEvent({
    event: 'amenity_vote_synced',
    context: { operation },
  });
}

function trackAmenitySyncFailed(
  operation: AmenityOperation,
  details: { status?: number; reason: string; result?: SubmitAmenityResult; retryable?: boolean },
): void {
  void trackClientEvent({
    event: 'amenity_vote_failed',
    severity: 'warning',
    context: {
      operation,
      status: details.status,
      reason: details.reason,
      sync_result: details.result,
      retryable: details.retryable,
    },
  });
}

/**
 * PUT one or more amenity votes (the body is wrapped: { votes: [...] }). Returns a
 * three-state result (see SubmitAmenityResult). Never throws. Dormant backend or
 * missing account → 'retry' so the payload stays queued; the local vote still
 * works regardless.
 */
export async function submitAmenityVotes(
  votes: WireAmenityVote[],
  signal?: AbortSignal,
  onAccountUnavailable?: () => void,
): Promise<SubmitAmenityResult> {
  if (signal?.aborted) return 'retry';

  const endpoint = getBackendEndpoint('/v1/pub-amenities/votes');
  if (!endpoint) {
    trackAmenitySyncFailed('submit_votes', {
      reason: 'backend_unconfigured',
      result: 'retry',
      retryable: true,
    });
    return 'retry';
  }

  // A recent 429 pauses every vote PUT; the queue keeps this vote for later.
  if (await getAmenityVotesRetryAt()) return 'retry';

  const session = await ensureAccount(signal);
  if (!session || signal?.aborted) {
    if (!session && !signal?.aborted) onAccountUnavailable?.();
    trackAmenitySyncFailed('submit_votes', {
      reason: signal?.aborted ? 'aborted' : 'account_unavailable',
      result: 'retry',
      retryable: true,
    });
    return 'retry';
  }
  // Another request may have hit 429 while the account was loading.
  if (isAmenityVotesPaused()) return 'retry';

  const rateLimitGeneration = getAmenityVotesRateLimitGeneration();
  const abort = chainAbortSignal(signal, REQUEST_TIMEOUT_MS);
  try {
    const resp = await fetch(endpoint, {
      method: 'PUT',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${session.token}`,
      },
      body: JSON.stringify({ votes }),
      signal: abort.signal,
    });
    await noteAmenityVotesResponse(resp, rateLimitGeneration);

    if (resp.ok) {
      trackAmenitySynced('submit_votes');
      return 'ok';
    }
    const result = await classifyQueueHttpFailure(resp.status, session, {
      source: 'amenity_votes_submit',
      endpoint: '/v1/pub-amenities/votes',
    });
    trackAmenitySyncFailed('submit_votes', {
      status: resp.status,
      reason: 'http_error',
      result,
      retryable: result === 'retry',
    });
    return result;
  } catch {
    trackAmenitySyncFailed('submit_votes', {
      reason: 'network_or_timeout',
      result: 'retry',
      retryable: true,
    });
    return 'retry';
  } finally {
    abort.cleanup();
  }
}

function isWireMyAmenityVote(value: unknown): value is WireMyAmenityVote {
  const v = value as WireMyAmenityVote;
  return (
    !!v &&
    typeof v.cache_key === 'string' &&
    typeof v.amenity_key === 'string' &&
    (v.value === 'yes' || v.value === 'no' || v.value === null) &&
    typeof v.client_updated_at === 'string'
  );
}

/**
 * GET the account's own amenity votes (the PULL side). Returns the parsed array,
 * or null on ANY failure (dormant backend, no account, network/timeout, non-2xx,
 * malformed body). Never throws. Parses the { votes: [...] } wrapper.
 */
export async function fetchMyAmenityVotes(signal?: AbortSignal): Promise<WireMyAmenityVote[] | null> {
  if (signal?.aborted) return null;

  const endpoint = getBackendEndpoint('/v1/pub-amenities/votes');
  if (!endpoint) return null;

  const session = await ensureAccount(signal);
  if (!session || signal?.aborted) return null;

  const abort = chainAbortSignal(signal, REQUEST_TIMEOUT_MS);
  try {
    const resp = await fetch(endpoint, {
      method: 'GET',
      headers: { Authorization: `Bearer ${session.token}` },
      signal: abort.signal,
    });

    if (resp.status === 401) {
      await clearCachedAnonymousAccount(session, {
        source: 'amenity_votes_fetch',
        endpoint: '/v1/pub-amenities/votes',
      });
      return null;
    }
    if (!resp.ok) {
      trackAmenitySyncFailed('fetch_votes', {
        status: resp.status,
        reason: 'http_error',
        retryable: true,
      });
      return null;
    }

    const data = (await resp.json()) as { votes?: unknown };
    if (!data || !Array.isArray(data.votes)) return null;
    return data.votes.filter(isWireMyAmenityVote);
  } catch {
    trackAmenitySyncFailed('fetch_votes', {
      reason: 'network_or_timeout',
      retryable: true,
    });
    return null;
  } finally {
    abort.cleanup();
  }
}

function isWireAmenityAggregate(value: unknown): value is WireAmenityAggregate {
  const a = value as WireAmenityAggregate;
  return (
    !!a &&
    typeof a.amenity_key === 'string' &&
    typeof a.yes_count === 'number' &&
    typeof a.no_count === 'number'
  );
}

function isWirePubAmenities(value: unknown): value is WirePubAmenities {
  const p = value as WirePubAmenities;
  return !!p && typeof p.cache_key === 'string' && Array.isArray(p.amenities);
}

/**
 * GET public amenity aggregates for a batch of pubs (AllowAny). Pass the cache_keys
 * (= local pubKeys). Returns the parsed array, or null on ANY failure. Never
 * throws. Parses the { pubs: [...] } wrapper. This is a separate cheap read with
 * its own short TTL — it does NOT bolt onto the Mapy-cached /v1/pubs/near.
 */
export async function fetchPubAmenities(
  cacheKeys: string[],
  signal?: AbortSignal,
  name?: string,
): Promise<WirePubAmenities[] | null> {
  if (signal?.aborted) return null;
  const keys = cacheKeys.filter((k) => typeof k === 'string' && k.length > 0);
  if (keys.length === 0) return [];

  const query = keys.map((k) => encodeURIComponent(k)).join(',');
  const nameQuery = name ? `&name=${encodeURIComponent(name)}` : '';
  const endpoint = getBackendEndpoint(`/v1/pub-amenities?cache_keys=${query}${nameQuery}`);
  if (!endpoint) return null;

  // Aggregates are AllowAny, but we still attach a Bearer when we have one so the
  // server can fill in my_value for the caller's own votes.
  const session = await ensureAccount(signal);
  if (signal?.aborted) return null;

  const abort = chainAbortSignal(signal, REQUEST_TIMEOUT_MS);
  try {
    const headers: Record<string, string> = {};
    if (session) headers.Authorization = `Bearer ${session.token}`;
    const resp = await fetch(endpoint, {
      method: 'GET',
      headers,
      signal: abort.signal,
    });

    if (resp.status === 401) {
      await clearCachedAnonymousAccount(session, {
        source: 'pub_amenities_fetch',
        endpoint: '/v1/pub-amenities',
      });
      return null;
    }
    if (!resp.ok) {
      trackAmenitySyncFailed('fetch_aggregates', {
        status: resp.status,
        reason: 'http_error',
        retryable: true,
      });
      return null;
    }

    const data = (await resp.json()) as { pubs?: unknown };
    if (!data || !Array.isArray(data.pubs)) return null;
    return data.pubs.filter(isWirePubAmenities).map((pub) => ({
      ...pub,
      amenities: pub.amenities.filter(isWireAmenityAggregate),
    }));
  } catch {
    trackAmenitySyncFailed('fetch_aggregates', {
      reason: 'network_or_timeout',
      retryable: true,
    });
    return null;
  } finally {
    abort.cleanup();
  }
}
