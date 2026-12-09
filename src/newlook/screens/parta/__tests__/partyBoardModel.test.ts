import { parsePartyBoard, type PartyBoard } from '@/data/partyLeaderboardClient';

import { daysLeft, leaderLine, movement } from '../partyBoardModel';

function row(name: string, extra: Record<string, unknown>) {
  return { account: { id: name, display_name: name, nickname: name.toLowerCase() }, counted: true, ...extra };
}

function board(rows: Record<string, unknown>[]): PartyBoard {
  return parsePartyBoard({ entries: rows, compares_previous: true, period_end: null }, 'beers', 'week');
}

describe('party board', () => {
  it('says who leads and by how much over the runner-up', () => {
    expect(leaderLine(board([row('Kuba', { rank: 1, score: 14 }), row('Ty', { rank: 2, score: 11, is_me: true })]))).toBe(
      'Tenhle týden vede Kuba o 3 piva',
    );
    expect(leaderLine(board([row('Ty', { rank: 1, score: 5, is_me: true }), row('Kuba', { rank: null, score: 0 })]))).toBe(
      'Tenhle týden vedeš o 5 piv',
    );
  });

  it('has its own line for a tie and for an empty week', () => {
    expect(leaderLine(board([row('Ty', { rank: 1, score: 4, is_me: true }), row('Kuba', { rank: 1, score: 4 })]))).toBe(
      'Tenhle týden se dělíš o první místo',
    );
    expect(leaderLine(board([row('Ty', { rank: 3, score: 1, is_me: true }), row('Kuba', { rank: 1, score: 4 }), row('Petr', { rank: 1, score: 4 })]))).toBe(
      'Tenhle týden je na čele remíza',
    );
    expect(leaderLine(board([row('Ty', { rank: null, score: 0, is_me: true })]))).toBe('Tenhle týden ještě nikdo nevede');
  });

  it('never reads a hidden friend as zero', () => {
    const [hidden] = board([{ ...row('Honza', { rank: 1, score: 9, beers: 9 }), counted: false }]).entries;
    expect(hidden).toMatchObject({ counted: false, rank: null, score: null, beers: null });
    expect(movement(hidden, true)).toBeNull();
  });

  it('moves against the previous period only when both places are known', () => {
    const [up, down, same, fresh] = board([
      row('A', { rank: 1, previous_rank: 3 }),
      row('B', { rank: 2, previous_rank: 1 }),
      row('C', { rank: 3, previous_rank: 3 }),
      row('D', { rank: 4, previous_rank: null }),
    ]).entries;
    expect(movement(up, true)).toEqual({ kind: 'up', by: 2 });
    expect(movement(down, true)).toEqual({ kind: 'down', by: 1 });
    expect(movement(same, true)).toEqual({ kind: 'same' });
    expect(movement(fresh, true)).toBeNull();
    expect(movement(up, false)).toBeNull();
  });

  it('counts the days left with today included', () => {
    const end = '2026-12-07T00:00:00+01:00';
    expect(daysLeft(end, new Date('2026-12-01T11:00:00+01:00'))).toBe(6);
    expect(daysLeft(end, new Date('2026-12-06T22:00:00+01:00'))).toBe(1);
    expect(daysLeft(null)).toBeNull();
  });
});
