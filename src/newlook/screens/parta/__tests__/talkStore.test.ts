import { parseActivity, type RawFriendActivity } from '@/data/friendsClient';
import { queuedTalkMessages } from '@/data/friendsQueue';
import { snapshotGeneration } from '@/data/friendsSnapshot';
import { fetchTalk, parseTalk } from '@/data/partaChatClient';

import { unreadMessages } from '../partaStore';
import { loadTalk, newestUnreadTalk, setPending, unreadFirst, useTalkStore } from '../talkStore';

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('@/data/friendsSnapshot', () => ({
  loadFriendsDashboardSnapshot: jest.fn(async () => null),
  loadPartaPlansSnapshot: jest.fn(async () => null),
  savePartaPlansSnapshot: jest.fn(async () => undefined),
  snapshotGeneration: jest.fn(() => 0),
}));
jest.mock('@/data/friendsQueue', () => ({ queuedTalkMessages: jest.fn(async () => []), flushFriendsQueue: jest.fn(async () => undefined) }));
jest.mock('@/data/partaChatClient', () => ({ ...jest.requireActual('@/data/partaChatClient'), fetchTalk: jest.fn() }));

const message = (id: string, clientId: string | null = null) => ({ id, client_id: clientId, account: { id: 'k', display_name: 'Klára' }, is_mine: clientId !== null, body: id, created_at: '2026-12-29T18:47:00Z' });
const serverHas = (...messages: ReturnType<typeof message>[]) =>
  (fetchTalk as jest.Mock).mockResolvedValue({ status: 'ok', etag: 'e', talk: parseTalk({ open: true, messages }) });

function row(id: string, unread: number, extra: Partial<RawFriendActivity> = {}, at = '2026-12-29T18:47:00Z') {
  const chat = unread < 0 ? null : { count: 3, unread, muted: false, last: { account: { id: 'k' }, is_mine: false, body: 'Ahoj', created_at: at } };
  return parseActivity({ id, chat, expires_at: '2026-12-29T22:42:00Z', ...extra } as RawFriendActivity);
}

beforeEach(() => {
  (snapshotGeneration as jest.Mock).mockReturnValue(0);
  useTalkStore.setState({ generation: 0, talks: {}, drafts: {} });
  (queuedTalkMessages as jest.Mock).mockResolvedValue([]);
});

describe('my messages on their way', () => {
  it('shows queued ones until the server has them', async () => {
    (queuedTalkMessages as jest.Mock).mockResolvedValue([{ op: 'talk-message', activityId: 'p', clientId: 'c1', body: 'Jedu', at: '2026-12-29T18:50:00Z' }]);
    serverHas(message('m1'));
    await loadTalk('p');
    expect(useTalkStore.getState().talks.p.pending.map((m) => [m.body, m.sending])).toEqual([['Jedu', false]]);

    // The queue still holds it for a moment after the server took it.
    serverHas(message('m1'), message('m2', 'c1'));
    await loadTalk('p');
    expect(useTalkStore.getState().talks.p.pending).toEqual([]);
  });

  it('keeps one that is being sent and drops one that was refused', async () => {
    serverHas();
    setPending('p', { clientId: 'sending', body: 'A', at: '', sending: true });
    setPending('p', { clientId: 'refused', body: 'B', at: '', sending: false });
    await loadTalk('p');
    expect(useTalkStore.getState().talks.p.pending.map((m) => m.clientId)).toEqual(['sending']);
  });

  it('forgets messages and drafts when the account changes', async () => {
    serverHas(message('m1'));
    await loadTalk('p');
    useTalkStore.getState().setDraft('p', 'rozepsané');
    (snapshotGeneration as jest.Mock).mockReturnValue(1);
    (fetchTalk as jest.Mock).mockResolvedValue({ status: 'gone' });
    await loadTalk('q');
    expect(useTalkStore.getState().talks.p).toBeUndefined();
    expect(useTalkStore.getState().drafts).toEqual({});
  });
});

describe('which talks call for attention', () => {
  const muted = { ...row('muted', 4), chat: { ...row('muted', 4).chat!, muted: true } };
  const rows = [row('quiet', 0), row('nobody', -1), row('mine', 2), row('declined', 5, { my_response: 'cant' }), muted];

  it('counts only talks I follow', () => {
    expect(unreadMessages(rows)).toBe(2);
    expect(unreadMessages(null)).toBe(0);
  });

  it('puts tickets with new messages first and keeps the rest in order', () => {
    expect(unreadFirst(rows).map((r) => r.id)).toEqual(['mine', 'quiet', 'nobody', 'declined', 'muted']);
  });

  it('offers the counter the newest unread message', () => {
    const now = Date.parse('2026-12-29T19:05:00Z');
    expect(newestUnreadTalk([...rows, row('later', 1, {}, '2026-12-29T19:00:00Z')], now)?.id).toBe('later');
    expect(newestUnreadTalk([row('quiet', 0), muted], now)).toBeNull();
    // The saved copy still holds last night's ping when the phone has no signal.
    expect(newestUnreadTalk(rows, Date.parse('2026-12-30T10:00:00Z'))).toBeNull();
  });
});
