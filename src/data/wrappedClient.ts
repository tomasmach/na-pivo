/**
 * Wire contract of GET /v1/me/wrapped/2026, the yearly beer recap the server
 * aggregates from every synced drink and from the friends the person shares with.
 */

import type { WrappedData, WrappedRank, WrappedTypeId } from '@/newlook/screens/wrapped/model';

import { clearCachedAnonymousAccount, ensureAccount } from './account';
import { chainAbortSignal } from './apiFetch';
import { getBackendEndpoint } from './backendConfig';

const REQUEST_TIMEOUT_MS = 15_000;
const MAX_EXCLUDED_DRINKS = 100;
const TYPES: readonly WrappedTypeId[] = ['na-jedno', 'partak', 'objevitel', 'ochutnavac', 'stamgast', 'klasik', 'pohodar'];

/** `missing`: this server has no recap (older backend); the app hides the entry. */
export type WrappedResult = { status: 'ok'; data: WrappedData } | { status: 'missing' } | { status: 'failed' };

type Raw = Record<string, unknown>;

const isObject = (v: unknown): v is Raw => typeof v === 'object' && v !== null && !Array.isArray(v);
const int = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) && v >= 0 ? Math.round(v) : null);
const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : null);
const text = (v: unknown): string | null => (typeof v === 'string' && v.trim().length > 0 ? v.trim() : null);
const day = (v: unknown): string | null => (typeof v === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(v) ? v : null);

function counted(v: unknown): { name: string; count: number } | null {
  if (!isObject(v)) return null;
  const name = text(v.name);
  const count = int(v.count);
  return name && count !== null ? { name, count } : null;
}

function rank(v: unknown): WrappedRank | null {
  if (!isObject(v)) return null;
  const topPercent = num(v.top_percent);
  const people = int(v.people);
  return topPercent !== null && topPercent > 0 && topPercent <= 100 && people ? { topPercent, people } : null;
}

/** Each card's part is dropped on its own when malformed, so one odd field never hides the whole recap. */
export function parseWrapped(body: unknown): WrappedData | null {
  if (!isObject(body)) return null;
  const beers = int(body.beers);
  const type = TYPES.find((t) => t === body.type);
  if (beers === null || !type) return null;

  const oneNight = isObject(body.one_night) && day(body.one_night.day) ? { day: day(body.one_night.day)!, pub: text(body.one_night.pub) ?? '' } : null;

  let evenings: WrappedData['evenings'] = null;
  if (isObject(body.evenings)) {
    const e = body.evenings;
    const byWeekday = Array.isArray(e.by_weekday) && e.by_weekday.length === 7 ? e.by_weekday.map(int) : null;
    const count = int(e.count);
    const topWeekday = int(e.top_weekday);
    const topMonth = int(e.top_month);
    if (byWeekday && byWeekday.every((n) => n !== null) && count !== null && topWeekday !== null && topWeekday <= 6 && topMonth !== null && topMonth >= 1 && topMonth <= 12) {
      evenings = { count, byWeekday: byWeekday as number[], topWeekday, topMonth: topMonth - 1 };
    }
  }

  let pub: WrappedData['pub'] = null;
  if (isObject(body.pub)) {
    const p = body.pub;
    const name = text(p.name);
    const values = [int(p.evenings), int(p.total_evenings), int(p.pubs), int(p.cities)];
    if (name && values.every((n) => n !== null)) {
      const [evs, total, pubs, cities] = values as number[];
      pub = { name, evenings: evs, totalEvenings: total, pubs, cities };
    }
  }

  let beer: WrappedData['beer'] = null;
  if (isObject(body.beer)) {
    const b = body.beer;
    const top = counted(b);
    const total = int(b.total);
    const others = Array.isArray(b.others) ? b.others.map(counted).filter((o): o is { name: string; count: number } => o !== null).slice(0, 2) : [];
    const rest = isObject(b.rest) && int(b.rest.kinds) !== null && int(b.rest.count) !== null ? { kinds: int(b.rest.kinds)!, count: int(b.rest.count)! } : null;
    if (top && total !== null) beer = { ...top, total, others, rest };
  }

  const crewRaw = isObject(body.crew) ? body.crew : null;
  const crewName = crewRaw ? text(crewRaw.name) : null;
  const crewEvenings = crewRaw ? int(crewRaw.evenings) : null;
  const crew = crewName && crewEvenings ? { name: crewName, evenings: crewEvenings } : null;

  const nightRaw = isObject(body.night) ? body.night : null;
  const nightDay = nightRaw ? day(nightRaw.day) : null;
  const nightBeers = nightRaw ? int(nightRaw.beers) : null;
  const night = nightRaw && nightDay && nightBeers ? { pub: text(nightRaw.pub), day: nightDay, beers: nightBeers } : null;
  const compareRaw = isObject(body.compare) ? body.compare : null;
  const compare = compareRaw
    ? {
        beers: rank(compareRaw.beers),
        evenings: rank(compareRaw.evenings),
        night: rank(compareRaw.night),
        beerFans: rank(compareRaw.beer_fans),
        pubRegulars: rank(compareRaw.pub_regulars),
      }
    : null;

  return {
    beers,
    eveningCount: int(body.evening_count) ?? evenings?.count ?? 0,
    liters: num(body.liters) ?? 0,
    spendCzk: int(body.spend_czk),
    oneNight,
    evenings,
    pub,
    beer,
    crew,
    night,
    compare,
    type,
  };
}

function deviceTimezone(): string | null {
  try {
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return typeof zone === 'string' && zone.length > 0 ? zone : null;
  } catch {
    return null;
  }
}

/** Never throws. */
export async function fetchWrapped(signal?: AbortSignal, excludeClientIds: readonly string[] = []): Promise<WrappedResult> {
  const base = getBackendEndpoint('/v1/me/wrapped/2026');
  if (!base || signal?.aborted) return { status: 'failed' };
  if (excludeClientIds.length > MAX_EXCLUDED_DRINKS) return { status: 'failed' };
  const params: string[] = [];
  const zone = deviceTimezone();
  if (zone) params.push(`timezone=${encodeURIComponent(zone)}`);
  if (excludeClientIds.length > 0) params.push(`exclude_client_ids=${excludeClientIds.map(encodeURIComponent).join(',')}`);
  const endpoint = params.length > 0 ? `${base}${base.includes('?') ? '&' : '?'}${params.join('&')}` : base;

  const session = await ensureAccount(signal);
  if (!session || signal?.aborted) return { status: 'failed' };

  const abort = chainAbortSignal(signal, REQUEST_TIMEOUT_MS);
  try {
    const resp = await fetch(endpoint, { method: 'GET', headers: { Authorization: `Bearer ${session.token}` }, signal: abort.signal });
    if (resp.status === 401) {
      await clearCachedAnonymousAccount(session, { source: 'wrapped_fetch', endpoint: '/v1/me/wrapped/2026' });
      return { status: 'failed' };
    }
    if (resp.status === 404) return { status: 'missing' };
    if (!resp.ok) return { status: 'failed' };
    const data = parseWrapped(await resp.json());
    return data ? { status: 'ok', data } : { status: 'failed' };
  } catch {
    return { status: 'failed' };
  } finally {
    abort.cleanup();
  }
}
