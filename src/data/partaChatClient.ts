/**
 * The Domluva of a ping or plan: one conversation shared by everyone invited.
 * Every call returns a result, never throws into the UI. A message that finds no
 * signal goes through `friendsQueue` under the same client id, so the server
 * keeps one copy.
 */

import { parseProfile, requestJson, type FriendActionResult, type FriendProfile, type RawFriendProfile } from './friendsClient';

export const TALK_MESSAGE_MAX = 300;

export interface TalkMessage {
  id: string;
  /** Set on my own messages, so a waiting copy can be matched with the delivered one. */
  clientId: string | null;
  account: FriendProfile;
  isMine: boolean;
  body: string;
  createdAt: string;
}

export interface TalkGoing {
  account: FriendProfile;
  isMine: boolean;
  at: string;
}

export interface Talk {
  open: boolean;
  /** Ended by the host rather than by its time running out. */
  endedByHost: boolean;
  name: string;
  host: FriendProfile;
  isMine: boolean;
  myResponse: 'going' | 'maybe' | 'cant' | null;
  muted: boolean;
  readAt: string | null;
  messages: TalkMessage[];
  going: TalkGoing[];
}

type Raw = Record<string, unknown>;

const text = (value: unknown) => (typeof value === 'string' ? value : '');
const path = (activityId: string) => `/v1/friends/pub-activity/${encodeURIComponent(activityId)}/messages`;

function parseMessage(raw: unknown): TalkMessage | null {
  const row = (raw ?? {}) as Raw;
  if (typeof row.id !== 'string' || typeof row.body !== 'string') return null;
  return {
    id: row.id,
    clientId: typeof row.client_id === 'string' ? row.client_id : null,
    account: parseProfile(row.account as RawFriendProfile),
    isMine: row.is_mine === true,
    body: row.body,
    createdAt: text(row.created_at),
  };
}

export function parseTalk(data: Raw): Talk {
  const response = data.my_response;
  return {
    open: data.open === true,
    endedByHost: data.ended_by_host === true,
    name: text(data.name),
    host: parseProfile(data.host as RawFriendProfile),
    isMine: data.is_mine === true,
    myResponse: response === 'going' || response === 'maybe' || response === 'cant' ? response : null,
    muted: data.muted === true,
    readAt: typeof data.read_at === 'string' ? data.read_at : null,
    messages: (Array.isArray(data.messages) ? data.messages : []).map(parseMessage).filter((row): row is TalkMessage => row !== null),
    going: (Array.isArray(data.going) ? data.going : []).map((item) => {
      const row = (item ?? {}) as Raw;
      return { account: parseProfile(row.account as RawFriendProfile), isMine: row.is_mine === true, at: text(row.at) };
    }),
  };
}

export type TalkFetch = { status: 'ok'; talk: Talk; etag: string | null } | { status: 'same' | 'gone' | 'failed' };

export async function fetchTalk(activityId: string, etag?: string | null, signal?: AbortSignal): Promise<TalkFetch> {
  const res = await requestJson(path(activityId), { signal, etag: etag ?? undefined });
  if (!res.ok) return { status: res.result.code === 'chat_ended' || res.result.code === 'http_404' ? 'gone' : 'failed' };
  if (res.notModified) return { status: 'same' };
  return { status: 'ok', talk: parseTalk(res.data), etag: res.etag };
}

export async function sendTalkMessage(activityId: string, clientId: string, body: string): Promise<FriendActionResult> {
  const res = await requestJson(path(activityId), { method: 'POST', body: { client_id: clientId, body } });
  return res.ok ? { ok: true } : res.result;
}

/** Moves my read mark or mutes the talk; returns what is left unread everywhere, for the tab number. */
export async function updateTalk(
  activityId: string,
  patch: { readMessageId?: string; muted?: boolean },
): Promise<{ ok: true; unreadMessages: number } | Extract<FriendActionResult, { ok: false }>> {
  const res = await requestJson(path(activityId), {
    method: 'PATCH',
    body: {
      ...(patch.readMessageId ? { read_message_id: patch.readMessageId } : {}),
      ...(patch.muted !== undefined ? { muted: patch.muted } : {}),
    },
  });
  if (!res.ok) return res.result;
  return { ok: true, unreadMessages: typeof res.data.unread_messages === 'number' ? res.data.unread_messages : 0 };
}

export async function deleteTalkMessage(messageId: string): Promise<FriendActionResult> {
  const res = await requestJson(`/v1/friends/messages/${encodeURIComponent(messageId)}`, { method: 'DELETE' });
  return res.ok ? { ok: true } : res.result;
}
