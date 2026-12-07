import { useEffect, useState } from 'react';

import { getConfirmedDeleteIds, getQueuedDeleteIds } from '@/data/deleteDrinksQueue';
import { readScreenCache, screenCacheGeneration, writeScreenCache } from '@/data/screenCache';
import { fetchWrapped } from '@/data/wrappedClient';
import { useAccountStore } from '@/stores/accountStore';

import type { WrappedData } from './model';

export type WrappedState = { status: 'loading' } | { status: 'ok'; data: WrappedData } | { status: 'missing' } | { status: 'failed' };

const cacheKey = (accountId: string | null) => `wrapped:2026:${accountId ?? 'none'}`;

let shown: { accountId: string | null; data: WrappedData } | null = null;

function cachedWrapped(accountId: string | null): WrappedData | null {
  return readScreenCache<WrappedData>(cacheKey(accountId)) ?? null;
}

/** Marks the recap the stories show until the returned cleanup runs, so a shared card matches the screen. */
export function showWrapped(accountId: string | null, data: WrappedData): () => void {
  const entry = { accountId, data };
  shown = entry;
  return () => {
    if (shown === entry) shown = null;
  };
}

/** The recap the stories show for this account, else the last one it loaded. */
export function shownWrapped(accountId: string | null): WrappedData | null {
  return shown?.accountId === accountId ? shown.data : cachedWrapped(accountId);
}

/**
 * Loads the recap for the signed-in account. A recap already loaded this session
 * shows at once while a fresh one loads; a failed refresh keeps it.
 */
export function useWrapped(): { state: WrappedState; retry: () => void } {
  const accountId = useAccountStore((st) => st.session?.accountId ?? null);
  const removedDrinkIds = useAccountStore((st) => st.removedDrinkIds);
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ accountId: string | null; state: WrappedState } | null>(null);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    const since = screenCacheGeneration();
    void (async () => {
      const confirmed = getConfirmedDeleteIds();
      const pending = new Set(await getQueuedDeleteIds());
      removedDrinkIds.forEach((id) => {
        if (!confirmed.has(id)) pending.add(id);
      });
      const fetched = await fetchWrapped(controller.signal, [...pending]);
      if (!active) return;
      if (fetched.status === 'ok') writeScreenCache(cacheKey(accountId), fetched.data, since);
      setResult({ accountId, state: fetched.status === 'ok' ? { status: 'ok', data: fetched.data } : { status: fetched.status } });
    })();
    return () => {
      active = false;
      controller.abort();
    };
  }, [accountId, removedDrinkIds, attempt]);

  const cached = cachedWrapped(accountId);
  const fresh = result?.accountId === accountId ? result.state : null;
  let state: WrappedState;
  if (fresh?.status === 'ok') state = fresh;
  else if (cached) state = { status: 'ok', data: cached };
  else state = fresh ?? { status: 'loading' };
  return { state, retry: () => setAttempt((n) => n + 1) };
}
