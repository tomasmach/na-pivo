export const WRAPPED_YEAR = 2026;

/** The profile offers the recap, and it opens once by itself, until the last day of its year on the phone's clock. */
export function inWrappedSeason(now: Date): boolean {
  return now.getFullYear() === WRAPPED_YEAR;
}

export type WrappedTypeId = 'na-jedno' | 'partak' | 'objevitel' | 'ochutnavac' | 'stamgast' | 'klasik' | 'pohodar';

export type WrappedCardKind = 'total' | 'evenings' | 'pub' | 'beer' | 'compare' | 'crew' | 'night' | 'type';

/** A place among everyone who drank this year, sent only when it praises (top quarter). */
export type WrappedRank = { topPercent: number; people: number };

export type WrappedCompare = {
  beers: WrappedRank | null;
  evenings: WrappedRank | null;
  night: WrappedRank | null;
  pubRegulars: WrappedRank | null;
};

export type WrappedData = {
  beers: number;
  eveningCount: number;
  liters: number;
  spendCzk: number | null;
  /** Up to four beers, all on one evening in one pub. */
  oneNight: { day: string; pub: string } | null;
  evenings: { count: number; byWeekday: number[]; topWeekday: number; topMonth: number } | null;
  pub: { name: string; evenings: number; totalEvenings: number; pubs: number; cities: number } | null;
  beer: { name: string; count: number; total: number; others: { name: string; count: number }[]; rest: { kinds: number; count: number } | null } | null;
  crew: { name: string; evenings: number } | null;
  night: { pub: string | null; day: string; beers: number } | null;
  /** Null from servers before the comparison existed. */
  compare: WrappedCompare | null;
  type: WrappedTypeId;
};

/** Cards in the order they play; a card shows only when the person has data for it. */
export function wrappedCards(data: WrappedData): WrappedCardKind[] {
  const cards: WrappedCardKind[] = ['total'];
  if (data.evenings) cards.push('evenings');
  if (data.pub) cards.push('pub');
  if (data.beer) cards.push('beer');
  if (data.compare?.beers) cards.push('compare');
  if (data.crew) cards.push('crew');
  if (data.night) cards.push('night');
  cards.push('type');
  return cards;
}
