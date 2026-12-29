import { create } from 'zustand';

import type { FriendPubActivity } from '@/data/friendsClient';
import { flushFriendsQueue, queuedTalkMessages } from '@/data/friendsQueue';
import { snapshotGeneration } from '@/data/friendsSnapshot';
import { fetchTalk, updateTalk, type Talk } from '@/data/partaChatClient';
import { usePartaSignalStore } from '@/stores/partaSignalStore';

import { usePartaStore } from './partaStore';

/** My message that the server does not have yet. */
export interface PendingMessage {
  clientId: string;
  body: string;
  at: string;
  /** Still on its way for the first time; otherwise it waits in the queue for a signal. */
  sending: boolean;
}

export interface TalkEntry {
  talk: Talk | null;
  etag: string | null;
  pending: PendingMessage[];
  failed: boolean;
  /** Called off for me: the host turned invisible, unfriended me or the ping was cleaned up. */
  gone: boolean;
}

type TalkState = {
  generation: number;
  talks: Record<string, TalkEntry>;
  /** What I have typed and not sent, per ping or plan. The answer sheet and the talk keep their own. */
  drafts: Record<string, string>;
  setDraft: (key: string, text: string) => void;
};

const EMPTY: TalkEntry = { talk: null, etag: null, pending: [], failed: false, gone: false };

export const useTalkStore = create<TalkState>((set) => ({
  generation: snapshotGeneration(),
  talks: {},
  drafts: {},
  setDraft: (key, text) => set((st) => ({ drafts: { ...st.drafts, [key]: text } })),
}));

/** An account switch must not show the previous account's messages or drafts. */
function currentAccount(): boolean {
  const generation = snapshotGeneration();
  if (useTalkStore.getState().generation === generation) return true;
  useTalkStore.setState({ generation, talks: {}, drafts: {} });
  return false;
}

function patchEntry(id: string, patch: (entry: TalkEntry) => Partial<TalkEntry>): void {
  useTalkStore.setState((st) => {
    const entry = st.talks[id] ?? EMPTY;
    return { talks: { ...st.talks, [id]: { ...entry, ...patch(entry) } } };
  });
}

export const setPending = (id: string, message: PendingMessage) =>
  patchEntry(id, (entry) => ({ pending: [...entry.pending.filter((p) => p.clientId !== message.clientId), message] }));

export const dropPending = (id: string, clientId: string) =>
  patchEntry(id, (entry) => ({ pending: entry.pending.filter((p) => p.clientId !== clientId) }));

export const dropMessage = (id: string, messageId: string) =>
  patchEntry(id, (entry) => ({
    etag: null,
    talk: entry.talk ? { ...entry.talk, messages: entry.talk.messages.filter((m) => m.id !== messageId) } : null,
  }));

const inFlight = new Map<string, Promise<void>>();

export function loadTalk(id: string): Promise<void> {
  currentAccount();
  const running = inFlight.get(id);
  if (running) return running;
  const generation = snapshotGeneration();
  const request = (async () => {
    const [result, queued] = await Promise.all([fetchTalk(id, useTalkStore.getState().talks[id]?.etag), queuedTalkMessages(id)]);
    if (generation !== snapshotGeneration()) return;
    patchEntry(id, (entry) => {
      const talk = result.status === 'ok' ? result.talk : entry.talk;
      const delivered = new Set(talk?.messages.map((m) => m.clientId));
      const waiting = queued.map((q) => ({ clientId: q.clientId, body: q.body, at: q.at, sending: false }));
      return {
        talk,
        etag: result.status === 'ok' ? result.etag : entry.etag,
        failed: result.status === 'failed',
        gone: result.status === 'gone',
        // What is neither delivered, queued nor on its way was refused for good, so it goes.
        pending: [...waiting, ...entry.pending.filter((p) => p.sending && !waiting.some((q) => q.clientId === p.clientId))].filter((p) => !delivered.has(p.clientId)),
      };
    });
    // The server just answered, so there is a signal again and nothing has to wait for the next launch.
    if (queued.length && (result.status === 'ok' || result.status === 'same')) {
      void flushFriendsQueue().then(async () => {
        // Still refused for now (too many messages, a server hiccup): the next refresh tries again.
        if ((await queuedTalkMessages(id)).length < queued.length) await reloadTalk(id);
      });
    }
  })().finally(() => inFlight.delete(id));
  inFlight.set(id, request);
  return request;
}

/** A load that starts after any one already running, so it sees what I have just sent. */
export function reloadTalk(id: string): Promise<void> {
  const running = inFlight.get(id);
  return running ? running.then(() => loadTalk(id)) : loadTalk(id);
}

export async function markTalkRead(id: string, readMessageId: string): Promise<void> {
  const generation = snapshotGeneration();
  usePartaStore.getState().patchChat(id, { unread: 0 });
  const res = await updateTalk(id, { readMessageId });
  if (res.ok && generation === snapshotGeneration()) usePartaSignalStore.getState().setUnreadMessages(res.unreadMessages);
}

/** The newest unread message of a talk I follow, for the counter: whoever sits in a pub has that screen open. */
export function newestUnreadTalk(rows: readonly FriendPubActivity[], now = Date.now()): FriendPubActivity | null {
  return rows
    .filter((row) => Date.parse(row.expiresAt) > now)
    .filter((row) => row.chat && row.chat.unread > 0 && !row.chat.muted && !row.chat.last.isMine && row.myResponse !== 'cant')
    .reduce<FriendPubActivity | null>((best, row) => (!best || Date.parse(row.chat!.last.createdAt) > Date.parse(best.chat!.last.createdAt) ? row : best), null);
}

/** Tickets with new messages come first, the rest keeps its order by time. */
export function unreadFirst<T extends FriendPubActivity>(plans: readonly T[]): T[] {
  const fresh = (plan: T) => !!plan.chat?.unread && !plan.chat.muted && plan.myResponse !== 'cant';
  return [...plans.filter(fresh), ...plans.filter((plan) => !fresh(plan))];
}
