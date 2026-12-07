import { parseWrapped } from '@/data/wrappedClient';
import { wrappedCs } from '@/i18n/nv/wrapped.cs';

import { belowShare, topShare } from '../cards/shared';
import { czechInstrumental } from '../czech';
import { inWrappedSeason, wrappedCards } from '../model';
import { tallyLayout } from '../tally';

const FULL = {
  year: 2026,
  beers: 15,
  evening_count: 4,
  liters: 7.5,
  spend_czk: 740,
  one_night: null,
  evenings: { count: 4, by_weekday: [0, 0, 1, 0, 2, 1, 0], top_weekday: 4, top_month: 10 },
  pub: { name: 'U Pinkasů', evenings: 3, total_evenings: 4, pubs: 5, cities: 2 },
  beer: { name: 'Pilsner Urquell', count: 11, total: 15, others: [{ name: 'Kozel 11°', count: 3 }, { name: 'Bernard 11°', count: 1 }], rest: null },
  crew: { name: 'Honza', evenings: 3 },
  night: { pub: 'Lokál', day: '2026-08-14', beers: 6 },
  type: 'partak',
};

describe('parseWrapped', () => {
  it('reads every card and turns the month into an index', () => {
    const data = parseWrapped(FULL)!;
    expect(wrappedCards(data)).toEqual(['total', 'evenings', 'pub', 'beer', 'crew', 'night', 'type']);
    expect(data.evenings?.topMonth).toBe(9);
    expect(data.eveningCount).toBe(4);
  });

  it('drops only the malformed card', () => {
    const data = parseWrapped({ ...FULL, evenings: { count: 4, by_weekday: [1, 2], top_weekday: 4, top_month: 10 }, crew: { name: '', evenings: 3 } })!;
    expect(wrappedCards(data)).toEqual(['total', 'pub', 'beer', 'night', 'type']);
  });

  it('rejects a body without beers or with an unknown type', () => {
    expect(parseWrapped({ ...FULL, type: 'robot' })).toBeNull();
    expect(parseWrapped({ ...FULL, beers: -1 })).toBeNull();
    expect(parseWrapped(null)).toBeNull();
  });

  it('reads the comparison and plays its card after the beer card', () => {
    const data = parseWrapped({
      ...FULL,
      compare: { beers: { top_percent: 4.82, people: 4524 }, evenings: { top_percent: 140, people: 10 }, night: null, pub_regulars: { top_percent: 3, people: 0 } },
    })!;
    expect(data.compare).toEqual({ beers: { topPercent: 4.82, people: 4524 }, evenings: null, night: null, pubRegulars: null });
    expect(wrappedCards(data)).toEqual(['total', 'evenings', 'pub', 'beer', 'compare', 'crew', 'night', 'type']);
    expect(parseWrapped(FULL)!.compare).toBeNull();
  });

  it('keeps a small year to the two cards that always play', () => {
    const data = parseWrapped({ ...FULL, beers: 3, evenings: null, pub: null, beer: null, crew: null, night: null, one_night: { day: '2026-09-12', pub: 'Lokál' }, type: 'na-jedno' })!;
    expect(wrappedCards(data)).toEqual(['total', 'type']);
    expect(data.oneNight).toEqual({ day: '2026-09-12', pub: 'Lokál' });
  });
});

describe('tallyLayout', () => {
  it('draws four uprights and one stroke across per full group', () => {
    const layout = tallyLayout(15, 350, 300);
    expect(layout.groups).toBe(3);
    expect(layout.strokes).toHaveLength(15);
  });

  it('leaves an unfinished group without the stroke across', () => {
    expect(tallyLayout(7, 350, 300).strokes).toHaveLength(7);
    expect(tallyLayout(4, 350, 300).strokes).toHaveLength(4);
  });

  it('stays inside the box and is the same every time', () => {
    const a = tallyLayout(312, 350, 400);
    const b = tallyLayout(312, 350, 400);
    expect(a).toEqual(b);
    for (const s of a.strokes) {
      for (const x of [s.x1, s.x2]) expect(x).toBeGreaterThan(-a.strokeWidth * 2);
      for (const x of [s.x1, s.x2]) expect(x).toBeLessThan(350 + a.strokeWidth * 2);
      for (const y of [s.y1, s.y2]) expect(y).toBeGreaterThan(-a.strokeWidth * 2);
      for (const y of [s.y1, s.y2]) expect(y).toBeLessThan(400 + a.strokeWidth * 2);
    }
    expect(a.strokeWidth).toBeLessThan(tallyLayout(15, 350, 400).strokeWidth);
  });
});

describe('compare shares', () => {
  it('never puts more people under the line than the rounded top leaves', () => {
    expect([topShare(5.22), belowShare(5.22)]).toEqual(['6', '94']);
    expect([topShare(0.37), belowShare(0.37)]).toEqual(['0,4', '99,6']);
  });
});

describe('czechInstrumental', () => {
  it.each([
    ['Honza', 'Honzou'],
    ['Petra', 'Petrou'],
    ['Tomáš', 'Tomášem'],
    ['Jan Novák', 'Janem'],
    ['Jiří', 'Jiřím'],
    ['Marie', 'Marií'],
  ])('%s → %s', (name, expected) => {
    expect(czechInstrumental(name)).toBe(expected);
  });

  it.each(['Marek', 'Pavel', 'Dagmar', 'Nikol', '@pivar', 'honza', 'Mo'])('leaves %s to "Ty a …"', (name) => {
    expect(czechInstrumental(name)).toBeNull();
  });
});

/** Prepositions keep their number on the same line with a no-break space. */
const plain = (text: string) => text.replace(/\u00A0/g, ' ');

describe('Czech copy', () => {
  it('picks z/ze and v/ve by how the number is read', () => {
    expect(plain(wrappedCs.pub.share(3, 4))).toBe('3 večery ze 4.');
    expect(plain(wrappedCs.pub.share(5, 9))).toBe('5 večerů z 9.');
    expect(plain(wrappedCs.pub.share(2, 12))).toBe('2 večery ze 12.');
    expect(plain(wrappedCs.pub.share(1, 104))).toBe('1 večer ze 104.');
    expect(plain(wrappedCs.beer.of(15))).toBe('z 15 piv');
    expect(plain(wrappedCs.beer.of(7))).toBe('ze 7 piv');
    expect(plain(wrappedCs.pub.all(5, 2))).toBe('CELKEM 5 HOSPOD VE 2 MĚSTECH.');
    expect(plain(wrappedCs.pub.all(1, 1))).toBe('CELKEM 1 HOSPODA V 1 MĚSTĚ.');
    expect(plain(wrappedCs.pub.all(3, 0))).toBe('CELKEM 3 HOSPODY.');
  });

  it('says litres like the design', () => {
    expect(wrappedCs.total.liters('7,5', 7.5)).toBe('ZHRUBA 7,5 LITRU.');
    expect(wrappedCs.total.liters('156', 156)).toBe('ZHRUBA 156 LITRŮ.');
    expect(wrappedCs.total.liters('2', 2)).toBe('ZHRUBA 2 LITRY.');
  });

  it('names the day and month', () => {
    expect(wrappedCs.evenings.day(4)).toBe('Nejčastěji v pátek.');
    expect(wrappedCs.evenings.day(2)).toBe('Nejčastěji ve středu.');
    expect(wrappedCs.evenings.month(9)).toBe('NEJVÍC PIV PADLO V ŘÍJNU.');
    expect(wrappedCs.evenings.title(4)).toBe('VEČERY NA PIVU');
    expect(wrappedCs.evenings.title(104)).toBe('VEČERŮ NA PIVU');
  });
});

describe('inWrappedSeason', () => {
  it('lasts through the last day of 2026 on the phone clock and ends with the new year', () => {
    expect(inWrappedSeason(new Date(2026, 11, 7, 12))).toBe(true);
    expect(inWrappedSeason(new Date(2026, 11, 31, 23, 59, 59))).toBe(true);
    expect(inWrappedSeason(new Date(2027, 0, 1, 0, 0, 0))).toBe(false);
  });
});
