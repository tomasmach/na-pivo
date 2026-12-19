import fs from 'fs';
import path from 'path';
import vm from 'vm';

import { drinkAbv, estimateAlcohol, type BodyProfile, type EstimateDrink } from '@/drinks/alcoholEstimate';

interface WebDrink {
  abv: number;
  ml: number;
  atMs: number;
}

interface WebEstimate {
  now: number;
  low: number;
  high: number;
  zeroAtMs: number;
  absorbing: boolean;
  rising: { promile: number; atMs: number } | null;
}

interface WebModel {
  DRINKS: Record<'beer10' | 'beer12' | 'wine' | 'shot', { abv: number; ml: number }>;
  LIMITS: Record<'age' | 'heightCm' | 'weightKg', { min: number; max: number }>;
  estimate(drinks: WebDrink[], profile: BodyProfile, nowMs: number): WebEstimate | null;
  drinkingWindow(from: string, to: string, nowMs: number): { startMs: number; endMs: number };
  drinkTimes(counts: Partial<Record<keyof WebModel['DRINKS'], number>>, startMs: number, endMs: number): WebDrink[];
}

const source = fs.readFileSync(path.join(__dirname, '../backend/pubs/static/pubs/web/promile.js'), 'utf8');
const sandbox: { NaPivoPromile?: WebModel } = {};
vm.runInNewContext(source, sandbox);
const web = sandbox.NaPivoPromile!;

const APP_DRINKS: Record<Kind, Pick<EstimateDrink, 'beerName' | 'drinkType'>> = {
  beer10: { beerName: 'Pivo 10°', drinkType: 'beer' },
  beer12: { beerName: 'Pivo 12°', drinkType: 'beer' },
  wine: { beerName: 'Víno', drinkType: 'wine' },
  shot: { beerName: 'Panák', drinkType: 'shot' },
};

function at(hhmm: string, day = 17): number {
  return Date.parse(`2026-10-${day}T${hhmm}:00`);
}

type Kind = keyof WebModel['DRINKS'];
type Evening = [Kind, string, number?][];

function both(evening: Evening, profile: BodyProfile, nowMs: number) {
  const app = estimateAlcohol(
    evening.map(([kind, time, day], i) => ({ id: String(i), ...APP_DRINKS[kind], at: new Date(at(time, day)).toISOString() })),
    profile,
    nowMs,
  );
  const site = web.estimate(
    evening.map(([kind, time, day]) => ({ ...web.DRINKS[kind], atMs: at(time, day) })),
    profile,
    nowMs,
  );
  return { app, site };
}

const MAN: BodyProfile = { sex: 'male', age: 32, heightCm: 182, weightKg: 84 };
const WOMAN: BodyProfile = { sex: 'female', age: 27, heightCm: 165, weightKg: 58 };

describe('promile calculator on the web', () => {
  it('counts each drink with the alcohol the app gives it', () => {
    for (const kind of Object.keys(APP_DRINKS) as Kind[]) {
      expect(web.DRINKS[kind].abv).toBe(drinkAbv(APP_DRINKS[kind]));
    }
  });

  const REFERENCE: Evening = [['beer12', '19:10'], ['beer12', '19:50'], ['beer12', '20:35'], ['beer12', '21:20'], ['shot', '22:05']];
  const cases: [string, BodyProfile, Evening, number][] = [
    ['the reference evening', MAN, REFERENCE, at('22:40')],
    ['the same evening next morning', MAN, REFERENCE, at('03:00', 18)],
    ['a round still being absorbed', MAN, [['beer10', '20:00'], ['beer10', '20:00'], ['beer10', '20:00']], at('20:10')],
    ['wine and shots for a smaller woman', WOMAN, [['wine', '18:30'], ['wine', '19:30'], ['shot', '21:00'], ['beer10', '21:30']], at('23:15')],
  ];

  it.each(cases)('shows what the app shows for %s', (_name, profile, evening, nowMs) => {
    const { app, site } = both(evening, profile, nowMs);

    expect(app).not.toBeNull();
    expect(site).toEqual({
      now: app!.now,
      low: app!.low,
      high: app!.high,
      zeroAtMs: app!.zeroAt.getTime(),
      absorbing: app!.absorbing,
      rising: app!.rising ? { promile: app!.rising.promile, atMs: app!.rising.at.getTime() } : null,
    });
  });

  it('says zero when the app does', () => {
    const { app, site } = both([['beer12', '19:00']], MAN, at('23:00'));

    expect(app).toBeNull();
    expect(site).toBeNull();
  });

  it('keeps the body limits of the app', () => {
    expect(web.LIMITS).toEqual({ age: { min: 18, max: 99 }, heightCm: { min: 140, max: 220 }, weightKg: { min: 40, max: 200 } });
  });

  it('reads an evening that ended before midnight from the next morning', () => {
    expect(web.drinkingWindow('19:00', '23:30', at('08:00', 18))).toEqual({ startMs: at('19:00'), endMs: at('23:30') });
  });

  it('reads an evening past midnight', () => {
    expect(web.drinkingWindow('21:00', '01:30', at('02:00', 18))).toEqual({ startMs: at('21:00'), endMs: at('01:30', 18) });
  });

  it('takes an end a few minutes ahead as now, not as yesterday', () => {
    expect(web.drinkingWindow('18:00', '20:20', at('20:10'))).toEqual({ startMs: at('18:00'), endMs: at('20:10') });
  });

  it('reads an evening whose times have not come yet today as yesterday', () => {
    expect(web.drinkingWindow('20:20', '20:50', at('20:10', 18))).toEqual({ startMs: at('20:20'), endMs: at('20:50') });
  });

  it('puts the first drink at the first time, the last at the last and the rest evenly between', () => {
    const times = (counts: Partial<Record<Kind, number>>) =>
      web.drinkTimes(counts, at('19:00'), at('23:00')).map((drink) => drink.atMs);

    expect(times({ beer12: 4, shot: 1 })).toEqual([at('19:00'), at('20:00'), at('21:00'), at('22:00'), at('23:00')]);
    expect(times({ wine: 1 })).toEqual([at('23:00')]);
  });
});
