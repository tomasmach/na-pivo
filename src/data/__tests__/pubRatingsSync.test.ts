jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);

const fetchRatings = jest.fn();
jest.mock('../pubRatingsClient', () => ({
  fetchRatings: (...args: unknown[]) => fetchRatings(...(args as [])),
}));

const enqueueRatingOp: jest.Mock = jest.fn((_item?: unknown) => Promise.resolve(undefined));
const flushPubRatingsQueue: jest.Mock = jest.fn(() => Promise.resolve(undefined));
const getQueuedRatingPubKeys: jest.Mock = jest.fn(async () => new Set<string>());
jest.mock('../pubRatingsQueue', () => ({
  enqueueRatingOp: (...args: unknown[]) => enqueueRatingOp(...(args as [])),
  flushPubRatingsQueue: () => flushPubRatingsQueue(),
  getQueuedRatingPubKeys: () => getQueuedRatingPubKeys(),
}));

import { clearLocalPubRatings, restorePubRatings, savePubRating } from '../pubRatingsSync';
import { beginTourAccountChange, endTourAccountChange } from '../toursBoundary';
import { usePubRatingsStore } from '@/stores/pubRatingsStore';
import { useTallyStore } from '@/stores/tallyStore';

const PUB = 'aaaaaaaa';
const OTHER = 'bbbbbbbb';

function wire(over: Record<string, unknown> = {}) {
  return {
    cache_key: PUB,
    name: 'U Testu',
    lat: 50.08,
    lng: 14.42,
    external_id: null,
    verdict: 'like',
    tag: null,
    note: null,
    updated_at: '2026-06-14T12:00:00.000Z',
    ...over,
  };
}

beforeEach(() => {
  jest.clearAllMocks();
  getQueuedRatingPubKeys.mockResolvedValue(new Set<string>());
  usePubRatingsStore.setState({ ratings: {} });
  useTallyStore.setState({ current: null, history: [] });
});

describe('restorePubRatings — pull + merge (LWW)', () => {
  it('merges a server rating into an empty local store', async () => {
    fetchRatings.mockResolvedValue({ ratings: [wire()], removed: [] });
    await restorePubRatings();
    expect(usePubRatingsStore.getState().ratings[PUB]?.verdict).toBe('like');
    expect(flushPubRatingsQueue).toHaveBeenCalled();
  });

  it('does not send a pulled rating back out', async () => {
    fetchRatings.mockResolvedValue({ ratings: [wire()], removed: [] });
    await restorePubRatings();
    expect(enqueueRatingOp).not.toHaveBeenCalled();
  });

  it('takes the server copy on a tie in time when it differs, so stars a released app hid come back', async () => {
    usePubRatingsStore.setState({ ratings: { [PUB]: { verdict: 'like', updatedAt: '2026-06-14T12:00:00.000Z' } } });
    fetchRatings.mockResolvedValue({ ratings: [wire({ stars: 4, tags: ['noisy'] })], removed: [] });
    await restorePubRatings();
    expect(usePubRatingsStore.getState().ratings[PUB]).toEqual(expect.objectContaining({ verdict: 'like', stars: 4, tags: ['noisy'] }));
    expect(enqueueRatingOp).not.toHaveBeenCalled();
  });

  it('pushes a newer released-app thumb without touching stars it never knew', async () => {
    usePubRatingsStore.setState({ ratings: { [PUB]: { verdict: 'dislike', updatedAt: '2026-06-14T18:00:00.000Z' } } });
    fetchRatings.mockResolvedValue({ ratings: [wire({ stars: 4 })], removed: [] });
    await restorePubRatings();
    const payload = (enqueueRatingOp.mock.calls[0][0] as { payload: Record<string, unknown> }).payload;
    expect(payload.verdict).toBe('dislike');
    expect('stars' in payload || 'tags' in payload).toBe(false);
  });

  it('does not replace an edit still waiting in the queue', async () => {
    usePubRatingsStore.setState({ ratings: { [PUB]: { verdict: 'like', updatedAt: '2026-06-14T18:00:00.000Z' } } });
    getQueuedRatingPubKeys.mockResolvedValue(new Set([PUB]));
    fetchRatings.mockResolvedValue({ ratings: [wire({ stars: 4 })], removed: [] });
    await restorePubRatings();
    expect(enqueueRatingOp).not.toHaveBeenCalled();
    expect(usePubRatingsStore.getState().ratings[PUB]?.stars).toBeUndefined();
  });

  it('takes a newer server copy once the queued edit went out before the GET', async () => {
    usePubRatingsStore.setState({ ratings: { [PUB]: { verdict: 'like', updatedAt: '2026-06-14T10:00:00.000Z' } } });
    flushPubRatingsQueue.mockImplementationOnce(async () => {
      getQueuedRatingPubKeys.mockResolvedValue(new Set<string>());
    });
    getQueuedRatingPubKeys.mockResolvedValue(new Set([PUB]));
    fetchRatings.mockResolvedValue({ ratings: [wire({ verdict: null, stars: 5, updated_at: '2026-06-14T12:00:00.000Z' })], removed: [] });
    await restorePubRatings();
    expect(usePubRatingsStore.getState().ratings[PUB]?.stars).toBe(5);
  });

  it('keeps out a rating made and deleted while the GET was out', async () => {
    let answer: (value: unknown) => void = () => undefined;
    fetchRatings.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const pull = restorePubRatings();
    await new Promise((resolve) => setImmediate(resolve));
    savePubRating(PUB, { stars: 4 });
    savePubRating(PUB, { stars: undefined, tags: undefined, note: undefined });
    answer({ ratings: [wire({ verdict: null, stars: 4 })], removed: [] });
    await pull;
    expect(usePubRatingsStore.getState().ratings[PUB]).toBeUndefined();
  });

  it('keeps a rating saved while the pull was out', async () => {
    let answer: (value: unknown) => void = () => undefined;
    fetchRatings.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    usePubRatingsStore.setState({ ratings: { [PUB]: { stars: 4, updatedAt: '2026-06-14T10:00:00.000Z' } } });
    const pull = restorePubRatings();
    await new Promise((resolve) => setImmediate(resolve));
    savePubRating(PUB, { stars: undefined, tags: undefined, note: undefined });
    answer({ ratings: [wire({ verdict: null, stars: 4, updated_at: '2026-06-14T10:00:00.000Z' })], removed: [] });
    await pull;
    expect(usePubRatingsStore.getState().ratings[PUB]).toBeUndefined();
  });

  it('pushes a local rating the server is missing', async () => {
    usePubRatingsStore.setState({
      ratings: { [OTHER]: { verdict: 'dislike', updatedAt: '2026-06-14T11:00:00.000Z' } },
    });
    fetchRatings.mockResolvedValue({ ratings: [wire()], removed: [] }); // server only has PUB
    await restorePubRatings();
    const calls = enqueueRatingOp.mock.calls.map((c) => c[0] as unknown as { op: string; pubKey: string });
    expect(calls).toContainEqual(expect.objectContaining({ op: 'upsert', pubKey: OTHER }));
  });

  it('pushes the local copy when it is newer than the server copy', async () => {
    usePubRatingsStore.setState({
      ratings: { [PUB]: { verdict: 'dislike', updatedAt: '2026-06-14T18:00:00.000Z' } },
    });
    fetchRatings.mockResolvedValue({ ratings: [wire({ updated_at: '2026-06-14T12:00:00.000Z' })], removed: [] });
    await restorePubRatings();
    // Local stays (newer) and is pushed up.
    expect(usePubRatingsStore.getState().ratings[PUB]?.verdict).toBe('dislike');
    const calls = enqueueRatingOp.mock.calls.map((c) => c[0] as unknown as { op: string; pubKey: string });
    expect(calls).toContainEqual(expect.objectContaining({ op: 'upsert', pubKey: PUB }));
  });

  it('lets a strictly-newer server copy overwrite local', async () => {
    usePubRatingsStore.setState({
      ratings: { [PUB]: { verdict: 'dislike', updatedAt: '2026-06-14T08:00:00.000Z' } },
    });
    fetchRatings.mockResolvedValue({ ratings: [wire({ verdict: 'like', updated_at: '2026-06-14T12:00:00.000Z' })], removed: [] });
    await restorePubRatings();
    expect(usePubRatingsStore.getState().ratings[PUB]?.verdict).toBe('like');
  });

  it('flushes the queue even when the fetch fails (returns null)', async () => {
    fetchRatings.mockResolvedValue(null);
    await restorePubRatings();
    expect(flushPubRatingsQueue).toHaveBeenCalled();
    expect(enqueueRatingOp).not.toHaveBeenCalled();
  });

  it('drops a rating another device removed and does not push it back', async () => {
    usePubRatingsStore.setState({
      ratings: { [PUB]: { verdict: 'like', updatedAt: '2026-06-14T12:00:00.000Z' } },
    });
    fetchRatings.mockResolvedValue({
      ratings: [],
      removed: [{ cache_key: PUB, updated_at: '2026-06-14T12:00:00.000Z' }],
    });
    await restorePubRatings();

    expect(usePubRatingsStore.getState().ratings[PUB]).toBeUndefined();
    expect(enqueueRatingOp).not.toHaveBeenCalled();
  });

  it('keeps and pushes a local rating made after the removal', async () => {
    usePubRatingsStore.setState({
      ratings: { [PUB]: { verdict: 'like', updatedAt: '2026-06-14T13:00:00.000Z' } },
    });
    fetchRatings.mockResolvedValue({
      ratings: [],
      removed: [{ cache_key: PUB, updated_at: '2026-06-14T12:00:00.000Z' }],
    });

    await restorePubRatings();

    expect(usePubRatingsStore.getState().ratings[PUB]?.verdict).toBe('like');
    expect(enqueueRatingOp).toHaveBeenCalledWith(
      expect.objectContaining({ op: 'upsert', pubKey: PUB }),
    );
  });

  it('drops a pull that straddles an account change', async () => {
    let answer: (value: unknown) => void = () => undefined;
    fetchRatings.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const pull = restorePubRatings();
    await new Promise((resolve) => setImmediate(resolve));
    beginTourAccountChange();
    clearLocalPubRatings();
    endTourAccountChange();
    answer({ ratings: [wire({ stars: 5, note: 'tajné' })], removed: [] });
    await expect(pull).resolves.toBe(false);
    expect(usePubRatingsStore.getState().ratings).toEqual({});
    expect(enqueueRatingOp).not.toHaveBeenCalled();
  });

  it('does not pull while an account change is under way', async () => {
    beginTourAccountChange();
    try {
      await expect(restorePubRatings()).resolves.toBe(false);
      expect(fetchRatings).not.toHaveBeenCalled();
    } finally {
      endTourAccountChange();
    }
  });

  it('restores stars, known tags and the pub name from the server', async () => {
    fetchRatings.mockResolvedValue({ ratings: [wire({ verdict: null, stars: 4, tags: ['well_poured', 'bogus'] })], removed: [] });
    await restorePubRatings();
    expect(usePubRatingsStore.getState().ratings[PUB]).toEqual(
      expect.objectContaining({ stars: 4, tags: ['well_poured'], name: 'U Testu' }),
    );
  });

  it('does not hydrate server ratings with a pending local delete tombstone', async () => {
    getQueuedRatingPubKeys.mockResolvedValue(new Set([PUB]));
    fetchRatings.mockResolvedValue({ ratings: [wire()], removed: [] });
    await restorePubRatings();
    expect(usePubRatingsStore.getState().ratings[PUB]).toBeUndefined();
    expect(enqueueRatingOp).not.toHaveBeenCalled();
  });
});

describe('savePubRating', () => {
  it('queues the saved stars, tags and name', () => {
    savePubRating(PUB, { stars: 5, tags: ['seating'], name: 'U Testu' });
    expect(enqueueRatingOp).toHaveBeenCalledWith(
      expect.objectContaining({ op: 'upsert', pubKey: PUB, payload: expect.objectContaining({ name: 'U Testu', stars: 5, tags: ['seating'], verdict: null }) }),
    );
  });

  it('sends cleared stars when the user removes them and a thumb stays', () => {
    usePubRatingsStore.getState().setRating(PUB, { verdict: 'like', stars: 4 });
    savePubRating(PUB, { stars: undefined, tags: undefined, note: undefined });
    expect(enqueueRatingOp).toHaveBeenCalledWith(
      expect.objectContaining({ op: 'upsert', payload: expect.objectContaining({ verdict: 'like', stars: null, tags: [] }) }),
    );
  });

  it('queues a timestamped delete when nothing is left', () => {
    usePubRatingsStore.getState().setRating(PUB, { stars: 4 });
    savePubRating(PUB, { stars: undefined, tags: undefined, note: undefined });
    expect(enqueueRatingOp).toHaveBeenCalledWith(
      expect.objectContaining({
        op: 'delete',
        pubKey: PUB,
        payload: expect.objectContaining({ verdict: null, tag: null, note: null, stars: null, tags: [], updated_at: expect.any(String) }),
      }),
    );
  });

  it('sends nothing for an account-boundary wipe', () => {
    usePubRatingsStore.getState().setRating(PUB, { stars: 4 });
    clearLocalPubRatings();
    expect(enqueueRatingOp).not.toHaveBeenCalled();
  });
});
