import AsyncStorage from '@react-native-async-storage/async-storage';

jest.mock('@react-native-async-storage/async-storage', () =>
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);

const respondToActivity = jest.fn(async () => ({ ok: true }));
const clearActivityResponse = jest.fn(async () => ({ ok: true }));
const reactToActivity = jest.fn(async () => ({ ok: true }));
const clearActivityReaction = jest.fn(async () => ({ ok: true }));
const shareFriendPubActivity = jest.fn(async () => ({ ok: true }));
const createFriendPlan = jest.fn(async () => ({ ok: true }));
const endFriendPubActivity = jest.fn(async () => ({ ok: true }));
const sendFriendRequest = jest.fn(async () => ({ ok: true }));
const cheerFriend = jest.fn(async () => ({ ok: true }));
const clearFriendCheer = jest.fn(async () => ({ ok: true }));

jest.mock('../friendsClient', () => ({
  respondToActivity: (...a: unknown[]) => respondToActivity(...(a as [])),
  clearActivityResponse: (...a: unknown[]) => clearActivityResponse(...(a as [])),
  reactToActivity: (...a: unknown[]) => reactToActivity(...(a as [])),
  clearActivityReaction: (...a: unknown[]) => clearActivityReaction(...(a as [])),
  shareFriendPubActivity: (...a: unknown[]) => shareFriendPubActivity(...(a as [])),
  createFriendPlan: (...a: unknown[]) => createFriendPlan(...(a as [])),
  endFriendPubActivity: (...a: unknown[]) => endFriendPubActivity(...(a as [])),
  sendFriendRequest: (...a: unknown[]) => sendFriendRequest(...(a as [])),
  cheerFriend: (...a: unknown[]) => cheerFriend(...(a as [])),
  clearFriendCheer: (...a: unknown[]) => clearFriendCheer(...(a as [])),
}));

const sendTalkMessage = jest.fn(async () => ({ ok: true }));
jest.mock('../partaChatClient', () => ({ sendTalkMessage: (...a: unknown[]) => sendTalkMessage(...(a as [])) }));

import {
  cancelQueuedPubBroadcasts,
  clearFriendsQueue,
  enqueueFriendOp,
  dropQueuedTourPings,
  flushFriendsQueue,
  isRetriableFriendError,
  queuedTalkMessages,
  type FriendQueueItem,
} from '../friendsQueue';
import type { Pub } from '../pubs';
import { geohash8 } from '../geohash';

const STORAGE_KEY = 'na-pivo-friends-queue';

const PUB: Pub = { id: 'mapy:pub', name: 'U Testu', lat: 50.08, lng: 14.42, city: 'Praha' };

async function readQueue(): Promise<FriendQueueItem[]> {
  const raw = await AsyncStorage.getItem(STORAGE_KEY);
  return raw ? JSON.parse(raw) : [];
}

const retry = () => ({ ok: false as const, code: 'network', detail: 'x' });
const permanent = () => ({ ok: false as const, code: 'http_400', detail: 'x' });

beforeEach(async () => {
  jest.clearAllMocks();
  respondToActivity.mockResolvedValue({ ok: true });
  clearActivityResponse.mockResolvedValue({ ok: true });
  reactToActivity.mockResolvedValue({ ok: true });
  clearActivityReaction.mockResolvedValue({ ok: true });
  shareFriendPubActivity.mockResolvedValue({ ok: true });
  createFriendPlan.mockResolvedValue({ ok: true });
  endFriendPubActivity.mockResolvedValue({ ok: true });
  sendFriendRequest.mockResolvedValue({ ok: true });
  cheerFriend.mockResolvedValue({ ok: true });
  clearFriendCheer.mockResolvedValue({ ok: true });
  await AsyncStorage.clear();
});

describe('enqueueFriendOp — composite dedup keys', () => {
  it('treats rsvp and cheer on the same activity as distinct keys', async () => {
    respondToActivity.mockResolvedValue(retry());
    reactToActivity.mockResolvedValue(retry());
    await enqueueFriendOp({ op: 'rsvp', activityId: 'a1', response: 'going' });
    await enqueueFriendOp({ op: 'cheer', activityId: 'a1' });
    expect(await readQueue()).toHaveLength(2);
  });

  it('collapses rsvp then rsvp-clear on the same activity (last write wins)', async () => {
    respondToActivity.mockResolvedValue(retry());
    clearActivityResponse.mockResolvedValue(retry());
    await enqueueFriendOp({ op: 'rsvp', activityId: 'a1', response: 'going' });
    await enqueueFriendOp({ op: 'rsvp-clear', activityId: 'a1' });
    const queue = await readQueue();
    expect(queue).toHaveLength(1);
    expect(queue[0].op).toBe('rsvp-clear');
  });

  it('lets an end supersede a not-yet-synced activity for the same clientId', async () => {
    shareFriendPubActivity.mockResolvedValue(retry());
    await enqueueFriendOp({ op: 'activity', clientId: 'c1', payload: { pub: PUB } });
    expect(shareFriendPubActivity).toHaveBeenCalledTimes(1);
    expect(await readQueue()).toHaveLength(1); // activity kept (retry)

    // end with no activityId supersedes the pending activity and drops it locally
    // (the broadcast never synced → nothing to delete).
    await enqueueFriendOp({ op: 'end', clientId: 'c1' });
    expect(endFriendPubActivity).not.toHaveBeenCalled();
    expect(shareFriendPubActivity).toHaveBeenCalledTimes(1); // NOT re-sent
    expect(await readQueue()).toEqual([]); // end dropped
  });
});

describe('Na zdraví to a friend sitting out', () => {
  it('waits offline and sends only the last tap once there is signal', async () => {
    cheerFriend.mockResolvedValue(retry());
    clearFriendCheer.mockResolvedValue(retry());
    await enqueueFriendOp({ op: 'friend-cheer', accountId: 'klara' });
    await enqueueFriendOp({ op: 'friend-cheer-clear', accountId: 'klara' });
    await enqueueFriendOp({ op: 'friend-cheer', accountId: 'klara' });
    // A cheer to a broadcast and to the person are separate actions.
    reactToActivity.mockResolvedValue(retry());
    await enqueueFriendOp({ op: 'cheer', activityId: 'klara' });
    expect(await readQueue()).toEqual([
      { op: 'friend-cheer', accountId: 'klara' },
      { op: 'cheer', activityId: 'klara' },
    ]);

    cheerFriend.mockClear();
    cheerFriend.mockResolvedValue({ ok: true });
    reactToActivity.mockResolvedValue({ ok: true });
    await flushFriendsQueue();
    expect(cheerFriend).toHaveBeenCalledTimes(1);
    expect(cheerFriend).toHaveBeenCalledWith('klara');
    expect(await readQueue()).toEqual([]);
  });

  it('drops the cheer once the friend has gone home', async () => {
    const notOut = () => ({ ok: false as const, code: 'not_out', detail: 'x' });
    cheerFriend.mockResolvedValue(notOut());
    await enqueueFriendOp({ op: 'friend-cheer', accountId: 'klara' });
    expect(await readQueue()).toEqual([]);
  });

  it('drops a stored cheer without a friend id', async () => {
    await AsyncStorage.setItem(STORAGE_KEY, JSON.stringify([{ op: 'friend-cheer' }, { op: 'friend-cheer-clear', accountId: 'petra' }]));
    clearFriendCheer.mockResolvedValue(retry());
    await flushFriendsQueue();
    expect(await readQueue()).toEqual([{ op: 'friend-cheer-clear', accountId: 'petra' }]);
  });
});

describe('flushFriendsQueue — delivery + keep/drop', () => {
  it('routes each op to its client function', async () => {
    respondToActivity.mockResolvedValue(retry());
    await enqueueFriendOp({ op: 'rsvp', activityId: 'a1', response: 'maybe' });
    expect(respondToActivity).toHaveBeenCalledWith('a1', 'maybe');

    reactToActivity.mockResolvedValue(retry());
    await enqueueFriendOp({ op: 'cheer', activityId: 'a2' });
    expect(reactToActivity).toHaveBeenCalledWith('a2', 'cheers');
  });

  it('sends a plan through createFriendPlan and a live broadcast through shareFriendPubActivity', async () => {
    createFriendPlan.mockResolvedValue(retry());
    await enqueueFriendOp({
      op: 'activity',
      clientId: 'plan1',
      payload: { pub: PUB, message: 'Držím stůl', scheduledFor: '2026-07-02T18:00:00.000Z' },
    });
    expect(createFriendPlan).toHaveBeenCalledWith(PUB, '2026-07-02T18:00:00.000Z', 'Držím stůl', 'plan1', undefined);
    expect(shareFriendPubActivity).not.toHaveBeenCalled();

    shareFriendPubActivity.mockResolvedValue(retry());
    await enqueueFriendOp({ op: 'activity', clientId: 'live1', payload: { pub: PUB, recipientIds: ['friend-a'] } });
    expect(shareFriendPubActivity).toHaveBeenCalledWith(PUB, undefined, 'live1', ['friend-a'], expect.any(String), undefined);
  });

  it('routes a request op through sendFriendRequest', async () => {
    sendFriendRequest.mockResolvedValue(retry());
    await enqueueFriendOp({ op: 'request', key: 'code-abc', inviteCode: 'code-abc' });
    expect(sendFriendRequest).toHaveBeenCalledWith({
      inviteCode: 'code-abc',
      accountId: undefined,
      nickname: undefined,
    });
  });

  it('drops an op left behind by a retired feature instead of replaying it', async () => {
    // A queue written before the manual shared-evening was removed can still be
    // sitting on disk. Its ops no longer have a delivery path, so load must skip
    // them rather than hand `deliver` an op it cannot route.
    await AsyncStorage.setItem(
      STORAGE_KEY,
      JSON.stringify([
        { op: 'party-drink', code: 'STUL24', clientId: 'drink-1', beerName: 'Plzeň', quantity: 1, sharedAt: '2026-07-19T18:10:00.000Z' },
        { op: 'rsvp', activityId: 'a1', response: 'going' },
      ]),
    );
    respondToActivity.mockResolvedValue(retry());

    await flushFriendsQueue();

    expect(await readQueue()).toEqual([{ op: 'rsvp', activityId: 'a1', response: 'going' }]);
    expect(respondToActivity).toHaveBeenCalledWith('a1', 'going');
  });

  it('drops a permanently-rejected op (4xx) but keeps a transient one', async () => {
    reactToActivity.mockResolvedValue(permanent());
    await enqueueFriendOp({ op: 'cheer', activityId: 'gone' });
    expect(await readQueue()).toEqual([]); // 400 → dropped

    respondToActivity.mockResolvedValue(retry());
    await enqueueFriendOp({ op: 'rsvp', activityId: 'a1', response: 'going' });
    expect(await readQueue()).toHaveLength(1); // network → kept
  });

  it('clears the queue once delivery succeeds after a recovery', async () => {
    respondToActivity.mockResolvedValue(retry());
    await enqueueFriendOp({ op: 'rsvp', activityId: 'a1', response: 'going' });
    expect(await readQueue()).toHaveLength(1);

    respondToActivity.mockResolvedValue({ ok: true });
    await flushFriendsQueue();
    expect(await readQueue()).toEqual([]);
  });

  it('does nothing on an empty queue and survives corrupted storage', async () => {
    await flushFriendsQueue();
    expect(respondToActivity).not.toHaveBeenCalled();
    await AsyncStorage.setItem(STORAGE_KEY, '{not json');
    await expect(flushFriendsQueue()).resolves.toBeUndefined();
  });

  it('does not deliver remaining items after clear runs during an in-flight flush', async () => {
    let resolveFirst!: (value: { ok: boolean }) => void;
    respondToActivity.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveFirst = resolve;
      }),
    );
    await AsyncStorage.setItem(
      STORAGE_KEY,
      JSON.stringify([
        { op: 'rsvp', activityId: 'a1', response: 'going' },
        { op: 'rsvp', activityId: 'a2', response: 'going' },
      ]),
    );

    const flushing = flushFriendsQueue();
    // Wait for the first delivery to be in flight.
    for (let i = 0; i < 20 && respondToActivity.mock.calls.length === 0; i += 1) {
      await Promise.resolve();
    }
    await clearFriendsQueue();
    resolveFirst({ ok: true });
    await flushing;

    expect(respondToActivity).toHaveBeenCalledTimes(1);
    expect(await readQueue()).toEqual([]);
  });
});

describe('isRetriableFriendError', () => {
  it('treats transient failures (offline/network/account/auth/5xx/429/401) as retriable', () => {
    for (const code of ['offline', 'network', 'account', 'auth', 'http_500', 'http_503', 'http_429', 'http_401']) {
      expect(isRetriableFriendError({ ok: false, code, detail: 'x' })).toBe(true);
    }
  });

  it('treats hard 4xx rejects and server machine-codes as non-retriable', () => {
    for (const code of ['http_400', 'http_403', 'http_404', 'not_friends', 'blocked', 'self_reaction', 'invite_expired']) {
      expect(isRetriableFriendError({ ok: false, code, detail: 'x' })).toBe(false);
    }
  });
});

describe('tour pings', () => {
  it('keeps the tour through an offline wait and drops only a mangled one', async () => {
    shareFriendPubActivity.mockResolvedValue(retry());
    const tour = { title: 'Pivní okruh', heading: true };
    await enqueueFriendOp({ op: 'activity', clientId: 't1', payload: { pub: PUB, message: 'Tour de pub: Pivní okruh', startedAt: '2026-09-26T18:00:00.000Z', tour } });
    const stored = await readQueue();
    // A legacy op without a tour still loads; one with a broken tour does not.
    await AsyncStorage.setItem(STORAGE_KEY, JSON.stringify([...stored,
      { op: 'activity', clientId: 'old', payload: { pub: PUB } },
      { op: 'activity', clientId: 'bad', payload: { pub: PUB, tour: { title: 7 } } }]));
    shareFriendPubActivity.mockClear();
    shareFriendPubActivity.mockResolvedValue({ ok: true });
    await flushFriendsQueue();
    expect(shareFriendPubActivity).toHaveBeenCalledWith(PUB, 'Tour de pub: Pivní okruh', 't1', undefined, '2026-09-26T18:00:00.000Z', tour);
    expect(shareFriendPubActivity).toHaveBeenCalledWith(PUB, undefined, 'old', undefined, undefined, undefined);
    expect(shareFriendPubActivity).toHaveBeenCalledTimes(2);
    expect(await readQueue()).toEqual([]);
  });
});


it('drops only waiting tour pings when a newer one takes over', async () => {
  shareFriendPubActivity.mockResolvedValue(retry());
  await enqueueFriendOp({ op: 'activity', clientId: 'tour-old', payload: { pub: PUB, tour: { title: 'Okruh', heading: false } } });
  await enqueueFriendOp({ op: 'activity', clientId: 'counter', payload: { pub: PUB } });
  await dropQueuedTourPings();
  expect((await readQueue()).map((item) => (item as { clientId: string }).clientId)).toEqual(['counter']);
});

it('skips a tour ping taken out while the flush was on its way', async () => {
  let release: () => void = () => undefined;
  // The first op hangs on the network, so the flush is still on its way when a newer tour ping takes over.
  respondToActivity.mockImplementationOnce(() => new Promise((resolve) => { release = () => resolve({ ok: true }); }));
  await AsyncStorage.setItem(STORAGE_KEY, JSON.stringify([
    { op: 'rsvp', activityId: 'a1', response: 'going' },
    { op: 'activity', clientId: 'tour-old', payload: { pub: PUB, tour: { title: 'Okruh', heading: false } } },
  ]));
  const flushing = flushFriendsQueue();
  await dropQueuedTourPings();
  release();
  await flushing;
  expect(shareFriendPubActivity).not.toHaveBeenCalled();
});

describe('Dopito with a ping still waiting for signal', () => {
  const pubKey = geohash8(PUB.lat, PUB.lng);
  const pingedAt = '2026-11-14T20:40:35.000Z';
  const dopitoAt = '2026-11-14T20:40:44.000Z';

  it('takes the ping out and says how many pings it will not send', async () => {
    shareFriendPubActivity.mockResolvedValue(retry());
    await enqueueFriendOp({ op: 'activity', clientId: 'ping', payload: { pub: PUB, message: '', startedAt: pingedAt } });
    expect(await readQueue()).toHaveLength(1);

    expect(await cancelQueuedPubBroadcasts(pubKey, dopitoAt)).toBe(1);
    expect(await cancelQueuedPubBroadcasts(pubKey, dopitoAt)).toBe(0);

    shareFriendPubActivity.mockClear();
    shareFriendPubActivity.mockResolvedValue({ ok: true });
    await flushFriendsQueue();
    expect(shareFriendPubActivity).not.toHaveBeenCalled();
  });

  it('counts a ping stored by the version already on phones, without its send time', async () => {
    await AsyncStorage.setItem(STORAGE_KEY, JSON.stringify([{ op: 'activity', clientId: 'old', payload: { pub: PUB, message: '' } }]));
    expect(await cancelQueuedPubBroadcasts(pubKey, dopitoAt)).toBe(1);
    expect(await readQueue()).toEqual([]);
  });

  it('keeps and later sends once what Dopito does not touch: a cheer, a later invitation, a ping from another pub', async () => {
    cheerFriend.mockResolvedValue(retry());
    createFriendPlan.mockResolvedValue(retry());
    shareFriendPubActivity.mockResolvedValue(retry());
    const otherPub: Pub = { ...PUB, id: 'mapy:other', name: 'U Jinud', lat: 50.1, lng: 14.5 };
    await enqueueFriendOp({ op: 'friend-cheer', accountId: 'klara' });
    await enqueueFriendOp({ op: 'activity', clientId: 'plan', payload: { pub: PUB, message: '', scheduledFor: '2026-11-15T18:00:00.000Z' } });
    await enqueueFriendOp({ op: 'activity', clientId: 'elsewhere', payload: { pub: otherPub, message: '', startedAt: pingedAt } });

    expect(await cancelQueuedPubBroadcasts(pubKey, dopitoAt)).toBe(0);
    expect(await readQueue()).toHaveLength(3);

    cheerFriend.mockClear().mockResolvedValue({ ok: true });
    createFriendPlan.mockClear().mockResolvedValue({ ok: true });
    shareFriendPubActivity.mockClear().mockResolvedValue({ ok: true });
    await Promise.all([flushFriendsQueue(), flushFriendsQueue()]);
    await flushFriendsQueue();
    expect(cheerFriend).toHaveBeenCalledTimes(1);
    expect(createFriendPlan).toHaveBeenCalledTimes(1);
    expect(shareFriendPubActivity).toHaveBeenCalledTimes(1);
    expect(await readQueue()).toEqual([]);
  });

  it('sends a ping without Dopito exactly once, even when two flushes meet', async () => {
    shareFriendPubActivity.mockResolvedValue(retry());
    await enqueueFriendOp({ op: 'activity', clientId: 'ping', payload: { pub: PUB, message: '', startedAt: pingedAt } });
    shareFriendPubActivity.mockClear().mockResolvedValue({ ok: true });
    await Promise.all([flushFriendsQueue(), flushFriendsQueue()]);
    await flushFriendsQueue();
    expect(shareFriendPubActivity).toHaveBeenCalledTimes(1);
    expect(shareFriendPubActivity).toHaveBeenCalledWith(PUB, '', 'ping', undefined, pingedAt, undefined);
  });

  it('survives malformed storage and reports nothing to drop', async () => {
    await AsyncStorage.setItem(STORAGE_KEY, '{not json');
    await expect(cancelQueuedPubBroadcasts(pubKey, dopitoAt)).resolves.toBe(0);
    await AsyncStorage.setItem(STORAGE_KEY, JSON.stringify([{ op: 'activity', clientId: 'bad', payload: { pub: { name: 7 } } }]));
    await expect(cancelQueuedPubBroadcasts(pubKey, dopitoAt)).resolves.toBe(0);
  });

  it('has nothing to drop once an account claim or deletion cleared the queue', async () => {
    shareFriendPubActivity.mockResolvedValue(retry());
    await enqueueFriendOp({ op: 'activity', clientId: 'ping', payload: { pub: PUB, message: '', startedAt: pingedAt } });
    await clearFriendsQueue();
    expect(await cancelQueuedPubBroadcasts(pubKey, dopitoAt)).toBe(0);
    shareFriendPubActivity.mockClear();
    await flushFriendsQueue();
    expect(shareFriendPubActivity).not.toHaveBeenCalled();
  });
});

describe('Domluva messages waiting for a signal', () => {
  it('keeps every message, in order, and sends each once under its own id', async () => {
    sendTalkMessage.mockResolvedValue(retry() as never);
    const say = (clientId: string, body: string) => enqueueFriendOp({ op: 'talk-message', activityId: 'ping', clientId, body, at: '2026-12-29T18:47:00Z' });
    await say('m1', 'Jedu');
    await say('m2', 'Už vystupuju');
    await enqueueFriendOp({ op: 'talk-message', activityId: 'jiny', clientId: 'm3', body: 'Jinam', at: '2026-12-29T18:48:00Z' });
    expect((await queuedTalkMessages('ping')).map((m) => m.body)).toEqual(['Jedu', 'Už vystupuju']);

    sendTalkMessage.mockClear().mockResolvedValue({ ok: true });
    await flushFriendsQueue();
    expect(sendTalkMessage.mock.calls).toEqual([
      ['ping', 'm1', 'Jedu'],
      ['ping', 'm2', 'Už vystupuju'],
      ['jiny', 'm3', 'Jinam'],
    ]);
    expect(await queuedTalkMessages('ping')).toEqual([]);
  });

  it('drops a message the server refuses for good', async () => {
    sendTalkMessage.mockResolvedValue({ ok: false, code: 'chat_ended', detail: 'x' } as never);
    await enqueueFriendOp({ op: 'talk-message', activityId: 'ping', clientId: 'm1', body: 'Haló', at: '2026-12-29T18:47:00Z' });
    expect(await readQueue()).toEqual([]);
  });
});
