import AsyncStorage from '@react-native-async-storage/async-storage';

import * as beerPhotosClient from '../beerPhotosClient';
import { clearLocalPrivateAccountData } from '../privateAccountData';
import { pulledRecently, trackForegroundPull } from '../foregroundPulls';
import { loadBeerPhotos, useBeerPhotosStore } from '@/stores/beerPhotosStore';
import { useBeerWatchStore } from '@/stores/beerWatchStore';
import { useCommunityStore } from '@/stores/communityStore';
import { useHomeEveningStore } from '@/stores/homeEveningStore';
import { usePubAmenitiesStore } from '@/stores/pubAmenitiesStore';
import { usePubRatingsStore } from '@/stores/pubRatingsStore';
import { usePubStore } from '@/stores/pubStore';
import { useTallyStore, type TallySession } from '@/stores/tallyStore';
import { useSettingsStore } from '@/stores/settingsStore';
import { usePartaStore } from '@/newlook/screens/parta/partaStore';
import { useTalkStore } from '@/newlook/screens/parta/talkStore';
import { usePartaSignalStore } from '@/stores/partaSignalStore';

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);

jest.mock('expo-secure-store', () => ({
  getItemAsync: jest.fn(async () => null),
  setItemAsync: jest.fn(async () => undefined),
  deleteItemAsync: jest.fn(async () => undefined),
}));

jest.mock('../telemetryClient', () => ({
  setTelemetrySession: jest.fn(),
  trackApiFailure: jest.fn(),
  trackClientEvent: jest.fn(async () => undefined),
}));

const PRIVATE_KEYS = [
  'na-pivo-tally',
  'na-pivo-diary-copy-v1',
  'na-pivo-pub-ratings',
  'na-pivo-pub-amenities',
  'na-pivo-visits-seeded',
  'na-pivo-drinks-history-seeded-v1',
  'na-pivo-drinks-history-progress-v1',
  'na-pivo-drinks-queue',
  'na-pivo-delete-drinks-queue',
  'na-pivo-update-drinks-queue',
  'na-pivo-beer-checkins-queue',
  'na-pivo-feedback-queue',
  'na-pivo-added-pubs-queue',
  'na-pivo-community-queue',
  'na-pivo-pub-name-corrections-queue',
  'na-pivo-pub-report-queue',
  'na-pivo-visits-queue',
  'na-pivo-pub-ratings-queue',
  'na-pivo-pub-amenities-queue',
  'na-pivo-community',
  'na-pivo-pub',
  'na-pivo-beer-watch-location-v1',
];

function session(overrides: Partial<TallySession> = {}): TallySession {
  return {
    clientId: 'visit-1',
    pubKey: 'u2fkbn1x',
    pubName: 'U Testu',
    startedAt: '2026-06-14T19:00:00.000Z',
    drinks: [
      {
        id: 'drink-1',
        beerName: 'Plzeň',
        priceCzk: 62,
        at: '2026-06-14T19:10:00.000Z',
      },
    ],
    ...overrides,
  };
}

beforeEach(async () => {
  jest.clearAllMocks();
  await AsyncStorage.clear();
  useTallyStore.setState({ current: null, history: [] });
  useCommunityStore.setState({ overrides: {} });
  usePubRatingsStore.setState({ ratings: {} });
  usePubAmenitiesStore.setState({ votes: {} });
  usePubStore.setState({
    revealedPub: null,
    reportedPubIds: [],
    reportedCacheKeys: [],
  });
  useSettingsStore.setState({ homePoint: null, navigationProvider: 'google' });
});

it('clears local private stores and private sync queue storage', async () => {
  useHomeEveningStore.setState({ evening: { activityId: 'plan-1', hostName: '@klara', startedAt: '2026-06-14T19:00:00.000Z' } });
  useTallyStore.setState({
    current: session(),
    history: [session({ clientId: 'visit-2' })],
    restoredAccountId: 'account-1',
  });
  usePubRatingsStore.setState({
    ratings: {
      u2fkbn1x: {
        verdict: 'like',
        note: 'Výčep drží',
        updatedAt: '2026-06-14T20:00:00.000Z',
      },
    },
  });
  usePubAmenitiesStore.setState({
    votes: {
      u2fkbn1x: {
        game_darts: { vote: 'yes', updatedAt: '2026-06-14T20:00:00.000Z' },
      },
    },
  });
  useCommunityStore.setState({
    overrides: {
      u2fkbn1x: {
        beers: [{ name: 'Plzeň', priceCzk: 62, volumeMl: 500 }],
        updatedAt: Date.now(),
      },
    },
  });
  usePubStore.setState({
    revealedPub: {
      id: 'mapy:test',
      name: 'U Testu',
      lat: 50.0812,
      lng: 14.4182,
    },
    reportedPubIds: ['mapy:test'],
    reportedCacheKeys: ['u2fkbn1x'],
  });

  useBeerWatchStore.setState({
    watches: [{ productKey: 'unetice-12', name: 'Únětická 12°', aliases: [] }],
    helped: [{ cacheKey: 'u2fkbn1x', productName: 'Únětická 12°', helpedCount: 2 }],
    radiusM: 10000,
    locationSet: true,
    loaded: true,
  });

  for (const key of PRIVATE_KEYS) {
    await AsyncStorage.setItem(key, JSON.stringify({ private: true }));
  }
  useSettingsStore.setState({
    homePoint: { lat: 50.08, lng: 14.42 },
    navigationProvider: 'mapy',
  });
  await AsyncStorage.setItem('na-pivo-settings', JSON.stringify({
    state: {
      homePoint: { lat: 50.08, lng: 14.42 },
      navigationProvider: 'mapy',
    },
    version: 1,
  }));

  await clearLocalPrivateAccountData();

  expect(useHomeEveningStore.getState().evening).toBeNull();

  expect(useTallyStore.getState().current).toBeNull();
  expect(useTallyStore.getState().history).toEqual([]);
  expect(useTallyStore.getState().restoredAccountId).toBeNull();
  expect(useCommunityStore.getState().overrides).toEqual({});
  expect(usePubRatingsStore.getState().ratings).toEqual({});
  expect(usePubAmenitiesStore.getState().votes).toEqual({});
  expect(usePubStore.getState().revealedPub).toBeNull();
  expect(usePubStore.getState().reportedPubIds).toEqual([]);
  expect(usePubStore.getState().reportedCacheKeys).toEqual([]);
  expect(useBeerWatchStore.getState()).toMatchObject({
    watches: [],
    helped: [],
    radiusM: 3000,
    locationSet: false,
    loaded: false,
  });
  expect(useSettingsStore.getState().homePoint).toBeNull();
  expect(useSettingsStore.getState().navigationProvider).toBe('mapy');

  const settings = JSON.parse(
    await AsyncStorage.getItem('na-pivo-settings') as string,
  ) as { state: { homePoint: unknown; navigationProvider: string } };
  expect(settings.state.homePoint).toBeNull();
  expect(settings.state.navigationProvider).toBe('mapy');

  for (const key of PRIVATE_KEYS) {
    expect({ key, value: await AsyncStorage.getItem(key) }).toEqual({ key, value: null });
  }
});


it('removes retired 2.0 private data and settings while retaining public caches and device choices', async () => {
  const retiredKeys = [
    'na-pivo-account-preferences-queue', 'na-pivo-party-games-queue',
    'na-pivo-party-games-queue-quarantine-v1', 'na-pivo-party-game-starts-queue',
    'na-pivo-party-game-starts-queue-quarantine-v1', 'na-pivo-party-evening-actions-queue',
    'na-pivo-party-evening-identity-v1', 'na-pivo-party-games-account-merge',
    'na-pivo-private-account-merge-v0', 'na-pivo-live-party',
    'na-pivo-party-night-records-v1', 'na-pivo-contest-results',
    'na-pivo-search-recent-v1', 'na-pivo-pending-invite-code',
    'na-pivo-beer-checkin-action-tickets', 'na-pivo-beer-photo-deletion-tombstones',
    'na-pivo-counter-telemetry', 'na-pivo-account-deletion-intent-v2',
    'na-pivo-account-deletion-intent-quarantine-v1',
    'na-pivo-account-deletion-intent-quarantine-backup-v1',
    'na-pivo-account-deletion-intent-quarantine-recovered-v1',
    'na-pivo-beer-count-reminder-state', 'na-pivo-pub-reminder-state',
    'na-pivo-pub-reminder-geofences', 'na-pivo-handled-notification-responses-v1',
    'na-pivo-night-feed-v1:old-account:night-1',
    'na-pivo-night-feed-v1:old-account:night-2',
    'nv-my-ratings:old-account',
  ];
  // Cleanup must also remove malformed data; it cannot rely on the retired schema.
  for (const key of retiredKeys) await AsyncStorage.setItem(key, '{malformed private data');
  await AsyncStorage.setItem('na-pivo-pubs-snapshot', 'public-pubs');
  useSettingsStore.setState({
    marketingEmailsEnabled: true, navigationProvider: 'mapy', hapticEnabled: false,
    bodyProfile: { sex: 'male', age: 32, heightCm: 182, weightKg: 84 },
  });
  await AsyncStorage.setItem('na-pivo-settings', JSON.stringify({ version: 1, state: {
    navigationProvider: 'mapy', hapticEnabled: false,
    homePoint: { lat: 50, lng: 14 }, marketingEmailsEnabled: true,
    bodyProfile: { sex: 'male', age: 32, heightCm: 182, weightKg: 84 },
    pendingAccountPreferences: { home_point: { lat: 50, lng: 14 } },
    pendingAccountPreferencesOwnerId: 'old-account',
  } }));

  await clearLocalPrivateAccountData();

  for (const key of retiredKeys) expect(await AsyncStorage.getItem(key)).toBeNull();
  expect(await AsyncStorage.getItem('na-pivo-pubs-snapshot')).toBe('public-pubs');
  expect(useSettingsStore.getState()).toMatchObject({
    homePoint: null, marketingEmailsEnabled: false, bodyProfile: null,
  });
  const settings = JSON.parse((await AsyncStorage.getItem('na-pivo-settings'))!);
  expect(settings.state).toMatchObject({
    homePoint: null, marketingEmailsEnabled: false, bodyProfile: null,
    pendingAccountPreferences: {}, pendingAccountPreferencesOwnerId: null,
    navigationProvider: 'mapy',
  });
});

it('forgets a settings change still waiting for the outgoing account', async () => {
  await AsyncStorage.setItem('na-pivo-account-settings-queue', JSON.stringify([{ ownerId: 'old-account', patch: { hidePubNames: true } }]));

  await clearLocalPrivateAccountData();

  expect(await AsyncStorage.getItem('na-pivo-account-settings-queue')).toBeNull();
});

it('forgets recent server pulls so a re-login restores the wiped data', async () => {
  await trackForegroundPull('ratings', async () => true, () => 'acc-1');
  expect(pulledRecently('ratings', 'acc-1')).toBe(true);

  await clearLocalPrivateAccountData();

  expect(pulledRecently('ratings', 'acc-1')).toBe(false);
});

it('drops a photo list that was still loading for the outgoing account', async () => {
  let answer!: (photos: beerPhotosClient.BeerPhoto[]) => void;
  const fetchPhotos = jest
    .spyOn(beerPhotosClient, 'fetchMyBeerPhotos')
    .mockReturnValueOnce(new Promise((resolve) => { answer = resolve; }));
  const loading = loadBeerPhotos();

  await clearLocalPrivateAccountData();
  answer([
    {
      id: 'photo-a',
      clientId: 'client-a',
      imageUrl: 'https://api.test/media/a.jpg',
      thumbUrl: 'https://api.test/media/a.thumb.webp',
      caption: 'Účet A',
      pubCacheKey: '',
      pubName: '',
      pubCity: '',
      visibility: 'private',
      takenAt: '2026-07-01T19:00:00.000Z',
      createdAt: '2026-07-01T19:00:05.000Z',
      inContest: false,
    },
  ]);
  await loading;

  expect(fetchPhotos).toHaveBeenCalledTimes(1);
  expect(useBeerPhotosStore.getState().photos).toEqual([]);
  expect((await AsyncStorage.getItem('na-pivo-beer-photos')) ?? '').not.toContain('client-a');
  fetchPhotos.mockRestore();
});

it('leaves no friends, messages or drafts for the next account to see', async () => {
  usePartaStore.setState({ plans: [{ id: 'ping' }] as never, pingIds: ['ping'], dashboard: { friends: [] } as never });
  useTalkStore.setState({ talks: { ping: {} as never }, drafts: { ping: 'rozepsané' } });
  usePartaSignalStore.getState().setUnreadMessages(2);

  await clearLocalPrivateAccountData();

  expect(usePartaStore.getState()).toMatchObject({ plans: null, pingIds: [], dashboard: null });
  expect(useTalkStore.getState()).toMatchObject({ talks: {}, drafts: {} });
  expect(usePartaSignalStore.getState().unreadMessages).toBe(0);
});
