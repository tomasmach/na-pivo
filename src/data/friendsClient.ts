import { t } from '@/i18n';

import {
  clearCachedAnonymousAccount,
  ensureAccount,
  generateUuidV4,
  type AccountSession,
} from './account';
import { parseBadgeProgress, type BadgeProgress, type RawBadgeProgress } from './achievements';
import { getBackendEndpoint } from './backendConfig';
import { chainAbortSignal } from './apiFetch';
import { loadFriendsDashboardSnapshot, saveFriendsDashboardSnapshot, snapshotGeneration } from './friendsSnapshot';
import { trackApiFailure } from './telemetryClient';
import type { Pub } from './pubs';

const REQUEST_TIMEOUT_MS = 9000;

export interface FriendProfile {
  id: string;
  nickname: string | null;
  displayName: string;
  avatarUrl: string | null;
  isPublic: boolean;
}

export interface Friendship {
  id: string;
  status: 'pending' | 'accepted' | 'declined';
  requester: FriendProfile;
  recipient: FriendProfile;
  requestedAt: string;
  respondedAt: string | null;
  updatedAt: string;
}

export interface FriendRitual {
  key: string;
  title: string;
}

export interface FriendStats {
  sharedPubCount: number;
  lastSharedAt: string | null;
  lastPubName: string;
  rituals: FriendRitual[];
}

export type ActivityResponseKind = 'going' | 'maybe' | 'cant';

/** Live broadcast vs a scheduled "Dnes v 20:00" plan. */
export type ActivityKind = 'live' | 'plan';

/** Reaction glyph on an activity/feed row. Single glyph today. */
export type ReactionKind = 'cheers';

/** The Domluva of a ping or plan as its card shows it. */
export interface ActivityChat {
  count: number;
  unread: number;
  muted: boolean;
  last: { account: FriendProfile; isMine: boolean; body: string; createdAt: string };
}

export interface FriendPubActivity {
  id: string;
  account: FriendProfile;
  cacheKey: string;
  name: string;
  city: string;
  externalId: string;
  message: string;
  startedAt: string;
  expiresAt: string;
  active: boolean;
  createdAt: string;
  updatedAt: string;
  responses: { going: number; maybe: number; cant: number; goingProfiles: FriendProfile[] };
  myResponse: ActivityResponseKind | null;
  /** 'live' (default) or 'plan'. Older payloads omit it → parsed as 'live'. */
  kind: ActivityKind;
  /** Target time for a plan ("Dnes v 20:00"); null for live rows. */
  scheduledFor: string | null;
  /** Reaction tallies by glyph; additive, defaults to zero. */
  reactions: { cheers: number };
  /** My own reaction on this activity, or null. */
  myReaction: ReactionKind | null;
  /** Null while nobody wrote. Missing in snapshots saved by older builds. */
  chat?: ActivityChat | null;
}

export interface FriendNotification {
  id: string;
  readAt: string | null;
}

export interface FriendSocialSettings {
  ghostMode: boolean;
  quietHoursEnabled: boolean;
  quietHoursStart: number;
  quietHoursEnd: number;
  /**
   * Whether the party sees me sitting in a pub and what I drank, derived from
   * the counter alone — no "cinknutí" needed. Ghost mode overrules it. Older
   * backends omit the field; they also have no presence to leak, so the parsed
   * default is simply the server's own default (on).
   */
  shareDrinksWithParta: boolean;
}

/**
 * One friend currently sitting somewhere, derived server-side from the pub
 * visits the counter already syncs. This is the half of Parta that used to
 * require an explicit broadcast: "cinknutí" now only means "and send a push".
 */
export interface FriendPresence {
  account: FriendProfile;
  pubName: string;
  pubCity: string;
  cacheKey: string;
  lat: number | null;
  lng: number | null;
  /** When this sitting started. */
  since: string;
  /** Freshest sign of life — last drink or visit heartbeat. */
  lastSeenAt: string;
  beers: number;
  lastDrinkName: string;
  /** Set when they ALSO broadcast, which is what makes an RSVP possible. */
  activityId: string | null;
  /** "Na zdraví" to this sitting. Missing in snapshots saved by older builds. */
  reactions?: { cheers: number };
  myReaction?: ReactionKind | null;
}

/** My own row in the same shape, plus whether the party can actually see it. */
export interface MyPresence extends FriendPresence {
  visibleToParta: boolean;
}

/**
 * A friend at a home evening right now. Outsiders get no host and no place;
 * `activityId` is set only when I am invited to that evening.
 */
export interface FriendHomePresence {
  account: FriendProfile;
  since: string;
  activityId: string | null;
}

export interface FriendsDashboard {
  friends: FriendProfile[];
  friendStats: Record<string, FriendStats>;
  incomingRequests: Friendship[];
  outgoingRequests: Friendship[];
  activeFriends: FriendPubActivity[];
  myActiveActivity: FriendPubActivity | null;
  /** Who from the party is sitting right now, broadcast or not. */
  presence: FriendPresence[];
  /** Where the server thinks I am sitting, or null. */
  myPresence: MyPresence | null;
  /** Friends at somebody's home now. Missing in snapshots saved by older builds. */
  homePresence?: FriendHomePresence[];
  settings: FriendSocialSettings;
  /** Only the unread ones: opening Parta marks them read. */
  notifications: FriendNotification[];
}

/**
 * Cheap poll slice for the bounded refresh loop. Falls back to
 * the full dashboard on an older backend that lacks `GET /v1/friends/live`.
 */
export interface FriendsLiveSlice {
  activeFriends: FriendPubActivity[];
  myActiveActivity: FriendPubActivity | null;
  plans: FriendPubActivity[];
  myPlan: FriendPubActivity | null;
  presence: FriendPresence[];
  myPresence: MyPresence | null;
  homePresence: FriendHomePresence[];
  incomingCount: number;
  unreadCount: number;
  /** New messages in the talks I follow; the number on the Parta tab counts them. */
  unreadMessages: number;
  serverTime: string | null;
}

/** My reusable invite code + deep link. */
export interface FriendInvite {
  code: string;
  url: string;
  webUrl: string;
  expiresAt: string;
}

const FRIEND_INVITE_WEB_ORIGIN = 'https://na-pivo.cz';

/** Canonical public invite URL. Safe for messaging apps, browsers and QR codes. */
export function buildFriendInviteWebUrl(code: string): string {
  return `${FRIEND_INVITE_WEB_ORIGIN}/p/${encodeURIComponent(code)}`;
}

/** Result of resolving an invite code to its inviter. */
export interface InviteResolveResult {
  valid: boolean;
  expired: boolean;
  inviter: FriendProfile | null;
  /** Only for a public inviter, and only what their public profile shows. Absent on older backends. */
  publicStats?: InvitePublicStats | null;
  /** Friends we already share; absent on older backends. */
  mutualFriends?: { count: number; profiles: FriendProfile[] };
}

export interface InvitePublicStats {
  totalBeers: number;
  distinctPubs: number;
  mapperLevel: number;
  mapperTitle: string;
  badgeProgress: BadgeProgress;
}

export interface RecentTogether {
  pubName: string;
  cacheKey: string;
  at: string;
  /** My beers that evening there. Null on older backends. */
  beers: number | null;
}

/** Public diary numbers shown on any public profile (leaderboards wave). */
export interface PublicProfileStats {
  totalBeers: number;
  distinctPubs: number;
  mapperLevel: number;
  mapperTitle: string;
  mapperXp: number;
}

/** Full friend profile payload for `GET /v1/friends/<id>`. */
export interface FriendProfileDetail {
  profile: FriendProfile;
  isFriend: boolean;
  recentTogether: RecentTogether[];
  /** Null on older backends → hide the public-numbers strip. */
  publicStats: PublicProfileStats | null;
  /** Public badge values only; null on older backends → hide the showcase. */
  badgeProgress: BadgeProgress | null;
}

/** The failure half of {@link FriendActionResult}. */
export interface FriendActionError {
  ok: false;
  code: string;
  detail: string;
}

export type FriendActionResult = { ok: true } | FriendActionError;

export interface RawFriendProfile {
  id?: string;
  nickname?: string | null;
  display_name?: string;
  avatar_url?: string | null;
  is_public?: boolean;
}

interface RawFriendship {
  id?: string;
  status?: string;
  requester?: RawFriendProfile;
  recipient?: RawFriendProfile;
  requested_at?: string;
  responded_at?: string | null;
  updated_at?: string;
}

interface RawActivityResponses {
  going?: number;
  maybe?: number;
  cant?: number;
  going_profiles?: RawFriendProfile[];
}

interface RawActivityReactions {
  cheers?: number;
}

export interface RawFriendActivity {
  id?: string;
  account?: RawFriendProfile;
  cache_key?: string;
  name?: string;
  city?: string;
  external_id?: string;
  message?: string;
  started_at?: string;
  expires_at?: string;
  active?: boolean;
  created_at?: string;
  updated_at?: string;
  responses?: RawActivityResponses;
  my_response?: string | null;
  kind?: string;
  scheduled_for?: string | null;
  reactions?: RawActivityReactions;
  my_reaction?: string | null;
  chat?: {
    count?: number;
    unread?: number;
    muted?: boolean;
    last?: { account?: RawFriendProfile; is_mine?: boolean; body?: string; created_at?: string };
  } | null;
}

interface RawFriendSocialSettings {
  ghost_mode?: boolean;
  quiet_hours_enabled?: boolean;
  quiet_hours_start?: number;
  quiet_hours_end?: number;
  share_drinks_with_parta?: boolean;
}

interface RawFriendPresence {
  account?: RawFriendProfile;
  pub_name?: string;
  pub_city?: string;
  cache_key?: string;
  lat?: number | null;
  lng?: number | null;
  since?: string;
  last_seen_at?: string;
  beers?: number;
  last_drink_name?: string;
  activity_id?: string | null;
  visible_to_parta?: boolean;
  reactions?: RawActivityReactions;
  my_reaction?: string | null;
}

interface RawFriendNotification {
  id?: string;
  read_at?: string | null;
}

interface RawFriendStats {
  shared_pub_count?: number;
  last_shared_at?: string | null;
  last_pub_name?: string;
  rituals?: { key?: string; title?: string }[];
}

interface RawRecentTogether {
  pub_name?: string;
  cache_key?: string;
  at?: string;
  beers?: number;
}

interface RawPublicProfileStats {
  total_beers?: number;
  distinct_pubs?: number;
  mapper_level?: number;
  mapper_title?: string;
  mapper_xp?: number;
}

interface RawFriendProfileDetail {
  profile?: RawFriendProfile;
  is_friend?: boolean;
  recent_together?: RawRecentTogether[];
  public_stats?: RawPublicProfileStats | null;
  badge_progress?: RawBadgeProgress | null;
}

interface RawFriendInvite {
  code?: string;
  url?: string;
  web_url?: string;
  expires_at?: string;
}

interface RawInviteResolve {
  valid?: boolean;
  expired?: boolean;
  inviter?: RawFriendProfile | null;
  public_stats?: {
    total_beers?: unknown;
    distinct_pubs?: unknown;
    mapper_level?: unknown;
    mapper_title?: unknown;
    badge_progress?: RawBadgeProgress;
  } | null;
  mutual_friends?: { count?: unknown; profiles?: RawFriendProfile[] } | null;
}

async function handleUnauthorized(session: AccountSession, endpoint: string): Promise<void> {
  await clearCachedAnonymousAccount(session, { source: 'friends_request', endpoint });
}

// Some serializer call sites lack the request context and send a bare /media/ path.
function avatarUrlFromWire(raw: string | null | undefined): string | null {
  if (!raw) return null;
  if (/^https?:\/\//i.test(raw)) return raw;
  return getBackendEndpoint(raw);
}

export function parseProfile(raw: RawFriendProfile | undefined | null): FriendProfile {
  return {
    id: raw?.id ?? '',
    nickname: typeof raw?.nickname === 'string' && raw.nickname.length > 0 ? raw.nickname : null,
    displayName: raw?.display_name ?? '',
    avatarUrl: avatarUrlFromWire(raw?.avatar_url),
    isPublic: raw?.is_public !== false,
  };
}

function parseFriendship(raw: RawFriendship): Friendship {
  const status =
    raw.status === 'accepted' || raw.status === 'declined' || raw.status === 'pending'
      ? raw.status
      : 'pending';
  return {
    id: raw.id ?? '',
    status,
    requester: parseProfile(raw.requester),
    recipient: parseProfile(raw.recipient),
    requestedAt: raw.requested_at ?? '',
    respondedAt: raw.responded_at ?? null,
    updatedAt: raw.updated_at ?? '',
  };
}

function parseStats(raw: RawFriendStats | undefined): FriendStats {
  return {
    sharedPubCount: typeof raw?.shared_pub_count === 'number' ? raw.shared_pub_count : 0,
    lastSharedAt: raw?.last_shared_at ?? null,
    lastPubName: raw?.last_pub_name ?? '',
    rituals: Array.isArray(raw?.rituals)
      ? raw.rituals.map((r) => ({ key: r.key ?? '', title: r.title ?? '' })).filter((r) => r.key && r.title)
      : [],
  };
}

function parseResponseKind(value: unknown): ActivityResponseKind | null {
  return value === 'going' || value === 'maybe' || value === 'cant' ? value : null;
}

function parseActivityResponses(raw: RawActivityResponses | undefined): FriendPubActivity['responses'] {
  return {
    going: typeof raw?.going === 'number' ? raw.going : 0,
    maybe: typeof raw?.maybe === 'number' ? raw.maybe : 0,
    cant: typeof raw?.cant === 'number' ? raw.cant : 0,
    goingProfiles: Array.isArray(raw?.going_profiles) ? raw.going_profiles.map(parseProfile) : [],
  };
}

function parseActivityKind(value: unknown): ActivityKind {
  // Older payloads omit `kind`; treat anything but an explicit 'plan' as 'live'
  // so old rows and unknown values keep the pre-plan "live now" semantic.
  return value === 'plan' ? 'plan' : 'live';
}

function parseReactionKind(value: unknown): ReactionKind | null {
  return value === 'cheers' ? 'cheers' : null;
}

function parseReactions(raw: RawActivityReactions | undefined): FriendPubActivity['reactions'] {
  return { cheers: typeof raw?.cheers === 'number' ? raw.cheers : 0 };
}

function parseActivityChat(raw: RawFriendActivity['chat']): ActivityChat | null {
  if (!raw?.last || typeof raw.last.body !== 'string') return null;
  return {
    count: typeof raw.count === 'number' ? raw.count : 0,
    unread: typeof raw.unread === 'number' ? raw.unread : 0,
    muted: raw.muted === true,
    last: {
      account: parseProfile(raw.last.account),
      isMine: raw.last.is_mine === true,
      body: raw.last.body,
      createdAt: raw.last.created_at ?? '',
    },
  };
}

export function parseActivity(raw: RawFriendActivity): FriendPubActivity {
  return {
    id: raw.id ?? '',
    account: parseProfile(raw.account),
    cacheKey: raw.cache_key ?? '',
    name: raw.name ?? '',
    city: raw.city ?? '',
    externalId: raw.external_id ?? '',
    message: raw.message ?? '',
    startedAt: raw.started_at ?? '',
    expiresAt: raw.expires_at ?? '',
    active: raw.active !== false,
    createdAt: raw.created_at ?? '',
    updatedAt: raw.updated_at ?? '',
    responses: parseActivityResponses(raw.responses),
    myResponse: parseResponseKind(raw.my_response),
    kind: parseActivityKind(raw.kind),
    scheduledFor: raw.scheduled_for ?? null,
    reactions: parseReactions(raw.reactions),
    myReaction: parseReactionKind(raw.my_reaction),
    chat: parseActivityChat(raw.chat),
  };
}

function parseSocialSettings(raw: RawFriendSocialSettings | undefined | null): FriendSocialSettings {
  return {
    ghostMode: raw?.ghost_mode === true,
    quietHoursEnabled: raw?.quiet_hours_enabled !== false,
    quietHoursStart: typeof raw?.quiet_hours_start === 'number' ? raw.quiet_hours_start : 23,
    quietHoursEnd: typeof raw?.quiet_hours_end === 'number' ? raw.quiet_hours_end : 9,
    shareDrinksWithParta: raw?.share_drinks_with_parta !== false,
  };
}

function parsePresence(raw: RawFriendPresence): FriendPresence {
  return {
    account: parseProfile(raw.account),
    pubName: raw.pub_name ?? '',
    pubCity: raw.pub_city ?? '',
    cacheKey: raw.cache_key ?? '',
    lat: typeof raw.lat === 'number' ? raw.lat : null,
    lng: typeof raw.lng === 'number' ? raw.lng : null,
    since: raw.since ?? '',
    lastSeenAt: raw.last_seen_at ?? raw.since ?? '',
    beers: typeof raw.beers === 'number' ? raw.beers : 0,
    lastDrinkName: raw.last_drink_name ?? '',
    activityId: typeof raw.activity_id === 'string' ? raw.activity_id : null,
    reactions: parseReactions(raw.reactions),
    myReaction: parseReactionKind(raw.my_reaction),
  };
}

function parsePresenceList(raw: unknown): FriendPresence[] {
  return Array.isArray(raw) ? (raw as RawFriendPresence[]).map(parsePresence) : [];
}

function parseMyPresence(raw: unknown): MyPresence | null {
  if (!raw || typeof raw !== 'object') return null;
  const row = raw as RawFriendPresence;
  return { ...parsePresence(row), visibleToParta: row.visible_to_parta !== false };
}

function parseHomePresence(raw: unknown): FriendHomePresence[] {
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((item) => {
    const row = item as { account?: RawFriendProfile; since?: unknown; activity_id?: unknown };
    const account = parseProfile(row?.account);
    if (!account.id) return [];
    return [{
      account,
      since: typeof row.since === 'string' ? row.since : '',
      activityId: typeof row.activity_id === 'string' ? row.activity_id : null,
    }];
  });
}

function parseNotification(raw: RawFriendNotification): FriendNotification {
  return {
    id: raw.id ?? '',
    readAt: raw.read_at ?? null,
  };
}

function parseRecentTogether(raw: RawRecentTogether): RecentTogether {
  return {
    pubName: raw.pub_name ?? '',
    cacheKey: raw.cache_key ?? '',
    at: raw.at ?? '',
    beers: typeof raw.beers === 'number' ? raw.beers : null,
  };
}

function parsePublicStats(raw: RawPublicProfileStats | null | undefined): PublicProfileStats | null {
  if (!raw) return null;
  return {
    totalBeers: typeof raw.total_beers === 'number' ? raw.total_beers : 0,
    distinctPubs: typeof raw.distinct_pubs === 'number' ? raw.distinct_pubs : 0,
    mapperLevel: typeof raw.mapper_level === 'number' ? raw.mapper_level : 1,
    mapperTitle: raw.mapper_title ?? '',
    mapperXp: typeof raw.mapper_xp === 'number' ? raw.mapper_xp : 0,
  };
}

function parseProfileDetail(raw: RawFriendProfileDetail): FriendProfileDetail {
  return {
    profile: parseProfile(raw.profile),
    isFriend: raw.is_friend === true,
    recentTogether: Array.isArray(raw.recent_together)
      ? raw.recent_together.map(parseRecentTogether)
      : [],
    publicStats: parsePublicStats(raw.public_stats),
    badgeProgress: raw.badge_progress ? parseBadgeProgress(raw.badge_progress) : null,
  };
}

function extractError(data: unknown, status: number): FriendActionError {
  if (data && typeof data === 'object') {
    const obj = data as Record<string, unknown>;
    if (typeof obj.detail === 'string') {
      return {
        ok: false,
        code: typeof obj.code === 'string' ? obj.code : `http_${status}`,
        detail: obj.detail,
      };
    }
  }
  return { ok: false, code: `http_${status}`, detail: t.clientErrors.save };
}

/**
 * `etag` makes a conditional GET: an unchanged answer comes back as `notModified`
 * with empty `data`, and the caller keeps the copy it holds for that tag.
 */
export async function requestJson(
  path: string,
  options: { method?: string; body?: unknown; signal?: AbortSignal; session?: AccountSession; etag?: string } = {},
): Promise<
  | { ok: true; data: Record<string, unknown>; etag: string | null; notModified: boolean }
  | { ok: false; result: FriendActionError }
> {
  const endpoint = getBackendEndpoint(path);
  if (!endpoint || options.signal?.aborted) {
    return { ok: false, result: { ok: false, code: 'offline', detail: t.clientErrors.offline } };
  }

  const session = options.session ?? (await ensureAccount(options.signal));
  if (!session || options.signal?.aborted) {
    return { ok: false, result: { ok: false, code: 'account', detail: t.clientErrors.account } };
  }

  const abort = chainAbortSignal(options.signal, REQUEST_TIMEOUT_MS);
  try {
    const resp = await fetch(endpoint, {
      method: options.method ?? 'GET',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${session.token}`,
        ...(options.etag ? { 'If-None-Match': options.etag } : {}),
      },
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      signal: abort.signal,
    });
    const etag = resp.headers?.get('etag') ?? null;
    if (resp.status === 304 && options.etag) return { ok: true, data: {}, etag: options.etag, notModified: true };
    let data: Record<string, unknown> = {};
    try {
      const text = await resp.text();
      data = text ? (JSON.parse(text) as Record<string, unknown>) : {};
    } catch {
      data = {};
    }
    if (resp.status === 401) {
      await handleUnauthorized(session, path);
      return { ok: false, result: { ok: false, code: 'auth', detail: t.clientErrors.auth } };
    }
    if (!resp.ok) return { ok: false, result: extractError(data, resp.status) };
    return { ok: true, data, etag, notModified: false };
  } catch (err) {
    const isAbort = err instanceof Error && err.name === 'AbortError';
    if (!options.signal?.aborted && !isAbort) {
      trackApiFailure('friends_request', { endpoint: path, reason: 'exception', error: err });
    }
    return { ok: false, result: { ok: false, code: 'network', detail: t.clientErrors.network } };
  } finally {
    abort.cleanup();
  }
}

export interface PartyFriends { friends: FriendProfile[]; ghost: boolean }

function partyOf(dashboard: FriendsDashboard | null | undefined): PartyFriends | null {
  return dashboard ? { friends: dashboard.friends, ghost: dashboard.settings?.ghostMode === true } : null;
}

/**
 * The party for picking who hears a cinknutí. Answers at once from the party the
 * phone last saw and still asks the server, since a friend may have accepted or
 * invisible mode changed since Parta was open: `onFresh` gets the newer party.
 * Without a saved party it waits for the server. Null offline with nothing saved.
 */
export async function loadPartyFriends(signal?: AbortSignal, onFresh?: (party: PartyFriends) => void): Promise<PartyFriends | null> {
  // A sign-out or account switch meanwhile must not hand the previous account's friends to the next one.
  const generation = snapshotGeneration();
  const sameAccount = () => generation === snapshotGeneration();
  const saved = partyOf((await loadFriendsDashboardSnapshot())?.dashboard);
  if (!saved) {
    const fetched = partyOf(await fetchFriendsDashboard(signal));
    return sameAccount() ? fetched : null;
  }
  void fetchFriendsDashboard().then((dashboard) => {
    const fresh = partyOf(dashboard);
    if (fresh && sameAccount()) onFresh?.(fresh);
  });
  return sameAccount() ? saved : null;
}

export async function fetchFriendsDashboard(signal?: AbortSignal): Promise<FriendsDashboard | null> {
  // Capture the account-boundary generation BEFORE the request begins (and thus
  // before requestJson captures this account's bearer). If a logout/delete clears
  // the snapshot while this fetch is in flight, the write below is dropped instead
  // of re-persisting the previous account's graph under the next account.
  const generation = snapshotGeneration();
  const res = await requestJson('/v1/friends?view=compact', { signal });
  if (!res.ok) return null;
  const rawStats = (res.data.friend_stats ?? {}) as Record<string, RawFriendStats>;
  const friendStats: Record<string, FriendStats> = {};
  for (const [id, stats] of Object.entries(rawStats)) {
    friendStats[id] = parseStats(stats);
  }
  const dashboard: FriendsDashboard = {
    friends: Array.isArray(res.data.friends)
      ? (res.data.friends as RawFriendProfile[]).map(parseProfile)
      : [],
    friendStats,
    incomingRequests: Array.isArray(res.data.incoming_requests)
      ? (res.data.incoming_requests as RawFriendship[]).map(parseFriendship)
      : [],
    outgoingRequests: Array.isArray(res.data.outgoing_requests)
      ? (res.data.outgoing_requests as RawFriendship[]).map(parseFriendship)
      : [],
    activeFriends: Array.isArray(res.data.active_friends)
      ? (res.data.active_friends as RawFriendActivity[]).map(parseActivity)
      : [],
    myActiveActivity: res.data.my_active_activity
      ? parseActivity(res.data.my_active_activity as RawFriendActivity)
      : null,
    presence: parsePresenceList(res.data.presence),
    myPresence: parseMyPresence(res.data.my_presence),
    homePresence: parseHomePresence(res.data.home_presence),
    settings: parseSocialSettings(res.data.settings as RawFriendSocialSettings | undefined),
    notifications: Array.isArray(res.data.notifications)
      ? (res.data.notifications as RawFriendNotification[]).map(parseNotification)
      : [],
  };
  // Persist the freshly-loaded graph so an offline cold start can hydrate it.
  // Fire-and-forget; never blocks the return. The generation guard drops the
  // write if an account boundary was crossed mid-fetch.
  void saveFriendsDashboardSnapshot(dashboard, generation);
  return dashboard;
}

/**
 * Cheap poll slice for the bounded refresh loop. Returns just the live
 * surfaces without the 365-day shared-stats / leaderboard work. Falls back to the
 * full dashboard when the endpoint 404s (older backend).
 */
export function fetchFriendsLive(signal?: AbortSignal): Promise<FriendsLiveSlice | null> {
  return requestFriendsLive('/v1/friends/live', signal);
}

/** Friends at a pub right now, for screens that draw nothing else from the party. */
export async function fetchLiveFriends(signal?: AbortSignal): Promise<FriendPubActivity[] | null> {
  const slice = await requestFriendsLive('/v1/friends/live?view=map', signal);
  return slice && slice.activeFriends;
}

export interface PartaBadge {
  incomingCount: number;
  unreadCount: number;
  unreadMessages: number;
  liveNow: boolean;
}

export async function fetchPartaBadge(signal?: AbortSignal): Promise<PartaBadge | null> {
  const slice = await requestFriendsLive('/v1/friends/live?view=badge', signal);
  return slice && {
    incomingCount: slice.incomingCount,
    unreadCount: slice.unreadCount,
    unreadMessages: slice.unreadMessages,
    liveNow: slice.activeFriends.length > 0 || slice.myActiveActivity != null,
  };
}

async function requestFriendsLive(path: string, signal?: AbortSignal): Promise<FriendsLiveSlice | null> {
  const res = await requestJson(path, { signal });
  if (!res.ok) {
    if (res.result.code === 'http_404') {
      const dashboard = await fetchFriendsDashboard(signal);
      if (!dashboard) return null;
      return {
        activeFriends: dashboard.activeFriends,
        myActiveActivity: dashboard.myActiveActivity,
        plans: [],
        myPlan: null,
        presence: dashboard.presence,
        myPresence: dashboard.myPresence,
        homePresence: dashboard.homePresence ?? [],
        incomingCount: dashboard.incomingRequests.length,
        unreadCount: dashboard.notifications.length,
        unreadMessages: 0,
        serverTime: null,
      };
    }
    return null;
  }
  return parseFriendsLive(res.data);
}

export function parseFriendsLive(data: Record<string, unknown>): FriendsLiveSlice {
  return {
    activeFriends: Array.isArray(data.active_friends)
      ? (data.active_friends as RawFriendActivity[]).map(parseActivity)
      : [],
    myActiveActivity: data.my_active_activity
      ? parseActivity(data.my_active_activity as RawFriendActivity)
      : null,
    plans: Array.isArray(data.plans)
      ? (data.plans as RawFriendActivity[]).map(parseActivity)
      : [],
    myPlan: data.my_plan ? parseActivity(data.my_plan as RawFriendActivity) : null,
    presence: parsePresenceList(data.presence),
    myPresence: parseMyPresence(data.my_presence),
    homePresence: parseHomePresence(data.home_presence),
    incomingCount: typeof data.incoming_count === 'number' ? data.incoming_count : 0,
    unreadCount: typeof data.unread_count === 'number' ? data.unread_count : 0,
    unreadMessages: typeof data.unread_messages === 'number' ? data.unread_messages : 0,
    serverTime: typeof data.server_time === 'string' ? data.server_time : null,
  };
}

export async function searchFriends(query: string, signal?: AbortSignal): Promise<FriendProfile[] | null> {
  const q = query.trim();
  if (q.length < 2) return [];
  const res = await requestJson(`/v1/friends/search?q=${encodeURIComponent(q)}`, { signal });
  if (!res.ok) return null;
  return Array.isArray(res.data.results)
    ? (res.data.results as RawFriendProfile[]).map(parseProfile)
    : [];
}

/** `accepted`: the target had already asked me, so the server made us friends. */
export type FriendRequestResult = { ok: true; accepted: boolean } | FriendActionError;

export async function sendFriendRequest(params: {
  accountId?: string;
  nickname?: string;
  inviteCode?: string;
}): Promise<FriendRequestResult> {
  // Exactly one path is sent; invite code wins, then account id, then nickname —
  // matching the backend's mutually-exclusive `validate`.
  const body = params.inviteCode
    ? { invite_code: params.inviteCode }
    : params.accountId
      ? { target_account_id: params.accountId }
      : { nickname: params.nickname ?? '' };
  const res = await requestJson('/v1/friends/requests', { method: 'POST', body });
  return res.ok ? { ok: true, accepted: res.data.status === 'accepted' } : res.result;
}

/** My reusable invite code + deep link, minting one if none is active. */
export async function fetchFriendInviteCode(signal?: AbortSignal): Promise<FriendInvite | null> {
  const res = await requestJson('/v1/friends/invite', { signal });
  if (!res.ok) return null;
  const raw = res.data as RawFriendInvite;
  if (typeof raw.code !== 'string' || raw.code.length === 0) return null;
  return {
    code: raw.code,
    url: raw.url ?? '',
    // Older deployed backends returned the unused napivo.app hostname. Build
    // the canonical URL locally so the mobile fix does not depend on deploy
    // ordering; the additive API response remains backwards-compatible.
    webUrl: buildFriendInviteWebUrl(raw.code),
    expiresAt: raw.expires_at ?? '',
  };
}

/** Resolve an invite code to its inviter for the claim screen, without sending. */
export async function resolveInviteCode(
  code: string,
  signal?: AbortSignal,
): Promise<InviteResolveResult> {
  const res = await requestJson(`/v1/friends/invite/${encodeURIComponent(code)}`, { signal });
  if (!res.ok) {
    // A 404 carries whether the code is unknown vs expired via its machine code.
    const expired = res.result.code === 'invite_expired';
    return { valid: false, expired, inviter: null };
  }
  const raw = res.data as RawInviteResolve;
  const stats = raw.public_stats;
  const mutual = raw.mutual_friends;
  const num = (value: unknown) => (typeof value === 'number' && Number.isFinite(value) ? value : 0);
  return {
    valid: raw.valid !== false,
    expired: raw.expired === true,
    inviter: raw.inviter ? parseProfile(raw.inviter) : null,
    publicStats: stats
      ? {
          totalBeers: num(stats.total_beers),
          distinctPubs: num(stats.distinct_pubs),
          mapperLevel: num(stats.mapper_level),
          mapperTitle: typeof stats.mapper_title === 'string' ? stats.mapper_title : '',
          badgeProgress: parseBadgeProgress(stats.badge_progress ?? {}),
        }
      : null,
    ...(mutual
      ? {
          mutualFriends: {
            count: num(mutual.count),
            profiles: Array.isArray(mutual.profiles) ? mutual.profiles.map(parseProfile) : [],
          },
        }
      : {}),
  };
}

/**
 * Create a scheduled plan ("Na čas") — a future pub-activity the party can RSVP
 * to. Live "Teď" broadcasts keep using {@link shareFriendPubActivity}.
 */
export async function createFriendPlan(
  pub: Pub,
  scheduledForISO: string,
  message?: string,
  clientId?: string,
  recipientIds?: string[],
): Promise<FriendActionResult> {
  const targetIds = recipientIds && recipientIds.length > 0 ? recipientIds : undefined;
  const res = await requestJson('/v1/friends/pub-activity', {
    method: 'POST',
    body: {
      client_id: clientId || generateUuidV4(),
      name: pub.name,
      lat: pub.lat,
      lng: pub.lng,
      city: pub.city ?? '',
      external_id: pub.id || '',
      message: message ?? '',
      scheduled_for: scheduledForISO,
      ...(targetIds ? { recipient_ids: targetIds } : {}),
    },
  });
  return res.ok ? { ok: true } : res.result;
}

/** One-tap "Na zdraví" reaction on an activity/feed row. Idempotent upsert. */
export async function reactToActivity(
  activityId: string,
  reaction: ReactionKind = 'cheers',
): Promise<FriendActionResult> {
  const res = await requestJson(
    `/v1/friends/pub-activity/${encodeURIComponent(activityId)}/react`,
    { method: 'POST', body: { reaction } },
  );
  return res.ok ? { ok: true } : res.result;
}

/** Retract my reaction on an activity. Idempotent — a missing row still 2xx. */
export async function clearActivityReaction(activityId: string): Promise<FriendActionResult> {
  const res = await requestJson(
    `/v1/friends/pub-activity/${encodeURIComponent(activityId)}/react`,
    { method: 'DELETE' },
  );
  return res.ok ? { ok: true } : res.result;
}

/** "Na zdraví" to a friend sitting out now, broadcast or not. Idempotent upsert. */
export async function cheerFriend(accountId: string): Promise<{ ok: true; reactions: { cheers: number } } | FriendActionError> {
  const res = await requestJson(`/v1/friends/${encodeURIComponent(accountId)}/cheer`, {
    method: 'POST',
    body: { reaction: 'cheers' },
  });
  if (!res.ok) return res.result;
  return { ok: true, reactions: parseReactions((res.data as { reactions?: RawActivityReactions })?.reactions) };
}

/** Take back my "Na zdraví" to a friend's current sitting. Idempotent. */
export async function clearFriendCheer(accountId: string): Promise<{ ok: true; reactions: { cheers: number } } | FriendActionError> {
  const res = await requestJson(`/v1/friends/${encodeURIComponent(accountId)}/cheer`, { method: 'DELETE' });
  if (!res.ok) return res.result;
  return { ok: true, reactions: parseReactions((res.data as { reactions?: RawActivityReactions })?.reactions) };
}

/** Full friend profile for the pushed route. */
export async function fetchFriendProfile(
  accountId: string,
  signal?: AbortSignal,
): Promise<FriendProfileDetail | null> {
  const res = await requestJson(`/v1/friends/${encodeURIComponent(accountId)}`, { signal });
  if (!res.ok) return null;
  return parseProfileDetail(res.data as RawFriendProfileDetail);
}

/** Block an account: removes the friendship and filters them both ways. */
export async function blockFriend(accountId: string): Promise<FriendActionResult> {
  const res = await requestJson('/v1/friends/blocks', {
    method: 'POST',
    body: { account_id: accountId },
  });
  return res.ok ? { ok: true } : res.result;
}

/** Accounts I blocked; null when the list could not load. */
export async function fetchBlockedAccounts(signal?: AbortSignal): Promise<FriendProfile[] | null> {
  const res = await requestJson('/v1/friends/blocks', { signal });
  if (!res.ok) return null;
  const raw = res.data.blocked;
  return Array.isArray(raw) ? (raw as RawFriendProfile[]).map(parseProfile) : [];
}

/** Lift a block. Does not auto-refriend. Idempotent. */
export async function unblockFriend(accountId: string): Promise<FriendActionResult> {
  const res = await requestJson(`/v1/friends/blocks/${encodeURIComponent(accountId)}`, {
    method: 'DELETE',
  });
  return res.ok ? { ok: true } : res.result;
}

/**
 * Cancel an outgoing pending invite. Reuses the broadened
 * `DELETE /v1/friends/<id>` — the outgoing chip carries the recipient's id.
 */
export async function cancelFriendRequest(recipientAccountId: string): Promise<FriendActionResult> {
  const res = await requestJson(`/v1/friends/${encodeURIComponent(recipientAccountId)}`, {
    method: 'DELETE',
  });
  return res.ok ? { ok: true } : res.result;
}

export async function respondFriendRequest(
  requestId: string,
  action: 'accept' | 'decline',
): Promise<FriendActionResult> {
  const res = await requestJson(`/v1/friends/requests/${encodeURIComponent(requestId)}/${action}`, {
    method: 'POST',
  });
  return res.ok ? { ok: true } : res.result;
}

export async function removeFriend(accountId: string): Promise<FriendActionResult> {
  const res = await requestJson(`/v1/friends/${encodeURIComponent(accountId)}`, { method: 'DELETE' });
  return res.ok ? { ok: true } : res.result;
}

/** A cinknutí sent from a tour: its title and whether the crew is still walking to the pub. */
export interface TourPing {
  title: string;
  heading: boolean;
}

export async function shareFriendPubActivity(
  pub: Pub,
  message?: string,
  clientId?: string,
  recipientIds?: string[],
  startedAt?: string,
  /** From a Tour de pub run: only changes the push wording, the server stores nothing. */
  tour?: TourPing,
  /** Join my live ping at the same pub and tell only the friends new to it. */
  addRecipients?: boolean,
): Promise<{ ok: true; notified?: number | null } | FriendActionError> {
  const now = startedAt ? new Date(startedAt) : new Date();
  const expires = new Date(now.getTime() + 4 * 60 * 60 * 1000);
  const targetIds = recipientIds && recipientIds.length > 0 ? recipientIds : undefined;
  const res = await requestJson('/v1/friends/pub-activity', {
    method: 'POST',
    body: {
      client_id: clientId || generateUuidV4(),
      name: pub.name,
      lat: pub.lat,
      lng: pub.lng,
      city: pub.city ?? '',
      external_id: pub.id || '',
      message: message ?? '',
      started_at: now.toISOString(),
      expires_at: expires.toISOString(),
      ...(targetIds ? { recipient_ids: targetIds } : {}),
      ...(tour ? { tour_title: tour.title, tour_heading: tour.heading } : {}),
      ...(addRecipients ? { add_recipients: true } : {}),
    },
  });
  if (res.ok && res.data.applied === false) {
    // Reopening a timed-out visit may still be queued or in flight. Do not
    // report a silent server no-op as a delivered broadcast.
    return { ok: false, code: 'visit_pending', detail: t.clientErrors.save };
  }
  // Older backends do not say how many friends heard about it.
  return res.ok ? { ok: true, notified: typeof res.data.notified_count === 'number' ? res.data.notified_count : null } : res.result;
}

export async function respondToActivity(
  activityId: string,
  response: ActivityResponseKind,
  /** Goes to the Domluva with the answer, so the host hears both at once. */
  message?: { clientId: string; body: string },
): Promise<FriendActionResult> {
  const res = await requestJson(
    `/v1/friends/pub-activity/${encodeURIComponent(activityId)}/respond`,
    { method: 'POST', body: { response, ...(message ? { message: message.body, message_client_id: message.clientId } : {}) } },
  );
  return res.ok ? { ok: true } : res.result;
}

export async function clearActivityResponse(activityId: string): Promise<FriendActionResult> {
  const res = await requestJson(
    `/v1/friends/pub-activity/${encodeURIComponent(activityId)}/respond`,
    { method: 'DELETE' },
  );
  return res.ok ? { ok: true } : res.result;
}

export async function endFriendPubActivity(activityId: string): Promise<FriendActionResult> {
  const res = await requestJson(`/v1/friends/pub-activity/${encodeURIComponent(activityId)}`, {
    method: 'DELETE',
  });
  return res.ok ? { ok: true } : res.result;
}

export async function updateFriendSettings(
  patch: Partial<FriendSocialSettings>,
): Promise<FriendActionResult> {
  const body: Record<string, unknown> = {};
  if (patch.ghostMode !== undefined) body.ghost_mode = patch.ghostMode;
  if (patch.quietHoursEnabled !== undefined) body.quiet_hours_enabled = patch.quietHoursEnabled;
  if (patch.quietHoursStart !== undefined) body.quiet_hours_start = patch.quietHoursStart;
  if (patch.quietHoursEnd !== undefined) body.quiet_hours_end = patch.quietHoursEnd;
  if (patch.shareDrinksWithParta !== undefined) {
    body.share_drinks_with_parta = patch.shareDrinksWithParta;
  }
  const res = await requestJson('/v1/friends/settings', { method: 'PATCH', body });
  return res.ok ? { ok: true } : res.result;
}

export async function markFriendNotificationsRead(ids?: string[]): Promise<void> {
  await requestJson('/v1/friends/notifications/read', {
    method: 'POST',
    body: ids ? { ids } : {},
  });
}
