/**
 * Lightweight, in-memory Parta signal bus.
 *
 * Two consumers read this store WITHOUT touching the heavier friends dashboard:
 *   - The tab layout badges Parta from `pendingRequests` / `unread` /
 *     `liveNow` (a count for pending requests and new messages, else an empty badge).
 *   - PartaScreen consumes `pendingRefresh` (+ optional `focusTarget`) to force
 *     a reload when a push tap or invite claim needs fresh data.
 *
 * Not persisted — it mirrors live server state and is repopulated on every
 * dashboard/live fetch and on foreground push receipts.
 */

import { create } from 'zustand';

/** Optional row to scroll to / highlight after a push-driven refresh. */
export interface PartaFocusTarget {
  activityId: string | null;
  friendshipId: string | null;
  /** Open the Domluva of the activity rather than its ticket. */
  chat?: boolean;
}

interface PartaSignalState {
  /** Incoming friend requests waiting for me (drives the numeric badge). */
  pendingRequests: number;
  /** Unread feed items (drives the ambient dot). */
  unread: number;
  /** New messages in the talks I follow (join the numeric badge). */
  unreadMessages: number;
  /** The Domluva on screen right now; its own messages bring no banner. */
  openTalkId: string | null;
  /** Bumped by a message push received while the app is open, so visible talks refresh at once. */
  talkPings: number;
  /** A friend is live-now (drives the breathing dot). */
  liveNow: boolean;
  /** True when PartaScreen should force a refresh on its next focus. */
  pendingRefresh: boolean;
  /** Where to scroll after that refresh, when a push payload named a target. */
  focusTarget: PartaFocusTarget | null;
  /** Update the ambient badge signal from a dashboard / live fetch. */
  setSignal: (signal: { pendingRequests: number; unread: number; unreadMessages: number; liveNow: boolean }) => void;
  setUnreadMessages: (count: number) => void;
  setOpenTalk: (activityId: string | null) => void;
  /**
   * Nudge the badge from a foreground push receipt, before any fetch runs, so it
   * lights up even on a tab that hasn't mounted PartaScreen yet. The next
   * dashboard/live fetch overwrites these with authoritative server counts.
   */
  bumpFromPush: (kind: string, activityId?: string | null, chat?: boolean) => void;
  /** Ask PartaScreen to refresh (push tap / claim), optionally at a target. */
  requestRefresh: (target?: Partial<PartaFocusTarget>) => void;
  /** Consume the pending-refresh flag, returning any focus target and clearing it. */
  consumeRefresh: () => PartaFocusTarget | null;
}

export const usePartaSignalStore = create<PartaSignalState>((set, get) => ({
  pendingRequests: 0,
  unread: 0,
  unreadMessages: 0,
  openTalkId: null,
  talkPings: 0,
  liveNow: false,
  pendingRefresh: false,
  focusTarget: null,

  setSignal: ({ pendingRequests, unread, unreadMessages, liveNow }) =>
    set({ pendingRequests, unread, unreadMessages, liveNow }),
  setUnreadMessages: (unreadMessages) => set({ unreadMessages }),
  setOpenTalk: (openTalkId) => set({ openTalkId }),

  bumpFromPush: (kind, activityId, chat) =>
    set((s) => {
      if (chat) {
        const seen = !!activityId && activityId === s.openTalkId;
        return { talkPings: s.talkPings + 1, unreadMessages: s.unreadMessages + (seen ? 0 : 1) };
      }
      if (kind === 'friend_request') return { pendingRequests: s.pendingRequests + 1 };
      // A friend going live now also lights the "live" dot; every other friend
      // push (cheers, accepted, rsvp, plan) just bumps the ambient unread dot.
      if (kind === 'friend_at_pub') return { liveNow: true, unread: s.unread + 1 };
      return { unread: s.unread + 1 };
    }),

  requestRefresh: (target) =>
    set({
      pendingRefresh: true,
      focusTarget:
        target && (target.activityId || target.friendshipId)
          ? { activityId: target.activityId ?? null, friendshipId: target.friendshipId ?? null, chat: target.chat === true }
          : null,
    }),

  consumeRefresh: () => {
    const { pendingRefresh, focusTarget } = get();
    if (!pendingRefresh) return null;
    set({ pendingRefresh: false, focusTarget: null });
    return focusTarget;
  },
}));
