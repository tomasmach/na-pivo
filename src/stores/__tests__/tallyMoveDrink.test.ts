jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);

let uuidSeq = 0;
jest.mock('@/data/account', () => ({ generateUuidV4: jest.fn(() => `uuid-${++uuidSeq}`) }));
jest.mock('@/data/visitsSync', () => ({ deleteVisitByClientId: jest.fn(), syncVisit: jest.fn() }));

import { useTallyStore, type TallySession } from '../tallyStore';

const at = (day: number, h: number, m = 0) => new Date(2026, 11, day, h, m).toISOString();
const drink = (id: string, when: string) => ({ id, beerName: 'Pilsner Urquell', priceCzk: 59, at: when, syncStatus: 'sent' as const });
const sitting = (clientId: string, pubKey: string, pubName: string, drinks: ReturnType<typeof drink>[], extra: Partial<TallySession> = {}): TallySession => ({
  clientId,
  pubKey,
  pubName,
  startedAt: drinks[0].at,
  drinks,
  ...extra,
});
const LOKAL = { pubKey: 'u2fkbn7x', pubName: 'Lokál', pubCity: 'Praha', pubExternalId: 'mapy:1' };

beforeEach(() => {
  uuidSeq = 0;
  useTallyStore.setState({ current: null, history: [] });
});

it('moves a drink of the live evening to another pub without closing or switching the live evening', () => {
  const live = sitting('live', 'tygr0000', 'U Tygra', [drink('a', at(9, 19)), drink('b', at(9, 20))]);
  useTallyStore.setState({ current: live });

  const moved = useTallyStore.getState().moveDrinkInSession(live.startedAt, 'a', LOKAL, at(9, 18));

  const state = useTallyStore.getState();
  expect(state.current?.clientId).toBe('live');
  expect(state.current?.archivedReason).toBeUndefined();
  expect(state.current?.drinks.map((d) => d.id)).toEqual(['b']);
  expect(state.history).toHaveLength(1);
  expect(state.history[0]).toMatchObject({ pubKey: 'u2fkbn7x', pubName: 'Lokál', pubCity: 'Praha', pubExternalId: 'mapy:1', startedAt: at(9, 18), archivedReason: 'manual' });
  expect(state.history[0].drinks).toEqual([{ ...drink('a', at(9, 18)) }]);
  expect(moved).toMatchObject({ fromClientId: 'live', from: { clientId: 'live' }, to: { pubName: 'Lokál' } });
});

it('changing only the time keeps the drink in its evening and moves the start back', () => {
  const evening = sitting('e1', 'tygr0000', 'U Tygra', [drink('a', at(8, 19)), drink('b', at(8, 20))]);
  useTallyStore.setState({ history: [evening] });

  const moved = useTallyStore.getState().moveDrinkInSession(evening.startedAt, 'b', evening, at(8, 18, 30));

  const [only] = useTallyStore.getState().history;
  expect(useTallyStore.getState().history).toHaveLength(1);
  expect(only.clientId).toBe('e1');
  expect(only.startedAt).toBe(at(8, 18, 30));
  expect(only.drinks.find((d) => d.id === 'b')?.at).toBe(at(8, 18, 30));
  expect(moved?.from).toBe(moved?.to);
});

it('joins an evening that already exists at that pub and day, and drops the emptied one', () => {
  const tygr = sitting('tygr', 'tygr0000', 'U Tygra', [drink('a', at(7, 19))]);
  const lokal = sitting('lokal', 'u2fkbn7x', 'Lokál', [drink('c', at(8, 21))]);
  useTallyStore.setState({ history: [lokal, tygr] });

  const moved = useTallyStore.getState().moveDrinkInSession(tygr.startedAt, 'a', LOKAL, at(8, 20));

  const state = useTallyStore.getState();
  expect(state.history.map((s) => s.clientId)).toEqual(['lokal']);
  expect(state.history[0].startedAt).toBe(at(8, 20));
  expect(state.history[0].drinks.map((d) => d.id)).toEqual(['c', 'a']);
  expect(moved).toMatchObject({ from: null, fromClientId: 'tygr', to: { clientId: 'lokal' } });
});

it('a drink moved to the live pub and night joins the live evening', () => {
  const live = sitting('live', 'u2fkbn7x', 'Lokál', [drink('b', at(9, 20))]);
  const earlier = sitting('tygr', 'tygr0000', 'U Tygra', [drink('a', at(9, 18)), drink('x', at(9, 18, 30))]);
  useTallyStore.setState({ current: live, history: [earlier] });

  useTallyStore.getState().moveDrinkInSession(earlier.startedAt, 'a', LOKAL, at(9, 19));

  const state = useTallyStore.getState();
  expect(state.current?.clientId).toBe('live');
  expect(state.current?.drinks.map((d) => d.id)).toEqual(['b', 'a']);
  expect(state.current?.startedAt).toBe(at(9, 19));
  expect(state.history[0].drinks.map((d) => d.id)).toEqual(['x']);
});

it('ignores a drink it cannot find', () => {
  useTallyStore.setState({ history: [sitting('e1', 'tygr0000', 'U Tygra', [drink('a', at(8, 19))])] });
  expect(useTallyStore.getState().moveDrinkInSession(at(8, 19), 'missing', LOKAL, at(8, 20))).toBeNull();
});

it('deletes and renames a moved first beer even when its new evening starts with the live one', () => {
  const live = sitting('live', 'tygr0000', 'U Tygra', [drink('a', at(9, 19)), drink('b', at(9, 20))]);
  useTallyStore.setState({ current: live });
  useTallyStore.getState().moveDrinkInSession(live.startedAt, 'a', LOKAL, at(9, 19));
  expect(useTallyStore.getState().history[0].startedAt).toBe(useTallyStore.getState().current?.startedAt);

  expect(useTallyStore.getState().updateDrinkNameInSession(at(9, 19), 'a', 'Kozel 11°')).toBe(true);
  expect(useTallyStore.getState().history[0].drinks[0].beerName).toBe('Kozel 11°');
  expect(useTallyStore.getState().removeDrinkFromSession(at(9, 19), 'a')).toMatchObject({ sessionClientId: 'uuid-1', remainingDrinks: 0 });
  expect(useTallyStore.getState().history).toEqual([]);
  expect(useTallyStore.getState().current?.drinks.map((d) => d.id)).toEqual(['b']);
});
