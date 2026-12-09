/**
 * Local beer-counting tally ("Počítadlo").
 *
 * The user counts beers while sitting at a pub: each count records WHICH beer
 * and its PRICE. The running session lives here (persisted) so the count and
 * total survive an app restart mid-session, and finished sessions are archived
 * to a capped history.
 *
 * A "session" is one sitting at one pub on one drinking day. It rolls over —
 * archiving the current one and starting a fresh one — when EITHER:
 *   • the pub changes (different geohash-8 cell), OR
 *   • the drinking day changes. The drinking day uses a 04:00 local cutoff so a
 *     beer at 01:30 still belongs to the previous evening's session, not a new
 *     one. We implement this as "local time minus 4 hours, compared by calendar
 *     date" — purely on the device clock, no timezone library.
 *
 * This store is the source of truth for the LOCAL view. Delivery to the backend
 * + the community menu override are handled by the caller (drinksQueue +
 * communityStore), keyed by the same client_id / geohash-8 cell.
 */

import { create } from 'zustand';
import { persist, createJSONStorage } from 'zustand/middleware';
import AsyncStorage from '@react-native-async-storage/async-storage';

import { generateUuidV4 } from '@/data/account';
import {
  normalizeDrinkType,
  normalizePlaceContext,
  type DrinkType,
  type PlaceContext,
  type ServingType,
} from '@/drinks/drinkTypes';

/** Hours to subtract from local time before taking the calendar date, so the
 *  "drinking day" rolls at 04:00 local rather than at midnight. */
const DAY_CUTOFF_HOURS = 4;
/** Keep at most this many finished sessions in history. */
export const MAX_HISTORY = 50;
/** Idle window after which a still-open session auto-completes into history. A
 *  session left untouched this long (since its last counted beer) is treated as
 *  "the evening is over" — we archive it so the counter starts clean. Measured
 *  from the last drink, NOT the session start. */
export const IDLE_TIMEOUT_MS = 3 * 60 * 60 * 1000;

/** Why a session was archived into history. `timeout` marks an auto-completed
 *  evening that the user can still resume (same pub, same drinking day); the
 *  rollover reasons are recorded for completeness and are never resumable. */
export type ArchivedReason = 'timeout' | 'pub-change' | 'day-rollover' | 'manual';

/** A single counted beer. `id` doubles as the drink's client_id (idempotency
 *  key) so the caller can dequeue / undo the exact same event. */
export interface TallyDrink {
  id: string;
  beerName: string;
  /** Missing on persisted v1 rows means beer. */
  drinkType?: DrinkType;
  /** Optional only for drinks outside a pub (price unknown at home); every
   *  pub-counted drink still carries one. */
  priceCzk?: number;
  volumeMl?: number;
  /** How the beer was served (lahváč/plechovka…). Missing means unknown. */
  servingType?: ServingType;
  /** ISO-8601 timestamp of when it was counted. */
  at: string;
  /** Delivery state. Pending drinks may still be removed from the queue;
   *  `rejected` means the server refused the payload, so it only lives here
   *  until the user fixes or removes it. */
  syncStatus?: 'pending' | 'sent' | 'rejected';
  /** Wire path of the first field the server refused (e.g. `beer.volume_ml`),
   *  kept only while rejected. Read it through rejectedFieldOf(). */
  rejectedField?: string;
  /** Copied from the account's server history after sign-in. The server
   *  already has it, so history uploads must never send it again. */
  restored?: true;
}

/** One sitting at one place on one drinking day. Usually a pub; an outside
 *  evening ("mimo hospodu") uses a synthetic `ctx:*` pubKey, a display label in
 *  pubName and carries its placeContext explicitly. */
export interface TallySession {
  /** Stable per-session id, generated once when the session is opened. It is the
   *  idempotency key for the /v1/pub-visits sync (a "visit" = one evening), so a
   *  re-sent visit upsert never duplicates the record server-side. */
  clientId: string;
  /** geohash-8 cell of the pub — the durable physical-place key. */
  pubKey: string;
  pubName: string;
  /** Confirmed pub metadata used by the private visit history/map. */
  pubCity?: string;
  pubExternalId?: string;
  /** Where the evening happens. Missing on persisted sessions means `pub`. */
  placeContext?: PlaceContext;
  /** ISO-8601 timestamp of when the session started (first drink). */
  startedAt: string;
  drinks: TallyDrink[];
  /** Set only on archived (history) sessions — why the evening was closed. The
   *  live `current` session never carries it. Drives the resume affordance. */
  archivedReason?: ArchivedReason;
  /** Explicit departure, persisted separately from the last counted drink. */
  closedAt?: string;
  /** Last close/resume revision, so retries cannot reopen a finished visit. */
  visitUpdatedAt?: string;
}

/** The minimal place identity a count needs. */
export interface TallyPub {
  pubKey: string;
  pubName: string;
  pubCity?: string;
  pubExternalId?: string;
  /** Missing means pub. */
  placeContext?: PlaceContext;
}

/** The beer being counted. */
export interface TallyBeerInput {
  id: string;
  beerName: string;
  drinkType?: DrinkType;
  /** Optional only outside a pub. */
  priceCzk?: number;
  volumeMl?: number;
  servingType?: ServingType;
  /** ISO timestamp; defaults to now. */
  at?: string;
}

/** The editable details of a counted drink. */
export interface DrinkFix {
  beerName: string;
  drinkType: DrinkType;
  priceCzk?: number;
  volumeMl?: number;
  servingType?: ServingType;
}

export interface RemovedDrinkResult {
  drinkId: string;
  sessionClientId: string;
  remainingDrinks: number;
}

export interface MovedDrinkResult {
  /** The evening the drink left, as it is now; null when it was dropped for being empty. */
  from: TallySession | null;
  fromClientId: string;
  to: TallySession;
}

interface TallyState {
  current: TallySession | null;
  history: TallySession[];
  /** The account whose server history this diary already took over. Wiping the
   *  private data resets it, so the next sign-in restores the diary again. */
  restoredAccountId: string | null;
  /**
   * Count one beer at `pub`. Starts a new session when there is none, when the
   * pub changed, or when the drinking day rolled over (04:00 cutoff) — archiving
   * the previous session into history first.
   */
  addDrink: (pub: TallyPub, beer: TallyBeerInput) => void;
  /**
   * File a BACKDATED drink into a past evening without ever touching the live
   * `current` session. The drink lands in the archived history session that
   * matches the pub + drinking-day of its timestamp; if none exists a fresh
   * archived session is created. Returns the session the drink landed in (so the
   * caller can sync the right visit). Used when a backdated timestamp would
   * otherwise roll over and clobber the active evening.
   */
  addBackdatedDrink: (pub: TallyPub, beer: TallyBeerInput) => TallySession;
  /**
   * Append a missed drink to one exact existing evening without reopening it or
   * routing by pub/day. The stable session clientId matters when somebody left
   * and later returned to the same pub on the same drinking day.
   */
  addDrinkToSession: (sessionClientId: string, beer: TallyBeerInput) => TallySession | null;
  /**
   * Remove the most recently counted drink from the current session and return
   * its id (so the caller can also remove the queued payload). Returns null when
   * there is nothing to undo. Empties the session object if it was the last
   * drink (the pub stays pinned by the UI, not by the store).
   */
  undoLast: (expectedId?: string) => string | null;
  /**
   * Remove a specific drink (by id) from the current session, wherever it sits
   * in the list — used by the per-beer minus button, where the beer being
   * decremented is not necessarily the most recently counted one. Returns the
   * removed id, or null when no drink matched. A no-op on the empty session.
   */
  removeDrink: (id: string) => string | null;
  /**
   * Remove a specific drink from the selected evening, including archived
   * history sessions. Empty archived evenings are dropped; an empty current
   * session remains pinned until normal counter/session cleanup.
   */
  removeDrinkFromSession: (startedAt: string, drinkId: string) => RemovedDrinkResult | null;
  /** Rename one logged beer in the selected evening. Used for typo fixes. */
  updateDrinkNameInSession: (startedAt: string, drinkId: string, beerName: string) => boolean;
  /**
   * Move one logged drink to another pub and/or time. It joins the evening of
   * that pub and drinking day (the live one when it matches), else a new
   * finished evening. The live evening is never closed or switched by it.
   */
  moveDrinkInSession: (startedAt: string, drinkId: string, pub: TallyPub, at: string) => MovedDrinkResult | null;
  /** Take the server's beer names, by drink ID, for drinks still named `from`.
   *  Returns how many drinks changed. */
  adoptServerBeerNames: (names: ReadonlyMap<string, { from: string; to: string }>) => number;
  /** Mark a drink as no longer queued, so the UI does not offer a local-only undo.
   *  A rejected drink stays rejected until it is fixed. */
  markDrinkSynced: (id: string) => void;
  /** The server refused this drink for good; keep it and flag it for fixing. */
  markDrinkRejected: (id: string, field?: string) => void;
  /** Replace a rejected drink's details and mark it pending for a new send. */
  fixDrinkInSession: (startedAt: string, drinkId: string, fix: DrinkFix) => boolean;
  /** The pub was renamed from the mapping hub — keep the live session's display
   *  name in step. Archived evenings keep the name they were logged under. */
  renameCurrentPub: (pubKey: string, pubName: string) => void;
  /**
   * Close the current session explicitly, archiving it into history with the
   * given reason ('manual' for the user's "Dopito", 'timeout' for the idle
   * sweeper). A no-op on an empty/absent session — except it clears an empty
   * pinned session object so the counter resets cleanly.
   */
  archiveCurrent: (reason: ArchivedReason) => void;
  /**
   * Auto-complete the current session IFF it has gone idle (no drink within
   * IDLE_TIMEOUT_MS). Archives it with reason 'timeout' so it stays resumable.
   * Returns true when it archived. Safe to call on launch/foreground.
   */
  maybeAutoArchive: (nowMs?: number) => boolean;
  /**
   * Bring the most recently auto-completed evening back to `current` so counting
   * continues the SAME session (same clientId → same backend visit). Only the
   * newest history entry qualifies, and only when it was archived by timeout,
   * sits at `pubKey`, and is still the same drinking day. Returns true on resume.
   */
  resumeLast: (pubKey: string, nowMs?: number) => boolean;
  /** Wipe the current session AND history (e.g. a "start over" affordance). */
  reset: () => void;
}

/** The drinking-day key for an instant: local date shifted back by the cutoff.
 *  Returns `YYYY-MM-DD` in device-local time. Exported for tests. */
export function drinkingDayKey(at: Date): string {
  const shifted = new Date(at.getTime() - DAY_CUTOFF_HOURS * 60 * 60 * 1000);
  const y = shifted.getFullYear();
  const m = String(shifted.getMonth() + 1).padStart(2, '0');
  const d = String(shifted.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

/** Drinking day of a sitting, from its earliest drink or its start. */
export function sessionDayKey(session: TallySession): string {
  const startedMs = Date.parse(session.startedAt);
  const firstMs = Math.min(...session.drinks.map((drink) => Date.parse(drink.at)).filter(Number.isFinite), startedMs);
  return drinkingDayKey(new Date(Number.isFinite(firstMs) ? firstMs : startedMs));
}

/** Every sitting of the night still going, oldest first: the live sitting's drinking day, else today's. */
export function tonightSittings(current: TallySession | null, history: readonly TallySession[], nowMs = Date.now()): TallySession[] {
  const live = current && current.drinks.length > 0 ? current : null;
  const day = live ? sessionDayKey(live) : drinkingDayKey(new Date(nowMs));
  const sittings = history.filter((session) => session.drinks.length > 0 && sessionDayKey(session) === day);
  if (live) sittings.push(live);
  return sittings.sort((a, b) => Date.parse(a.startedAt) - Date.parse(b.startedAt));
}

/** True when a new drink at `at` belongs to a different session than `session`
 *  (different pub or a rolled-over drinking day). Exported for tests. */
export function shouldStartNewSession(
  session: TallySession | null,
  pubKey: string,
  at: Date,
): boolean {
  if (!session) return true;
  if (session.pubKey !== pubKey) return true;
  return drinkingDayKey(new Date(session.startedAt)) !== drinkingDayKey(at);
}

/**
 * Routing predicate for a backdated drink: true when its timestamp belongs to an
 * EARLIER drinking day than `now` — a genuinely past evening that must be filed
 * into history (via addBackdatedDrink) rather than started or appended as the
 * live session. Same-drinking-day backdates ("před hodinou") route through the
 * normal addDrink path. Independent of whether a `current` session exists — a
 * backdate to yesterday with no live session must still NOT become `current`.
 * Pure + exported for unit tests.
 */
export function isPastEveningBackdate(at: string, now: Date = new Date()): boolean {
  return drinkingDayKey(new Date(at)) !== drinkingDayKey(now);
}

/** Order evenings newest-first by start time. Backdated drinks can insert an
 *  older evening into history, so the newest-first invariant must be re-sorted
 *  rather than assumed from front-insertion. */
export function sortSessionsNewestFirst(sessions: TallySession[]): TallySession[] {
  return sessions.slice().sort((a, b) => Date.parse(b.startedAt) - Date.parse(a.startedAt));
}

/** Ensure a persisted session carries a stable `clientId`, minting one when an
 *  older build wrote it without (v0 → v1). Exported for unit tests. */
function ensureSessionClientId(session: TallySession | null): TallySession | null {
  if (!session) return null;
  if (typeof session.clientId === 'string' && session.clientId) return session;
  return { ...session, clientId: generateUuidV4() };
}

/**
 * Migrate persisted tally state to the current shape. v0 sessions predate the
 * per-session `clientId` used as the /v1/pub-visits idempotency key, so v1
 * backfills one for the current session and every archived session. Exported so
 * the migration is unit-testable in isolation.
 */
export function migrateTally(persisted: unknown, version: number): TallyState {
  const base = (persisted ?? {}) as Partial<TallyState>;
  if (version >= 1) return base as TallyState;

  const current = ensureSessionClientId((base.current as TallySession | null) ?? null);
  const history = Array.isArray(base.history)
    ? (base.history as TallySession[])
        .map((session) => ensureSessionClientId(session))
        .filter((session): session is TallySession => session != null)
    : [];

  return { ...(base as TallyState), current, history };
}

function syncSessionLifecycle(session: TallySession): void {
  // visitsSync reads this store too; resolve it only after the store exists.
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { syncVisit } = require('@/data/visitsSync') as typeof import('@/data/visitsSync');
  syncVisit(session);
}

function closeSession(session: TallySession, reason: ArchivedReason, nowMs = Date.now()): TallySession {
  const closedAt = new Date(Math.max(nowMs, sessionLastActivityMs(session))).toISOString();
  const archived = { ...session, archivedReason: reason, closedAt, visitUpdatedAt: closedAt };
  syncSessionLifecycle(archived);
  scheduleNightAutopublish(archived, reason);
  return archived;
}

type SessionClosedListener = (session: TallySession, reason: ArchivedReason) => void;
let sessionClosedListener: SessionClosedListener | null = null;

/** One listener for closed evenings (night auto-publish); returns the unsubscribe. */
export function onTallySessionClosed(listener: SessionClosedListener): () => void {
  sessionClosedListener = listener;
  return () => {
    if (sessionClosedListener === listener) sessionClosedListener = null;
  };
}

/** Runs after the archiving set() commits, so the night includes this sitting. */
function scheduleNightAutopublish(session: TallySession, reason: ArchivedReason): void {
  const listener = sessionClosedListener;
  if (!listener) return;
  queueMicrotask(() => {
    try {
      listener(session, reason);
    } catch {
      // Publishing is optional; closing the evening must never fail because of it.
    }
  });
}

/** Set one drink's delivery state wherever it lives. A drink the server
 *  rejected is only un-rejected by fixDrinkInSession, so a late "no longer
 *  queued" signal can never make it look delivered. */
function setDrinkSyncStatus(
  state: TallyState,
  id: string,
  status: 'sent' | 'rejected',
  rejectedField?: string,
): Partial<TallyState> {
  let changed = false;
  const mark = (session: TallySession): TallySession => {
    const drinks = session.drinks.map((drink) => {
      if (drink.id !== id) return drink;
      if (status === 'sent' && drink.syncStatus !== 'pending' && drink.syncStatus !== undefined) {
        return drink;
      }
      if (status === 'rejected' && drink.syncStatus === 'rejected' && drink.rejectedField === rejectedField) {
        return drink;
      }
      changed = true;
      const next: TallyDrink = { ...drink, syncStatus: status };
      delete next.rejectedField;
      if (status === 'rejected' && rejectedField) next.rejectedField = rejectedField;
      return next;
    });
    return changed ? { ...session, drinks } : session;
  };

  if (state.current) {
    const current = mark(state.current);
    if (changed) return { current };
  }
  const history = state.history.map((session) => (changed ? session : mark(session)));
  return changed ? { history } : state;
}

/** The refused field of a rejected drink; malformed persisted values read as unknown. */
export function rejectedFieldOf(drink: TallyDrink): string | undefined {
  return drink.syncStatus === 'rejected' && typeof drink.rejectedField === 'string'
    ? drink.rejectedField
    : undefined;
}

export const useTallyStore = create<TallyState>()(
  persist(
    (set, get) => ({
      current: null,
      history: [],
      restoredAccountId: null,

      addDrink: (pub, beer) =>
        set((state) => {
          const at = beer.at ?? new Date().toISOString();
          const atDate = new Date(at);
          const drink: TallyDrink = {
            id: beer.id,
            beerName: beer.beerName,
            at,
            syncStatus: 'pending',
          };
          if (typeof beer.priceCzk === 'number') drink.priceCzk = beer.priceCzk;
          if (beer.drinkType && beer.drinkType !== 'beer') drink.drinkType = beer.drinkType;
          if (typeof beer.volumeMl === 'number') drink.volumeMl = beer.volumeMl;
          if (beer.servingType && beer.servingType !== 'unknown') drink.servingType = beer.servingType;

          const rollover = shouldStartNewSession(state.current, pub.pubKey, atDate);

          if (rollover) {
            // Archive a non-empty current session before opening a fresh one,
            // tagging WHY it closed (a different pub vs the drinking day rolling
            // over) so it is distinguishable from a resumable timeout archive.
            const reason: ArchivedReason =
              state.current && state.current.pubKey !== pub.pubKey ? 'pub-change' : 'day-rollover';
            const history =
              state.current && state.current.drinks.length > 0
                ? [closeSession(state.current, reason), ...state.history].slice(0, MAX_HISTORY)
                : state.history;
            return {
              current: {
                clientId: generateUuidV4(),
                pubKey: pub.pubKey,
                pubName: pub.pubName,
                ...(pub.pubCity ? { pubCity: pub.pubCity } : {}),
                ...(pub.pubExternalId ? { pubExternalId: pub.pubExternalId } : {}),
                ...(pub.placeContext && pub.placeContext !== 'pub'
                  ? { placeContext: pub.placeContext }
                  : {}),
                startedAt: at,
                drinks: [drink],
              },
              history,
            };
          }

          // Same session → append. Refresh the pub name in case it was edited.
          // A same-day backdate can predate the session start — keep startedAt
          // as the evening's earliest drink (mirrors addBackdatedDrink).
          const session = state.current as TallySession;
          const startedAt =
            Date.parse(at) < Date.parse(session.startedAt) ? at : session.startedAt;
          return {
            current: {
              ...session,
              pubName: pub.pubName,
              ...(pub.pubCity ? { pubCity: pub.pubCity } : {}),
              ...(pub.pubExternalId ? { pubExternalId: pub.pubExternalId } : {}),
              startedAt,
              drinks: [...session.drinks, drink],
            },
          };
        }),

      addBackdatedDrink: (pub, beer) => {
        const box: { session: TallySession | null } = { session: null };
        set((state) => {
          const at = beer.at ?? new Date().toISOString();
          const atDate = new Date(at);
          const drink: TallyDrink = {
            id: beer.id,
            beerName: beer.beerName,
            at,
            syncStatus: 'pending',
          };
          if (typeof beer.priceCzk === 'number') drink.priceCzk = beer.priceCzk;
          if (beer.drinkType && beer.drinkType !== 'beer') drink.drinkType = beer.drinkType;
          if (typeof beer.volumeMl === 'number') drink.volumeMl = beer.volumeMl;
          if (beer.servingType && beer.servingType !== 'unknown') drink.servingType = beer.servingType;

          const dayKey = drinkingDayKey(atDate);
          // Append to the archived evening at the same pub + drinking day, if any.
          let matched = false;
          const history = state.history.map((session) => {
            if (matched || session.pubKey !== pub.pubKey) return session;
            if (drinkingDayKey(new Date(session.startedAt)) !== dayKey) return session;
            matched = true;
            // Keep startedAt as the evening's earliest drink.
            const startedAt =
              Date.parse(at) < Date.parse(session.startedAt) ? at : session.startedAt;
            const updated: TallySession = {
              ...session,
              pubName: pub.pubName,
              ...(pub.pubCity ? { pubCity: pub.pubCity } : {}),
              ...(pub.pubExternalId ? { pubExternalId: pub.pubExternalId } : {}),
              startedAt,
              drinks: [...session.drinks, drink],
            };
            box.session = updated;
            return updated;
          });

          if (matched) {
            return { history: sortSessionsNewestFirst(history) };
          }

          // No matching evening → open a fresh archived one for that night.
          const created: TallySession = {
            clientId: generateUuidV4(),
            pubKey: pub.pubKey,
            pubName: pub.pubName,
            ...(pub.pubCity ? { pubCity: pub.pubCity } : {}),
            ...(pub.pubExternalId ? { pubExternalId: pub.pubExternalId } : {}),
            ...(pub.placeContext && pub.placeContext !== 'pub'
              ? { placeContext: pub.placeContext }
              : {}),
            startedAt: at,
            drinks: [drink],
            archivedReason: 'manual',
          };
          box.session = created;
          return {
            history: sortSessionsNewestFirst([created, ...state.history]).slice(0, MAX_HISTORY),
          };
        });
        return box.session as TallySession;
      },

      addDrinkToSession: (sessionClientId, beer) => {
        const box: { session: TallySession | null } = { session: null };
        set((state) => {
          const at = beer.at ?? new Date().toISOString();
          const drink: TallyDrink = {
            id: beer.id,
            beerName: beer.beerName,
            at,
            syncStatus: 'pending',
          };
          if (typeof beer.priceCzk === 'number') drink.priceCzk = beer.priceCzk;
          if (beer.drinkType && beer.drinkType !== 'beer') drink.drinkType = beer.drinkType;
          if (typeof beer.volumeMl === 'number') drink.volumeMl = beer.volumeMl;
          if (beer.servingType && beer.servingType !== 'unknown') drink.servingType = beer.servingType;

          if (state.current?.clientId === sessionClientId) {
            const updated = { ...state.current, drinks: [...state.current.drinks, drink] };
            box.session = updated;
            return { current: updated };
          }

          let changed = false;
          const history = state.history.map((session) => {
            if (changed || session.clientId !== sessionClientId) return session;
            changed = true;
            const updated = { ...session, drinks: [...session.drinks, drink] };
            box.session = updated;
            return updated;
          });
          return changed ? { history } : state;
        });
        return box.session;
      },

      undoLast: (expectedId) => {
        let removedId: string | null = null;
        set((state) => {
          if (!state.current || state.current.drinks.length === 0) return state;
          const drinks = state.current.drinks.slice();
          if (expectedId && drinks[drinks.length - 1]?.id !== expectedId) return state;
          const removed = drinks.pop();
          removedId = removed?.id ?? null;
          return { current: { ...state.current, drinks } };
        });
        return removedId;
      },

      removeDrink: (id) => {
        let removedId: string | null = null;
        set((state) => {
          if (!state.current) return state;
          const drinks = state.current.drinks.filter((drink) => {
            if (drink.id === id && removedId === null) {
              removedId = id;
              return false;
            }
            return true;
          });
          if (removedId === null) return state;
          return { current: { ...state.current, drinks } };
        });
        return removedId;
      },

      removeDrinkFromSession: (startedAt, drinkId) => {
        let result: RemovedDrinkResult | null = null;
        set((state) => {
          if (state.current?.startedAt === startedAt && state.current.drinks.some((drink) => drink.id === drinkId)) {
            let removed = false;
            const drinks = state.current.drinks.filter((drink) => {
              if (!removed && drink.id === drinkId) {
                removed = true;
                return false;
              }
              return true;
            });
            if (!removed) return state;
            result = {
              drinkId,
              sessionClientId: state.current.clientId,
              remainingDrinks: drinks.length,
            };
            return { current: { ...state.current, drinks } };
          }

          let changed = false;
          const history = state.history.flatMap((session) => {
            if (session.startedAt !== startedAt) return [session];
            let removed = false;
            const drinks = session.drinks.filter((drink) => {
              if (!removed && drink.id === drinkId) {
                removed = true;
                return false;
              }
              return true;
            });
            if (!removed) return [session];
            changed = true;
            result = {
              drinkId,
              sessionClientId: session.clientId,
              remainingDrinks: drinks.length,
            };
            return drinks.length > 0 ? [{ ...session, drinks }] : [];
          });
          if (!changed) return state;
          return { history };
        });
        return result;
      },

      updateDrinkNameInSession: (startedAt, drinkId, beerName) => {
        const trimmed = beerName.trim();
        if (!trimmed) return false;
        let changed = false;
        set((state) => {
          if (state.current?.startedAt === startedAt && state.current.drinks.some((drink) => drink.id === drinkId)) {
            const drinks = state.current.drinks.map((drink) => {
              if (drink.id !== drinkId) return drink;
              if (drink.beerName === trimmed) return drink;
              changed = true;
              return { ...drink, beerName: trimmed };
            });
            return changed ? { current: { ...state.current, drinks } } : state;
          }

          const history = state.history.map((session) => {
            if (session.startedAt !== startedAt) return session;
            const drinks = session.drinks.map((drink) => {
              if (drink.id !== drinkId) return drink;
              if (drink.beerName === trimmed) return drink;
              changed = true;
              return { ...drink, beerName: trimmed };
            });
            return changed ? { ...session, drinks } : session;
          });
          return changed ? { history } : state;
        });
        return changed;
      },

      moveDrinkInSession: (startedAt, drinkId, pub, at) => {
        let result: MovedDrinkResult | null = null;
        set((state) => {
          const live = state.current;
          const source = [live, ...state.history].find(
            (session): session is TallySession =>
              !!session && session.startedAt === startedAt && session.drinks.some((drink) => drink.id === drinkId),
          );
          const original = source?.drinks.find((drink) => drink.id === drinkId);
          if (!source || !original) return state;
          const moved: TallyDrink = { ...original, at };
          const day = drinkingDayKey(new Date(at));
          const fits = (session: TallySession) =>
            session.pubKey === pub.pubKey && drinkingDayKey(new Date(session.startedAt)) === day;
          const withMoved = (session: TallySession, drinks: TallyDrink[]): TallySession => ({
            ...session,
            startedAt: Date.parse(at) < Date.parse(session.startedAt) ? at : session.startedAt,
            drinks,
          });

          if (fits(source)) {
            const updated = withMoved(source, source.drinks.map((drink) => (drink.id === drinkId ? moved : drink)));
            result = { from: updated, fromClientId: source.clientId, to: updated };
            if (source === live) return { current: updated };
            return { history: sortSessionsNewestFirst(state.history.map((session) => (session === source ? updated : session))) };
          }

          const left = { ...source, drinks: source.drinks.filter((drink) => drink.id !== drinkId) };
          let current = source === live ? left : live;
          let history = state.history.flatMap((session) =>
            session !== source ? [session] : left.drinks.length > 0 ? [left] : [],
          );
          let to: TallySession;
          const match = current && current.drinks.length > 0 && fits(current) ? current : history.find(fits);
          if (match) {
            to = withMoved(match, [...match.drinks, moved]);
            if (match === current) current = to;
            else history = history.map((session) => (session === match ? to : session));
          } else {
            to = {
              clientId: generateUuidV4(),
              pubKey: pub.pubKey,
              pubName: pub.pubName,
              ...(pub.pubCity ? { pubCity: pub.pubCity } : {}),
              ...(pub.pubExternalId ? { pubExternalId: pub.pubExternalId } : {}),
              ...(pub.placeContext && pub.placeContext !== 'pub' ? { placeContext: pub.placeContext } : {}),
              startedAt: at,
              drinks: [moved],
              archivedReason: 'manual',
            };
            history = [...history, to];
          }
          result = { from: source === live || left.drinks.length > 0 ? left : null, fromClientId: source.clientId, to };
          return { current, history: sortSessionsNewestFirst(history) };
        });
        return result;
      },

      adoptServerBeerNames: (names) => {
        let adopted = 0;
        if (names.size === 0) return adopted;
        set((state) => {
          const adopt = (session: TallySession): TallySession => {
            let changed = false;
            const drinks = session.drinks.map((drink) => {
              const name = names.get(drink.id);
              if (!name || drink.beerName !== name.from || normalizeDrinkType(drink.drinkType) !== 'beer') {
                return drink;
              }
              changed = true;
              adopted += 1;
              return { ...drink, beerName: name.to };
            });
            return changed ? { ...session, drinks } : session;
          };
          const current = state.current ? adopt(state.current) : null;
          const history = state.history.map(adopt);
          return adopted > 0 ? { current, history } : state;
        });
        return adopted;
      },

      markDrinkSynced: (id) =>
        set((state) => setDrinkSyncStatus(state, id, 'sent')),

      markDrinkRejected: (id, field) =>
        set((state) => setDrinkSyncStatus(state, id, 'rejected', field)),

      fixDrinkInSession: (startedAt, drinkId, fix) => {
        const beerName = fix.beerName.trim();
        if (!beerName) return false;
        let changed = false;
        const apply = (session: TallySession): TallySession => {
          if (session.startedAt !== startedAt) return session;
          const drinks = session.drinks.map((drink) => {
            if (drink.id !== drinkId) return drink;
            changed = true;
            const next: TallyDrink = {
              id: drink.id,
              beerName,
              at: drink.at,
              syncStatus: 'pending',
            };
            if (fix.drinkType !== 'beer') next.drinkType = fix.drinkType;
            if (typeof fix.priceCzk === 'number') next.priceCzk = fix.priceCzk;
            if (typeof fix.volumeMl === 'number') next.volumeMl = fix.volumeMl;
            if (fix.servingType) next.servingType = fix.servingType;
            return next;
          });
          return changed ? { ...session, drinks } : session;
        };
        set((state) => {
          if (state.current?.startedAt === startedAt && state.current.drinks.some((drink) => drink.id === drinkId)) {
            const current = apply(state.current);
            return changed ? { current } : state;
          }
          const history = state.history.map(apply);
          return changed ? { history } : state;
        });
        return changed;
      },

      renameCurrentPub: (pubKey, pubName) =>
        set((state) => {
          const trimmed = pubName.trim();
          if (!state.current || state.current.pubKey !== pubKey || !trimmed) return state;
          if (state.current.pubName === trimmed) return state;
          return { current: { ...state.current, pubName: trimmed } };
        }),

      archiveCurrent: (reason) =>
        set((state) => {
          if (!state.current) return state;
          // An empty pinned session is not an evening — just drop it.
          if (state.current.drinks.length === 0) return { current: null };
          const archived = closeSession(state.current, reason);
          return { current: null, history: [archived, ...state.history].slice(0, MAX_HISTORY) };
        }),

      maybeAutoArchive: (nowMs = Date.now()) => {
        // Runs on every foreground. Bail out before set(): persist rewrites the
        // whole tally blob on every set, even one that returns the same state.
        const pending = get().current;
        if (!pending || pending.drinks.length === 0) return false;
        if (nowMs - sessionLastActivityMs(pending) < IDLE_TIMEOUT_MS) return false;
        let archived = false;
        set((state) => {
          if (!state.current || state.current.drinks.length === 0) return state;
          if (nowMs - sessionLastActivityMs(state.current) < IDLE_TIMEOUT_MS) return state;
          archived = true;
          const arch = closeSession(state.current, 'timeout', nowMs);
          return { current: null, history: [arch, ...state.history].slice(0, MAX_HISTORY) };
        });
        return archived;
      },

      resumeLast: (pubKey, nowMs = Date.now()) => {
        let resumed = false;
        set((state) => {
          // A live session takes priority — never clobber an in-progress evening.
          if (state.current && state.current.drinks.length > 0) return state;
          const last = state.history[0];
          if (!last || last.archivedReason !== 'timeout' || last.pubKey !== pubKey) return state;
          // Only the same drinking day: across the 04:00 cutoff it's a new evening,
          // and reopening it would make the next drink immediately roll it over.
          if (drinkingDayKey(new Date(last.startedAt)) !== drinkingDayKey(new Date(nowMs))) {
            return state;
          }
          resumed = true;
          const { archivedReason: _omit, closedAt: _closedAt, ...openSession } = last;
          const restored = { ...openSession, visitUpdatedAt: new Date(nowMs).toISOString() };
          syncSessionLifecycle(restored);
          return { current: restored, history: state.history.slice(1) };
        });
        return resumed;
      },

      reset: () =>
        set((state) => {
          // Wiping local evenings must also retract them from the backend. We
          // collect every session's clientId and enqueue a visit delete for each.
          // The delete helper is required lazily to avoid a static import cycle
          // (visitsSync imports this store); it is fire-and-forget + never throws.
          const sessions = state.current ? [state.current, ...state.history] : state.history;
          const clientIds = sessions
            .map((session) => session.clientId)
            .filter((id): id is string => typeof id === 'string' && id.length > 0);
          if (clientIds.length > 0) {
            try {
              // eslint-disable-next-line @typescript-eslint/no-require-imports
              const { deleteVisitByClientId } = require('@/data/visitsSync') as {
                deleteVisitByClientId: (clientId: string) => void;
              };
              for (const id of clientIds) deleteVisitByClientId(id);
            } catch {
              // Sync module unavailable (e.g. under a test harness) — local wipe
              // still proceeds; the backend reconciles on the next launch.
            }
          }
          return { current: null, history: [] };
        }),
    }),
    {
      name: 'na-pivo-tally',
      version: 1,
      storage: createJSONStorage(() => AsyncStorage),
      partialize: (state) => ({
        current: state.current,
        history: state.history,
        restoredAccountId: state.restoredAccountId,
      }),
      migrate: migrateTally,
    },
  ),
);

/** Number of beer-category drinks. Legacy rows without a type are beer. */
export function sessionCount(session: TallySession | null): number {
  return session?.drinks.filter((drink) => normalizeDrinkType(drink.drinkType) === 'beer').length ?? 0;
}

/** True for an evening made only of drinks restored from the server, which
 *  the server already has in full. */
export function sessionIsRestoredOnly(session: TallySession): boolean {
  return session.drinks.length > 0 && session.drinks.every((drink) => drink.restored === true);
}

/** All logged items, used for session lifecycle rather than beer stats. */
export function sessionDrinkCount(session: TallySession | null): number {
  return session?.drinks.length ?? 0;
}

export function sessionDrinkTypeCounts(session: TallySession | null): Record<DrinkType, number> {
  const counts: Record<DrinkType, number> = { beer: 0, soft_drink: 0, shot: 0, wine: 0 };
  for (const drink of session?.drinks ?? []) counts[normalizeDrinkType(drink.drinkType)] += 1;
  return counts;
}

/** Total spent (CZK) in the current session. Drinks without a price (possible
 *  outside a pub) simply don't add — unknown stays unknown, never 0. */
export function sessionTotalCzk(session: TallySession | null): number {
  return (
    session?.drinks.reduce(
      (sum, d) => sum + (typeof d.priceCzk === 'number' ? d.priceCzk : 0),
      0,
    ) ?? 0
  );
}

/** The session's place context, defaulting persisted pre-feature rows to pub. */
export function sessionPlaceContext(session: TallySession | null): PlaceContext {
  return normalizePlaceContext(session?.placeContext);
}

/**
 * All drinking evenings, newest-first, as a single list — the read model behind
 * "Moje piva". The live `current` session is NOT in `history` until it rolls
 * over, so we prepend it (only when it actually holds drinks; an empty pinned
 * session is not an evening). Pure + non-mutating so the screen and tests can
 * rely on it without touching counter behavior.
 */
export function allSessionsNewestFirst(
  current: TallySession | null,
  history: TallySession[],
): TallySession[] {
  if (current && current.drinks.length > 0) return [current, ...history];
  return history;
}

/** Find an evening by its `startedAt` (the stable per-session identity used for
 *  routing to a detail screen). Searches the live session first, then history. */
export function findSessionByStart(
  current: TallySession | null,
  history: TallySession[],
  startedAt: string,
): TallySession | null {
  return allSessionsNewestFirst(current, history).find((s) => s.startedAt === startedAt) ?? null;
}

/** Epoch-ms of the session's last activity: the latest counted beer, falling
 *  back to the session start when (defensively) it holds no drinks. */
export function sessionLastActivityMs(session: TallySession): number {
  let maxMs = Date.parse(session.startedAt);
  for (const drink of session.drinks) {
    const ms = Date.parse(drink.at);
    if (Number.isFinite(ms) && ms > maxMs) maxMs = ms;
  }
  return Number.isFinite(maxMs) ? maxMs : 0;
}

/**
 * The evening the counter can offer to resume at `pubKey`, or null. It is the
 * newest history session, but only when it was auto-completed by timeout, sits
 * at the same pub, and falls on the current drinking day — i.e. "you stepped
 * away and came back to the same place tonight". A live session suppresses it.
 */
export function resumableSession(
  current: TallySession | null,
  history: TallySession[],
  pubKey: string,
  nowMs: number = Date.now(),
): TallySession | null {
  if (current && current.drinks.length > 0) return null;
  const last = history[0];
  if (!last || last.archivedReason !== 'timeout' || last.pubKey !== pubKey) return null;
  if (drinkingDayKey(new Date(last.startedAt)) !== drinkingDayKey(new Date(nowMs))) return null;
  return last;
}

/** Per-beer counts in the current session, keyed by normalized name + volume —
 *  used to show a "×3" badge on each menu card. Key shape: `name|volume`. */
export function sessionBeerCounts(session: TallySession | null): Map<string, number> {
  const counts = new Map<string, number>();
  if (!session) return counts;
  for (const drink of session.drinks) {
    if (normalizeDrinkType(drink.drinkType) !== 'beer') continue;
    const key = `${drink.beerName.trim().toLowerCase()}|${drink.volumeMl ?? ''}`;
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  return counts;
}

/** Resolve once the persisted tally has loaded, so a write cannot land on the
 *  empty initial state and be overwritten by hydration. */
export async function whenTallyHydrated(): Promise<void> {
  const persist = useTallyStore.persist;
  if (persist.hasHydrated()) return;

  await new Promise<void>((resolve) => {
    const unsubscribe = persist.onFinishHydration(() => {
      unsubscribe();
      resolve();
    });

    if (persist.hasHydrated()) {
      unsubscribe();
      resolve();
    } else {
      void persist.rehydrate();
    }
  });
}
