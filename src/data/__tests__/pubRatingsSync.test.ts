jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);

const fetchRatings = jest.fn();
jest.mock('../pubRatingsClient', () => ({
  fetchRatings: (...args: unknown[]) => fetchRatings(...(args as [])),
}));

const enqueueRatingOp: jest.Mock = jest.fn((_item?: unknown) => Promise.resolve(undefined));
const flushPubRatingsQueue: jest.Mock = jest.fn(() => Promise.resolve(undefined));
const getQueuedRatingDeletePubKeys: jest.Mock = jest.fn(async () => new Set<string>());
jest.mock('../pubRatingsQueue', () => ({
  enqueueRatingOp: (...args: unknown[]) => enqueueRatingOp(...(args as [])),
  flushPubRatingsQueue: () => flushPubRatingsQueue(),
  getQueuedRatingDeletePubKeys: () => getQueuedRatingDeletePubKeys(),
}));

import { clearLocalPubRatings, restorePubRatings, installPubRatingsSync, runWithoutPubRatingsSync } from '../pubRatingsSync';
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
  getQueuedRatingDeletePubKeys.mockResolvedValue(new Set<string>());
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

  it('does NOT echo a pulled rating back out as an upsert (suppress flag)', async () => {
    fetchRatings.mockResolvedValue({ ratings: [wire()], removed: [] });
    // Install the push subscriber so a non-suppressed write WOULD enqueue.
    const unsub = installPubRatingsSync();
    await restorePubRatings();
    // The only thing pulled was the server copy; nothing local is newer, so no
    // upsert should have been enqueued.
    expect(enqueueRatingOp).not.toHaveBeenCalled();
    unsub();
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
    const unsub = installPubRatingsSync();

    await restorePubRatings();

    expect(usePubRatingsStore.getState().ratings[PUB]).toBeUndefined();
    expect(enqueueRatingOp).not.toHaveBeenCalled();
    unsub();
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

  it('drops a pull that lands after an account boundary', async () => {
    let answer: (value: unknown) => void = () => undefined;
    fetchRatings.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const pull = restorePubRatings();
    await new Promise((resolve) => setImmediate(resolve));
    clearLocalPubRatings();
    answer({ ratings: [wire({ stars: 5, note: 'tajné' })], removed: [] });
    await expect(pull).resolves.toBe(false);
    expect(usePubRatingsStore.getState().ratings).toEqual({});
    expect(enqueueRatingOp).not.toHaveBeenCalled();
  });

  it('restores stars, known tags and the pub name from the server', async () => {
    fetchRatings.mockResolvedValue({ ratings: [wire({ verdict: null, stars: 4, tags: ['well_poured', 'bogus'] })], removed: [] });
    await restorePubRatings();
    expect(usePubRatingsStore.getState().ratings[PUB]).toEqual(
      expect.objectContaining({ stars: 4, tags: ['well_poured'], name: 'U Testu' }),
    );
  });

  it('does not hydrate server ratings with a pending local delete tombstone', async () => {
    getQueuedRatingDeletePubKeys.mockResolvedValue(new Set([PUB]));
    fetchRatings.mockResolvedValue({ ratings: [wire()], removed: [] });
    await restorePubRatings();
    expect(usePubRatingsStore.getState().ratings[PUB]).toBeUndefined();
    expect(enqueueRatingOp).not.toHaveBeenCalled();
  });
});

describe('installPubRatingsSync — push subscribe-diff', () => {
  it('enqueues an upsert when a rating is added locally', () => {
    const unsub = installPubRatingsSync();
    usePubRatingsStore.getState().setRating(PUB, { verdict: 'like' });
    expect(enqueueRatingOp).toHaveBeenCalledWith(
      expect.objectContaining({ op: 'upsert', pubKey: PUB }),
    );
    unsub();
  });

  it('sends stars, tags and the rated name with an upsert', () => {
    const unsub = installPubRatingsSync();
    usePubRatingsStore.getState().setRating(PUB, { stars: 5, tags: ['seating'], name: 'U Testu' });
    expect(enqueueRatingOp).toHaveBeenCalledWith(
      expect.objectContaining({ op: 'upsert', payload: expect.objectContaining({ name: 'U Testu', stars: 5, tags: ['seating'], verdict: null }) }),
    );
    unsub();
  });

  it('enqueues a delete when a rating is cleared locally', () => {
    usePubRatingsStore.getState().setRating(PUB, { verdict: 'like' });
    const unsub = installPubRatingsSync();
    usePubRatingsStore.getState().clearRating(PUB);
    expect(enqueueRatingOp).toHaveBeenCalledWith(
      expect.objectContaining({
        op: 'delete',
        pubKey: PUB,
        payload: expect.objectContaining({
          verdict: null,
          tag: null,
          note: null,
          stars: null,
          tags: [],
          updated_at: expect.any(String),
        }),
      }),
    );
    unsub();
  });

  it('does not enqueue deletes for an account-boundary local wipe', () => {
    usePubRatingsStore.getState().setRating(PUB, { verdict: 'like' });
    const unsub = installPubRatingsSync();

    runWithoutPubRatingsSync(() => {
      usePubRatingsStore.setState({ ratings: {} });
    });

    expect(enqueueRatingOp).not.toHaveBeenCalled();
    unsub();
  });
});
