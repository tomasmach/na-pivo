jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);

let uuidSeq = 0;
jest.mock('@/data/account', () => ({ generateUuidV4: jest.fn(() => `uuid-${++uuidSeq}`) }));

const updateQueuedDrinkPlaceTime = jest.fn(async (_id: string, _change: unknown) => 'missing');
jest.mock('@/data/drinksQueue', () => ({
  enqueueDrink: jest.fn(),
  flushDrinksQueue: jest.fn(),
  removeQueuedDrink: jest.fn(),
  updateQueuedDrinkBeerName: jest.fn(),
  updateQueuedDrinkPlaceTime: (id: string, change: unknown) => updateQueuedDrinkPlaceTime(id, change),
}));
const enqueueDrinkUpdate = jest.fn(async (_entry: unknown) => undefined);
jest.mock('@/data/updateDrinksQueue', () => ({ enqueueDrinkUpdate: (entry: unknown) => enqueueDrinkUpdate(entry), removeQueuedDrinkUpdate: jest.fn() }));
jest.mock('@/data/deleteDrinksQueue', () => ({ enqueueDelete: jest.fn(), flushDeleteDrinksQueue: jest.fn() }));
jest.mock('@/data/drinksHistorySync', () => ({ buildHistoricalDrinkEntry: jest.fn() }));
jest.mock('@/stores/accountStore', () => ({ useAccountStore: { getState: () => ({ forgetDiaryDrink: jest.fn() }) } }));
const syncVisit = jest.fn();
const deleteVisitByClientId = jest.fn();
jest.mock('@/data/visitsSync', () => ({ syncVisit: (...args: unknown[]) => syncVisit(...args), deleteVisitByClientId: (id: string) => deleteVisitByClientId(id) }));

import { geohash8 } from '@/data/geohash';
import { moveSessionDrink } from '@/myBeers/drinkEdits';
import { useTallyStore, type TallySession } from '@/stores/tallyStore';

const at = (h: number, m = 0) => new Date(2026, 11, 8, h, m).toISOString();
const LOKAL = { id: 'mapy:1', name: 'Lokál', lat: 50.09, lng: 14.43, city: 'Praha' };
const tygr: TallySession = {
  clientId: 'tygr',
  pubKey: geohash8(50.0855, 14.4195),
  pubName: 'U Tygra',
  startedAt: at(19),
  drinks: [{ id: 'a', beerName: 'Pilsner Urquell', at: at(19), syncStatus: 'sent' }],
  archivedReason: 'manual',
};
const flush = () => new Promise((resolve) => setImmediate(resolve));

beforeEach(() => {
  jest.clearAllMocks();
  useTallyStore.setState({ current: null, history: [tygr] });
});

it('a delivered drink moves locally, the left pub loses its visit and the server gets one PATCH', async () => {
  expect(moveSessionDrink(tygr.startedAt, 'a', { at: at(18, 30), pub: LOKAL })).toBe(true);
  await flush();

  const [lokal] = useTallyStore.getState().history;
  expect(lokal).toMatchObject({ pubName: 'Lokál', pubKey: geohash8(50.09, 14.43), pubExternalId: 'mapy:1' });
  expect(deleteVisitByClientId).toHaveBeenCalledWith('tygr');
  expect(syncVisit).toHaveBeenCalledWith(lokal, expect.any(String));
  expect(enqueueDrinkUpdate).toHaveBeenCalledTimes(1);
  expect(enqueueDrinkUpdate).toHaveBeenCalledWith({ client_id: 'a', drank_at: at(18, 30), name: 'Lokál', lat: 50.09, lng: 14.43, city: 'Praha', external_id: 'mapy:1' });
});

it('a drink still queued for its first POST is rewritten there and still gets the PATCH, in case the POST already landed', async () => {
  updateQueuedDrinkPlaceTime.mockResolvedValueOnce('queued');
  moveSessionDrink(tygr.startedAt, 'a', { at: at(18, 30), pub: LOKAL });
  await flush();

  expect(updateQueuedDrinkPlaceTime).toHaveBeenCalledWith('a', { drankAt: at(18, 30), pub: { name: 'Lokál', lat: 50.09, lng: 14.43, city: 'Praha', externalId: 'mapy:1' } });
  expect(enqueueDrinkUpdate).toHaveBeenCalledWith(expect.objectContaining({ client_id: 'a', drank_at: at(18, 30), name: 'Lokál' }));
});

it('picks the evening that holds the beer when two evenings start at the same time', async () => {
  const lokal: TallySession = { ...tygr, clientId: 'lokal', pubKey: geohash8(50.09, 14.43), pubName: 'Lokál', drinks: [{ id: 'b', beerName: 'Kozel', at: at(19), syncStatus: 'sent' }] };
  useTallyStore.setState({ history: [lokal, tygr] });

  moveSessionDrink(tygr.startedAt, 'a', { at: at(20) });
  await flush();

  expect(useTallyStore.getState().history.find((s) => s.clientId === 'tygr')?.drinks.map((d) => d.at)).toEqual([at(20)]);
  expect(useTallyStore.getState().history.find((s) => s.clientId === 'lokal')?.drinks.map((d) => d.id)).toEqual(['b']);
  expect(enqueueDrinkUpdate).toHaveBeenCalledWith({ client_id: 'a', drank_at: at(20) });
});

it('a new time alone keeps the pub and sends only the time', async () => {
  moveSessionDrink(tygr.startedAt, 'a', { at: at(20) });
  await flush();

  expect(useTallyStore.getState().history.map((s) => s.clientId)).toEqual(['tygr']);
  expect(deleteVisitByClientId).not.toHaveBeenCalled();
  expect(enqueueDrinkUpdate).toHaveBeenCalledWith({ client_id: 'a', drank_at: at(20) });
});

it('a pub rebuilt from an old evening sends no made-up external id', async () => {
  moveSessionDrink(tygr.startedAt, 'a', { at: at(19), pub: { id: 'tally:u2fkbn7x', name: 'Lokál', lat: 50.09, lng: 14.43 } });
  await flush();

  expect(enqueueDrinkUpdate).toHaveBeenCalledWith(expect.objectContaining({ external_id: null }));
  expect(useTallyStore.getState().history[0].pubExternalId).toBeUndefined();
});
