import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';

import { endFriendPubActivity, fetchFriendsDashboard, parseActivity, respondToActivity, type RawFriendActivity } from '@/data/friendsClient';
import { enqueueFriendOp, queueFriendOps } from '@/data/friendsQueue';
import { savePartaPlansSnapshot } from '@/data/friendsSnapshot';
import { fetchPartaPlans, fetchPlanDetail, parsePlanDetail } from '@/data/partaPlansClient';
import { t } from '@/i18n';
import { nvBack } from '@/newlook/navigation';
import { dialog } from '@/newlook/ui/store';

import { livePingPlans } from '../partaModel';
import { PlanScreen } from '../PartaFlows';
import { respondToPlan } from '../planActions';
import { usePartaStore } from '../partaStore';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('react-native-safe-area-context', () => ({
  useSafeAreaInsets: jest.fn(() => ({ top: 0, right: 0, bottom: 0, left: 0 })),
}));
jest.mock('react-native-reanimated', () => {
  const lean = jest.requireActual('react-native-reanimated');
  const chain: unknown = new Proxy(() => chain, { get: () => chain, apply: () => chain });
  const extra = { Easing: { ...lean.Easing, bezier: () => (x: number) => x }, ReduceMotion: { System: 'system', Always: 'always', Never: 'never' } };
  return new Proxy({ ...lean, ...extra }, { get: (target, key) => (key in target ? target[key as keyof typeof target] : chain) });
});
const mockParams = { id: 'ping-mine' };
const mockPush = jest.fn();
jest.mock('expo-router', () => ({
  useRouter: () => ({ push: mockPush, back: jest.fn(), navigate: jest.fn(), canGoBack: () => true }),
  useFocusEffect: (effect: () => void) => jest.requireActual<typeof import('react')>('react').useEffect(effect, [effect]),
  useLocalSearchParams: () => mockParams,
}));
jest.mock('@/newlook/navigation', () => ({ nvBack: jest.fn() }));
jest.mock('expo-location', () => ({}));
jest.mock('expo-calendar/legacy', () => ({}));
jest.mock('../Talk', () => ({ TalkCard: () => null, TalkRow: () => null }));
jest.mock('../PartaPhotos', () => ({ FriendPhotosSection: () => null, PartaPhotoStrip: () => null }));
jest.mock('../../stamgast/placeStore', () => ({ useNvPlaceStore: { getState: () => ({ setOutside: jest.fn() }) } }));
jest.mock('@/newlook/components/Icon', () => ({ Icon: () => null }));
jest.mock('@/newlook/ui/store', () => ({ dialog: jest.fn(), toast: jest.fn() }));
jest.mock('@/data/friendsSnapshot', () => ({
  loadFriendsDashboardSnapshot: jest.fn(async () => null),
  loadPartaPlansSnapshot: jest.fn(async () => null),
  savePartaPlansSnapshot: jest.fn(async () => undefined),
  snapshotGeneration: () => 0,
}));
jest.mock('@/data/friendsQueue', () => ({
  enqueueFriendOp: jest.fn(async () => undefined),
  queueFriendOps: jest.fn(async () => undefined),
  isRetriableFriendError: (result: { code: string }) => result.code === 'network',
}));
jest.mock('@/data/friendsClient', () => ({
  ...jest.requireActual('@/data/friendsClient'),
  fetchFriendsDashboard: jest.fn(),
  markFriendNotificationsRead: jest.fn(),
  respondToActivity: jest.fn(),
  endFriendPubActivity: jest.fn(),
}));
jest.mock('@/data/partaPlansClient', () => ({
  ...jest.requireActual('@/data/partaPlansClient'),
  fetchPartaPlans: jest.fn(),
  fetchPlanDetail: jest.fn(),
}));

const HOUR = 60 * 60 * 1000;

function raw(id: string, owner: string, extra: Partial<RawFriendActivity> = {}): RawFriendActivity {
  return {
    id,
    account: { id: owner, nickname: owner, display_name: owner === 'me' ? 'Tomáš' : 'Marek', avatar_url: null, is_public: true },
    cache_key: 'u2fkbn1z',
    name: 'Lokál Dlouhááá',
    city: 'Praha 1',
    external_id: '',
    message: '',
    started_at: new Date(Date.now() - HOUR).toISOString(),
    expires_at: new Date(Date.now() + 3 * HOUR).toISOString(),
    active: true,
    kind: 'live',
    responses: { going: 1, maybe: 0, cant: 0, going_profiles: [{ id: 'j', nickname: 'jana', display_name: 'Jana', avatar_url: null, is_public: true }] },
    my_response: null,
    ...extra,
  } as RawFriendActivity;
}

const minePing = parseActivity(raw('ping-mine', 'me'));
const friendPing = parseActivity(raw('ping-friend', 'marek'));
const newLookNow = parseActivity(raw('plan-now', 'marek'));

function texts(renderer: any): string[] {
  return renderer.root.findAll((n: any) => n.type === 'Text').map((n: any) => [n.props.children].flat().join(''));
}

async function loadParta() {
  (fetchFriendsDashboard as jest.Mock).mockResolvedValue({
    activeFriends: [friendPing, newLookNow],
    myActiveActivity: minePing,
    incomingRequests: [],
    notifications: [],
    presence: [],
    friends: [],
  });
  (fetchPartaPlans as jest.Mock).mockResolvedValue([{ ...newLookNow, placeKind: 'pub', address: '', lat: 50, lng: 14, isMine: false, inviteeCount: null, inviteUrl: null }]);
  await usePartaStore.getState().load();
}

async function renderPlan(id: string, isMine: boolean) {
  mockParams.id = id;
  (fetchPlanDetail as jest.Mock).mockResolvedValue(
    parsePlanDetail({
      ...raw(id, isMine ? 'me' : 'marek'),
      place_kind: 'pub',
      lat: 50.09,
      lng: 14.42,
      is_mine: isMine,
      people: { going: [{ id: 'j', nickname: 'jana', display_name: 'Jana' }], maybe: [], cant: [], silent: [] },
      home: null,
    }),
  );
  let renderer: any;
  await act(async () => {
    renderer = TestRenderer.create(<PlanScreen />);
  });
  return renderer;
}

beforeEach(() => {
  jest.clearAllMocks();
  usePartaStore.setState({ plans: null, pingIds: [], dashboard: null });
});

describe('live pub pings in Parta', () => {
  it('turns dashboard pings into plan rows, skipping ones already in plans and expired ones', () => {
    const expired = parseActivity(raw('old', 'marek', { expires_at: new Date(Date.now() - 1000).toISOString() }));
    const rows = livePingPlans({ activeFriends: [friendPing, newLookNow, expired], myActiveActivity: minePing }, [{ id: 'plan-now' }]);
    expect(rows.map((row) => [row.id, row.isMine, row.placeKind])).toEqual([
      ['ping-mine', true, 'pub'],
      ['ping-friend', false, 'pub'],
    ]);
    expect(rows[0].lat).toBeCloseTo(50.08796, 4);
    expect(rows[0].lng).toBeCloseTo(14.41664, 4);
  });

  it('shows pings next to the plans after a load', async () => {
    await loadParta();
    const state = usePartaStore.getState();
    expect(state.plans?.map((plan) => plan.id).sort()).toEqual(['ping-friend', 'ping-mine', 'plan-now']);
    expect(state.pingIds.sort()).toEqual(['ping-friend', 'ping-mine']);
    const saved = (savePartaPlansSnapshot as jest.Mock).mock.calls.at(-1)?.[0] as { id: string }[];
    expect(saved.map((plan) => plan.id)).toEqual(['plan-now']);
  });

  it("opens the answer to a friend's ping from its ticket", async () => {
    await loadParta();
    const renderer = await renderPlan('ping-friend', false);
    expect(texts(renderer)).toEqual(expect.arrayContaining([t.nv.parta.answer, 'Jana']));
    const answer = renderer.root.find((n: any) => n.props.testID === 'ticket-answer' && typeof n.props.onPress === 'function' && n.props.accessibilityRole === 'button');
    act(() => answer.props.onPress());
    expect(mockPush).toHaveBeenCalledWith({ pathname: '/nv/odpoved', params: { id: 'ping-friend' } });
  });

  it('keeps an answer and its message for later without a signal, under one client id', async () => {
    await loadParta();
    (respondToActivity as jest.Mock).mockResolvedValue({ ok: false, code: 'network', detail: '' });
    const plan = usePartaStore.getState().plans!.find((p) => p.id === 'ping-friend')!;
    await expect(respondToPlan(plan, 'going', 'Za 20 minut.')).resolves.toBe('queued');
    const { clientId } = (respondToActivity as jest.Mock).mock.calls[0][2];
    expect(queueFriendOps).toHaveBeenCalledWith([
      { op: 'rsvp', activityId: 'ping-friend', response: 'going' },
      expect.objectContaining({ op: 'talk-message', activityId: 'ping-friend', clientId, body: 'Za 20 minut.' }),
    ]);
    expect(usePartaStore.getState().plans?.find((p) => p.id === 'ping-friend')?.myResponse).toBe('going');
  });

  it('takes the answer back when the server refuses it', async () => {
    await loadParta();
    (respondToActivity as jest.Mock).mockResolvedValue({ ok: false, code: 'activity_not_found', detail: 'Pryč' });
    const plan = usePartaStore.getState().plans!.find((p) => p.id === 'ping-friend')!;
    await expect(respondToPlan(plan, 'going')).resolves.toBe('refused');
    expect(usePartaStore.getState().plans?.find((p) => p.id === 'ping-friend')?.myResponse).toBeNull();
    expect(queueFriendOps).not.toHaveBeenCalled();
  });

  it('lets me end my own ping without signal, and does not offer to edit it', async () => {
    await loadParta();
    (endFriendPubActivity as jest.Mock).mockResolvedValue({ ok: false, code: 'network', detail: '' });
    const renderer = await renderPlan('ping-mine', true);
    const all = texts(renderer);
    expect(all).toContain(t.nv.parta.yourPing.toUpperCase());
    expect(all).toContain(t.nv.parta.goingCount(1));
    expect(all).not.toContain(t.nv.parta.editPlan);
    expect(all).not.toContain(t.nv.parta.cancelPlan);

    const end = renderer.root.find((n: any) => n.props.accessibilityLabel === t.nv.parta.endPingA11y && typeof n.props.onPress === 'function');
    act(() => end.props.onPress());
    const confirm = (dialog as jest.Mock).mock.calls[0][0].actions[1];
    expect(confirm.label).toBe(t.nv.parta.endPingConfirm);
    await act(async () => confirm.onPress());

    expect(endFriendPubActivity).toHaveBeenCalledWith('ping-mine');
    expect(enqueueFriendOp).toHaveBeenCalledWith({ op: 'end', clientId: 'ping-mine', activityId: 'ping-mine' });
    expect(usePartaStore.getState().plans?.some((plan) => plan.id === 'ping-mine')).toBe(false);
    expect(usePartaStore.getState().pingIds).not.toContain('ping-mine');
    expect(nvBack).toHaveBeenCalled();
  });
});
