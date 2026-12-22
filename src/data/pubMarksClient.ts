/**
 * Best-effort client shared by the private per-pub marks: the favourite heart
 * and the visited tick. Bearer requests with an 8 s timeout that never throw;
 * delivery guarantees live in pubMarksQueue.ts, restore and merge in
 * pubMarksSync.ts.
 *
 * Removals are a PUT with the flag set to false and a timestamp, so the server
 * applies the same last-write-wins rule as to saves. A save beyond the account
 * cap answers 409, which the queue keeps and retries instead of dropping.
 */

import { clearCachedAnonymousAccount, ensureAccount } from './account';
import { chainAbortSignal, classifyQueueHttpFailure } from './apiFetch';
import { getBackendEndpoint } from './backendConfig';

export type PubMarkFlag = 'favorite' | 'visited';

/** One mark in backend (snake_case) wire form for a PUT. A false flag removes it. */
export type WirePubMarkUpsert<F extends PubMarkFlag> = {
  name?: string;
  lat: number;
  lng: number;
  city?: string;
  external_id?: string | null;
  /** ISO-8601 of the last local change, the server's last-write-wins clock. */
  updated_at: string;
} & Record<F, boolean>;

/** One mark as returned by GET. */
export interface WirePubMark {
  /** geohash-8 cell key = the local pubKey. */
  cache_key: string;
  name: string;
  lat: number;
  lng: number;
  city?: string;
  external_id: string;
  updated_at: string;
}

/** A mark the account removed. */
export interface WirePubMarkRemoval {
  cache_key: string;
  /** ISO-8601 client time of the removal. */
  updated_at: string;
}

export type SubmitPubMarkResult = 'ok' | 'permanent-error' | 'retry';
export type FetchedPubMarks = { marks: WirePubMark[]; removed: WirePubMarkRemoval[] };

const REQUEST_TIMEOUT_MS = 8000;

function isWirePubMark(value: unknown): value is WirePubMark {
  const m = value as WirePubMark;
  return (
    !!m &&
    typeof m.cache_key === 'string' &&
    typeof m.name === 'string' &&
    typeof m.lat === 'number' &&
    typeof m.lng === 'number' &&
    typeof m.updated_at === 'string'
  );
}

function isWirePubMarkRemoval(value: unknown): value is WirePubMarkRemoval {
  const r = value as WirePubMarkRemoval;
  return !!r && typeof r.cache_key === 'string' && typeof r.updated_at === 'string';
}

export function createPubMarksClient<F extends PubMarkFlag>({
  endpoint: path,
  listKey,
  submitSource,
  fetchSource,
}: {
  endpoint: string;
  listKey: string;
  submitSource: string;
  fetchSource: string;
}) {
  /** PUT one save or removal. Never throws. */
  async function submit(payload: WirePubMarkUpsert<F>, signal?: AbortSignal): Promise<SubmitPubMarkResult> {
    if (signal?.aborted) return 'retry';
    const endpoint = getBackendEndpoint(path);
    if (!endpoint) return 'retry';
    const session = await ensureAccount(signal);
    if (!session || signal?.aborted) return 'retry';

    const abort = chainAbortSignal(signal, REQUEST_TIMEOUT_MS);
    try {
      const resp = await fetch(endpoint, {
        method: 'PUT',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${session.token}`,
        },
        body: JSON.stringify(payload),
        signal: abort.signal,
      });
      if (resp.ok) return 'ok';
      return await classifyQueueHttpFailure(resp.status, session, { source: submitSource, endpoint: path });
    } catch {
      return 'retry';
    } finally {
      abort.cleanup();
    }
  }

  /** GET the account's marks and removals, or null on any failure. Never throws. */
  async function fetchAll(signal?: AbortSignal): Promise<FetchedPubMarks | null> {
    if (signal?.aborted) return null;
    const endpoint = getBackendEndpoint(path);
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
        await clearCachedAnonymousAccount(session, { source: fetchSource, endpoint: path });
        return null;
      }
      if (!resp.ok) return null;
      const data = (await resp.json()) as Record<string, unknown> | null;
      const marks = data?.[listKey];
      if (!Array.isArray(marks)) return null;
      const removed = Array.isArray(data?.removed) ? data.removed : [];
      return { marks: marks.filter(isWirePubMark), removed: removed.filter(isWirePubMarkRemoval) };
    } catch {
      return null;
    } finally {
      abort.cleanup();
    }
  }

  return { submit, fetchAll };
}
