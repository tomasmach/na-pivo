jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('../backendConfig', () => ({
  getBackendEndpoint: (path: string) => `https://api.example.test${path}`,
}));
jest.mock('../account', () => ({
  ensureAccount: jest.fn(async () => ({ token: 't', authenticated: false })),
  clearCachedAnonymousAccount: jest.fn(async () => false),
}));

import { geohash8 } from '../geohash';
import {
  clearLocalVisitedMarks,
  flushVisitedMarksQueue,
  installVisitedMarksSync,
  restoreVisitedMarks,
} from '../visitedMarksSync';
import { useVisitedMarksStore } from '@/stores/visitedMarksStore';

const TYGR = { name: 'U Zlatého tygra', lat: 50.0876, lng: 14.4211, city: 'Praha', externalId: 'mapy:1' };
const KEY = geohash8(TYGR.lat, TYGR.lng);
const settle = () => new Promise((resolve) => setTimeout(resolve, 20));

let online = true;
let server: { visited: unknown[]; removed: unknown[] };
let sent: Record<string, unknown>[];
let uninstall: () => void;

beforeEach(async () => {
  online = true;
  server = { visited: [], removed: [] };
  sent = [];
  global.fetch = jest.fn(async (_url: string, init: { method: string; body?: string }) => {
    if (!online) throw new Error('offline');
    if (init.method === 'PUT') sent.push(JSON.parse(init.body as string));
    return { ok: true, status: 200, json: async () => server };
  }) as unknown as typeof fetch;
  uninstall = installVisitedMarksSync();
  await settle();
});

afterEach(async () => {
  uninstall();
  clearLocalVisitedMarks();
  online = true;
  await flushVisitedMarksQueue();
});

it('sends a tick made offline once the phone is back online', async () => {
  online = false;
  useVisitedMarksStore.getState().addMark(TYGR);
  await settle();
  expect(useVisitedMarksStore.getState().marks[KEY]).toMatchObject(TYGR);
  expect(sent).toEqual([]);

  online = true;
  await flushVisitedMarksQueue();
  expect(sent).toEqual([expect.objectContaining({ visited: true, city: 'Praha', external_id: 'mapy:1' })]);
});

it('sends a removal when the tick is taken back', async () => {
  useVisitedMarksStore.getState().addMark(TYGR);
  await settle();
  useVisitedMarksStore.getState().removeMark(KEY);
  await settle();
  expect(sent.map((body) => body.visited)).toEqual([true, false]);
});

it('restores ticks with their city on a new phone', async () => {
  server.visited = [
    { cache_key: KEY, name: TYGR.name, lat: TYGR.lat, lng: TYGR.lng, city: 'Praha', external_id: 'mapy:1', updated_at: '2026-06-12T17:45:00Z' },
  ];
  await expect(restoreVisitedMarks()).resolves.toBe(true);
  expect(useVisitedMarksStore.getState().marks[KEY]).toMatchObject(TYGR);
  expect(sent).toEqual([]);
});

it('forgets ticks at an account boundary without removing them on the server', async () => {
  useVisitedMarksStore.getState().addMark(TYGR);
  await settle();
  sent = [];
  clearLocalVisitedMarks();
  await settle();
  expect(useVisitedMarksStore.getState().marks).toEqual({});
  expect(sent).toEqual([]);
});
