/**
 * Party board — `GET /v1/friends/leaderboard`: me against my accepted friends.
 *
 * A friend who keeps their drinking from the party arrives with `counted: false`
 * and no numbers. Boards stay in memory for the session only, per account, so
 * flipping tabs is instant and a dead signal still shows the last board seen.
 */

import { ensureAccount } from './account';
import { parseProfile, requestJson, type FriendProfile, type RawFriendProfile } from './friendsClient';
import { snapshotGeneration } from './friendsSnapshot';

export type PartyBoardCategory = 'beers' | 'pubs' | 'mapper';
export type PartyBoardPeriod = 'week' | 'year' | 'all';

export interface PartyBoardEntry {
  account: FriendProfile;
  isMe: boolean;
  /** False when the friend keeps their numbers from the party; every number below is then null. */
  counted: boolean;
  /** Null with nothing to rank. Equal scores share a place. */
  rank: number | null;
  previousRank: number | null;
  score: number | null;
  beers: number | null;
  evenings: number | null;
  pubs: number | null;
  mapperLevel: number | null;
  mapperTitle: string | null;
}

export interface PartyBoard {
  category: PartyBoardCategory;
  period: PartyBoardPeriod;
  /** When the period ends; null for the all-time board. */
  periodEnd: string | null;
  comparesPrevious: boolean;
  entries: PartyBoardEntry[];
}

const CACHE_TTL_MS = 60 * 1000;
const cache = new Map<string, { at: number; board: PartyBoard }>();

export function clearPartyBoardCache(): void {
  cache.clear();
}

const num = (value: unknown): number | null => (typeof value === 'number' && Number.isFinite(value) ? value : null);

export function parsePartyBoard(raw: Record<string, unknown>, category: PartyBoardCategory, period: PartyBoardPeriod): PartyBoard {
  const entries = Array.isArray(raw.entries) ? (raw.entries as Record<string, unknown>[]) : [];
  return {
    category: raw.category === 'beers' || raw.category === 'pubs' || raw.category === 'mapper' ? raw.category : category,
    period: raw.period === 'week' || raw.period === 'year' || raw.period === 'all' ? raw.period : period,
    periodEnd: typeof raw.period_end === 'string' ? raw.period_end : null,
    comparesPrevious: raw.compares_previous === true,
    entries: entries
      .map((e) => {
        const counted = e.counted === true;
        return {
          account: parseProfile(e.account as RawFriendProfile),
          isMe: e.is_me === true,
          counted,
          rank: counted ? num(e.rank) : null,
          previousRank: counted ? num(e.previous_rank) : null,
          score: counted ? num(e.score) : null,
          beers: counted ? num(e.beers) : null,
          evenings: counted ? num(e.evenings) : null,
          pubs: counted ? num(e.pubs) : null,
          mapperLevel: counted ? num(e.mapper_level) : null,
          mapperTitle: counted && typeof e.mapper_title === 'string' ? e.mapper_title : null,
        };
      })
      .filter((e) => e.account.id),
  };
}

/** The party board, or null when it could not load and none was seen this session. */
export async function fetchPartyBoard(
  category: PartyBoardCategory,
  period: PartyBoardPeriod,
  options: { force?: boolean; signal?: AbortSignal } = {},
): Promise<PartyBoard | null> {
  const generation = snapshotGeneration();
  const session = await ensureAccount(options.signal);
  if (!session || generation !== snapshotGeneration()) return null;
  const key = `${session.accountId}:${category}:${category === 'mapper' ? 'all' : period}`;
  const hit = cache.get(key);
  if (hit && !options.force && Date.now() - hit.at < CACHE_TTL_MS) return hit.board;

  const res = await requestJson(`/v1/friends/leaderboard?category=${category}&period=${period}`, { session, signal: options.signal });
  if (generation !== snapshotGeneration()) return null;
  if (!res.ok) return hit?.board ?? null;
  const board = parsePartyBoard(res.data, category, period);
  cache.set(key, { at: Date.now(), board });
  return board;
}
