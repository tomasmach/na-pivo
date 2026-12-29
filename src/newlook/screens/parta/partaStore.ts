import { create } from 'zustand';

import {
  fetchFriendsDashboard,
  markFriendNotificationsRead,
  type ActivityChat,
  type ActivityResponseKind,
  type FriendPubActivity,
  type FriendsDashboard,
} from '@/data/friendsClient';
import {
  loadFriendsDashboardSnapshot,
  saveFriendsDashboardSnapshot,
  loadPartaPlansSnapshot,
  savePartaPlansSnapshot,
  snapshotGeneration,
} from '@/data/friendsSnapshot';
import { fetchPartaPlans, fetchPartaPulse, type PartaPlan, type PartaPulse } from '@/data/partaPlansClient';
import type { CommunityEventsDashboard } from '@/data/communityEventsClient';
import { usePartaSignalStore } from '@/stores/partaSignalStore';

import { byPlanTime, livePingPlans } from './partaModel';

type PartaState = {
  dashboard: FriendsDashboard | null;
  plans: PartaPlan[] | null;
  /** Rows in `plans` that are dashboard pub pings, not new-look plans: they cannot be edited. */
  pingIds: string[];
  loading: boolean;
  /** The last refresh failed; whatever is shown is the saved copy. */
  failed: boolean;
  generation: number;
  meetups: CommunityEventsDashboard | null;
  load: () => Promise<void>;
  /** A load that starts after any one already running, so it sees changes made since. */
  reload: () => Promise<void>;
  /** Keeps an open Parta current with one small request; loads everything when something new arrived or every few minutes. */
  refresh: () => Promise<void>;
  /** Brings pings, plans and their talks up to date without counting as a visit to Parta, which would clear its dot. */
  refreshTalks: () => Promise<void>;
  /** Changes the talk on a card wherever the ping or plan is kept. */
  patchChat: (activityId: string, patch: Partial<ActivityChat>) => void;
  setDashboard: (fn: (d: FriendsDashboard) => FriendsDashboard) => void;
  upsertPlan: (plan: PartaPlan) => void;
  removePlan: (id: string) => void;
  setMyResponse: (id: string, response: ActivityResponseKind | null) => void;
  setMeetups: (meetups: CommunityEventsDashboard | null) => void;
};

export const PARTA_FULL_LOAD_MS = 5 * 60_000;

let inFlight: Promise<void> | null = null;
let pulseInFlight: Promise<void> | null = null;
let loadedAt = 0;
let lastPulseUnread = 0;

export const usePartaStore = create<PartaState>((set, get) => ({
  dashboard: null,
  plans: null,
  pingIds: [],
  loading: false,
  failed: false,
  generation: snapshotGeneration(),
  meetups: null,

  load: () => {
    if (inFlight) return inFlight;
    if (pulseInFlight) return pulseInFlight.then(() => get().load());
    inFlight = (async () => {
      const generation = snapshotGeneration();
      // An account switch must not show the previous account's crew.
      if (generation !== get().generation) {
        lastPulseUnread = 0;
        set({ dashboard: null, plans: null, pingIds: [], meetups: null, generation });
      }
      set({ loading: true });
      const sameAccount = () => generation === snapshotGeneration();
      const dashboardRequest = fetchFriendsDashboard();
      // Invitations show as soon as they arrive; the dashboard is the heavier request.
      const plansRequest = fetchPartaPlans().then((plans) => {
        if (!plans || !sameAccount()) return plans;
        const { plans: shown, pingIds } = get();
        const knownPings = (shown ?? []).filter((p) => pingIds.includes(p.id));
        set({ plans: [...plans, ...knownPings].sort(byPlanTime) });
        return plans;
      });
      await showSavedCopies(generation);
      const [dashboard, plans] = await Promise.all([dashboardRequest, plansRequest]);
      if (!sameAccount()) return;
      if (dashboard && plans) loadedAt = Date.now();
      // Live pub pings come only with the dashboard, so they join the invitations here.
      const pingSource = dashboard ?? get().dashboard;
      const pings = plans && pingSource ? livePingPlans(pingSource, plans) : null;
      set({
        dashboard: dashboard ?? get().dashboard,
        plans: plans ? [...plans, ...(pings ?? [])].sort(byPlanTime) : get().plans,
        ...(plans ? { pingIds: (pings ?? []).map((ping) => ping.id) } : {}),
        failed: !dashboard || !plans,
        loading: false,
      });
      if (dashboard) {
        // Opening Parta is what clears the tab dot, as in the old screen.
        const unread = dashboard.notifications.filter((n) => n.readAt == null).map((n) => n.id);
        if (unread.length) void markFriendNotificationsRead(unread);
        lastPulseUnread = Math.max(0, lastPulseUnread - unread.length);
        usePartaSignalStore.getState().setSignal({
          pendingRequests: dashboard.incomingRequests.length,
          unread: 0,
          unreadMessages: unreadMessages(plans ? get().plans : [...dashboard.activeFriends, ...(dashboard.myActiveActivity ? [dashboard.myActiveActivity] : [])]),
          liveNow: dashboard.presence.length > 0 || dashboard.activeFriends.length > 0 || dashboard.myActiveActivity != null,
        });
      }
    })().finally(() => {
      inFlight = null;
      if (get().loading) set({ loading: false });
    });
    return inFlight;
  },
  reload: () => (inFlight ? inFlight.then(() => get().load()) : get().load()),
  refresh: () => {
    if (inFlight) return inFlight;
    if (pulseInFlight) return pulseInFlight;
    const { dashboard, generation } = get();
    if (!dashboard || generation !== snapshotGeneration() || Date.now() - loadedAt >= PARTA_FULL_LOAD_MS) return get().load();
    let needsLoad = false;
    pulseInFlight = applyPulse()
      .then((outcome) => {
        needsLoad = outcome === 'load';
      })
      .finally(() => {
        pulseInFlight = null;
      });
    return pulseInFlight.then(() => (needsLoad ? get().load() : undefined));
  },
  refreshTalks: async () => {
    const generation = snapshotGeneration();
    const pulse = await fetchPartaPulse();
    if (!pulse || generation !== snapshotGeneration() || generation !== get().generation) return;
    mergePulse(pulse, generation);
    const signal = usePartaSignalStore.getState();
    signal.setSignal({
      pendingRequests: pulse.live.incomingCount,
      unread: pulse.live.unreadCount,
      unreadMessages: pulse.live.unreadMessages,
      liveNow: signal.liveNow,
    });
  },
  patchChat: (activityId, patch) => {
    const apply = <T extends FriendPubActivity>(row: T): T => (row.id === activityId && row.chat ? { ...row, chat: { ...row.chat, ...patch } } : row);
    const { dashboard, plans } = get();
    set({
      plans: plans ? plans.map(apply) : plans,
      dashboard: dashboard
        ? { ...dashboard, activeFriends: dashboard.activeFriends.map(apply), myActiveActivity: dashboard.myActiveActivity ? apply(dashboard.myActiveActivity) : null }
        : dashboard,
    });
  },
  setDashboard: (fn) => {
    const current = get().dashboard;
    if (current) set({ dashboard: fn(current) });
  },
  upsertPlan: (plan) => {
    const plans = get().plans ?? [];
    const rest = plans.filter((p) => p.id !== plan.id);
    set({ plans: [...rest, plan].sort(byPlanTime) });
  },
  removePlan: (id) => set({ plans: (get().plans ?? []).filter((p) => p.id !== id), pingIds: get().pingIds.filter((pingId) => pingId !== id) }),
  setMyResponse: (id, response) =>
    set({
      plans: (get().plans ?? []).map((p) => {
        if (p.id !== id) return p;
        const going = p.responses.going + (response === 'going' ? 1 : 0) - (p.myResponse === 'going' ? 1 : 0);
        return { ...p, myResponse: response, responses: { ...p.responses, going: Math.max(0, going) } };
      }),
    }),
  setMeetups: (meetups) => set({ meetups }),
}));

/** New messages in the talks I follow; the server counts them by the same rule for the tab number. */
export function unreadMessages(rows: readonly FriendPubActivity[] | null): number {
  return (rows ?? []).reduce((sum, row) => sum + (row.chat && !row.chat.muted && row.myResponse !== 'cant' ? row.chat.unread : 0), 0);
}

function mergePulse({ live, plans }: PartaPulse, generation: number): void {
  const { dashboard } = usePartaStore.getState();
  if (!dashboard || !plans) return;
  const next = {
    ...dashboard,
    activeFriends: live.activeFriends,
    myActiveActivity: live.myActiveActivity,
    presence: live.presence,
    myPresence: live.myPresence,
    homePresence: live.homePresence,
  };
  const pings = livePingPlans(next, plans);
  void saveFriendsDashboardSnapshot(next, generation);
  usePartaStore.setState({
    dashboard: next,
    plans: [...plans, ...pings].sort(byPlanTime),
    pingIds: pings.map((ping) => ping.id),
  });
}

/** `'load'` when the pulse saw something only the full load can show. */
async function applyPulse(): Promise<'applied' | 'load' | 'skipped'> {
  const generation = snapshotGeneration();
  const pulse = await fetchPartaPulse();
  const state = usePartaStore.getState();
  if (generation !== snapshotGeneration() || generation !== state.generation) return 'skipped';
  if (!pulse) {
    usePartaStore.setState({ failed: true });
    return 'skipped';
  }
  const { live, plans } = pulse;
  const { dashboard } = state;
  const unreadMoved = live.unreadCount > 0 && live.unreadCount !== lastPulseUnread;
  lastPulseUnread = live.unreadCount;
  // A request or notification (an accepted request, a new plan, a "going" answer) changes lists only the full load has.
  if (!dashboard || !plans || unreadMoved || live.incomingCount !== dashboard.incomingRequests.length) return 'load';
  mergePulse(pulse, generation);
  usePartaStore.setState({ failed: false });
  usePartaSignalStore.getState().setSignal({
    pendingRequests: live.incomingCount,
    unread: 0,
    unreadMessages: live.unreadMessages,
    liveNow: live.presence.length > 0 || live.activeFriends.length > 0 || live.myActiveActivity != null,
  });
  return 'applied';
}

async function showSavedCopies(generation: number): Promise<void> {
  const { dashboard, plans } = usePartaStore.getState();
  const [savedDashboard, savedPlans] = await Promise.all([
    dashboard ? null : loadFriendsDashboardSnapshot(),
    plans ? null : loadPartaPlansSnapshot(),
  ]);
  if (generation !== snapshotGeneration()) return;
  const state = usePartaStore.getState();
  if (savedDashboard && !state.dashboard) usePartaStore.setState({ dashboard: savedDashboard.dashboard });
  if (savedPlans && !state.plans) usePartaStore.setState({ plans: savedPlans });
}

// Reading storage takes a moment on a cold start; doing it now means opening Parta doesn't wait for it.
void showSavedCopies(snapshotGeneration());

usePartaStore.subscribe((state, previous) => {
  // Live pings come back with the dashboard; a saved one would reopen as an editable plan.
  if (state.plans && state.plans !== previous.plans) {
    void savePartaPlansSnapshot(state.plans.filter((p) => !state.pingIds.includes(p.id)), state.generation);
  }
});
