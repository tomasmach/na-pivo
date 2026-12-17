import type { PartyBoard, PartyBoardEntry } from '@/data/partyLeaderboardClient';
import { t } from '@/i18n';

import { personName } from './partaModel';

const DAY_MS = 24 * 60 * 60 * 1000;

/** What the Parta card says about this week's beers. */
export function leaderLine(board: PartyBoard): string {
  const ranked = board.entries.filter((e) => e.rank !== null && (e.score ?? 0) > 0);
  const top = ranked.filter((e) => e.rank === 1);
  if (!top.length) return t.nv.parta.partyNobodyLeads;
  if (top.length > 1) return top.some((e) => e.isMe) ? t.nv.parta.partyYouShareLead : t.nv.parta.partyTieLead;
  const leader = top[0];
  const runnerUp = ranked.find((e) => e !== leader)?.score ?? 0;
  const margin = (leader.score ?? 0) - runnerUp;
  return leader.isMe ? t.nv.parta.partyYouLead(margin) : t.nv.parta.partyLeads(personName(leader.account), margin);
}

/** Calendar days left in the period, today included; null for all time. */
export function daysLeft(periodEnd: string | null, now: Date = new Date()): number | null {
  if (!periodEnd) return null;
  const end = new Date(periodEnd).getTime();
  if (Number.isNaN(end)) return null;
  return Math.max(1, Math.ceil((end - now.getTime()) / DAY_MS));
}

export type Move = { kind: 'up' | 'down'; by: number } | { kind: 'same' } | null;

export function movement(entry: PartyBoardEntry, comparesPrevious: boolean): Move {
  if (!comparesPrevious || entry.rank === null || entry.previousRank === null) return null;
  const by = entry.previousRank - entry.rank;
  if (by > 0) return { kind: 'up', by };
  if (by < 0) return { kind: 'down', by: -by };
  return { kind: 'same' };
}
