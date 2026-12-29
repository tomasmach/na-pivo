import { fetchLiveFriends, fetchPartaBadge } from '../friendsClient';

jest.mock('../account', () => ({ ensureAccount: jest.fn(async () => ({ token: 'test-token' })) }));
jest.mock('../friendsSnapshot', () => ({ snapshotGeneration: () => 0, saveFriendsDashboardSnapshot: jest.fn() }));
jest.mock('../backendConfig', () => ({ getBackendEndpoint: (path: string) => `http://localhost${path}` }));
jest.mock('../telemetryClient', () => ({ trackApiFailure: jest.fn() }));

const activity = {
  id: 'a1',
  account: { id: 'k', nickname: 'klara', display_name: 'Klára', avatar_url: null, is_public: true },
  name: 'U Tygra',
  started_at: '2026-12-24T18:00:00Z',
  expires_at: '2026-12-24T22:00:00Z',
};

function answer(status: number, body: unknown): jest.Mock {
  const fetchMock = jest.fn(async () => ({
    ok: status === 200,
    status,
    headers: { get: () => null },
    text: async () => JSON.stringify(body),
  }));
  global.fetch = fetchMock as unknown as typeof fetch;
  return fetchMock;
}

const originalFetch = global.fetch;
afterEach(() => {
  global.fetch = originalFetch;
});

it('asks for the map view and tells nobody at a pub from no answer', async () => {
  const fetchMock = answer(200, { active_friends: [activity] });
  expect((await fetchLiveFriends())?.map((row) => row.id)).toEqual(['a1']);
  expect(fetchMock.mock.calls[0][0]).toBe('http://localhost/v1/friends/live?view=map');

  answer(200, { active_friends: [] });
  expect(await fetchLiveFriends()).toEqual([]);
  answer(500, {});
  expect(await fetchLiveFriends()).toBeNull();
});

it('lights the badge when only I am at a pub', async () => {
  const fetchMock = answer(200, {
    active_friends: [],
    my_active_activity: activity,
    incoming_count: 2,
    unread_count: 1,
    unread_messages: 3,
  });
  expect(await fetchPartaBadge()).toEqual({ incomingCount: 2, unreadCount: 1, unreadMessages: 3, liveNow: true });
  expect(fetchMock.mock.calls[0][0]).toBe('http://localhost/v1/friends/live?view=badge');

  answer(500, {});
  expect(await fetchPartaBadge()).toBeNull();
});
