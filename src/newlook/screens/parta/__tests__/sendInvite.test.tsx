import React from 'react';
import { Share } from 'react-native';
import TestRenderer, { act } from 'react-test-renderer';

import { fetchFriendInviteCode, type FriendsDashboard } from '@/data/friendsClient';
import { trackUiInteraction } from '@/data/uxTelemetry';
import { t } from '@/i18n';
import { useAccountStore } from '@/stores/accountStore';

import { PartaScreen } from '../PartaScreen';
import { usePartaStore } from '../partaStore';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const mockPush = jest.fn();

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
  const { View, ScrollView } = jest.requireActual('react-native');
  const Animated = { ...lean.default, View, ScrollView };
  return new Proxy({ ...lean, ...extra, default: Animated, __esModule: true }, { get: (target, key) => (key in target ? target[key as keyof typeof target] : chain) });
});
jest.mock('expo-router', () => ({
  useRouter: () => ({ push: mockPush, back: jest.fn(), navigate: jest.fn(), canGoBack: () => true }),
  useLocalSearchParams: () => ({}),
  useFocusEffect: jest.fn(),
  useIsFocused: () => true,
}));
jest.mock('expo-location', () => ({}));
jest.mock('expo-calendar/legacy', () => ({}));
jest.mock('../PartaPhotos', () => ({ FriendPhotosSection: () => null, PartaPhotoStrip: () => null }));
jest.mock('@/newlook/components/Icon', () => ({ Icon: () => null }));
jest.mock('@/newlook/ui/store', () => ({ dialog: jest.fn(), toast: jest.fn() }));
jest.mock('@/data/uxTelemetry', () => ({ trackUiInteraction: jest.fn() }));
jest.mock('@/data/friendsClient', () => ({
  ...jest.requireActual('@/data/friendsClient'),
  fetchFriendInviteCode: jest.fn(),
}));
jest.mock('@/newlook/components/chrome', () => ({
  TabHeader: () => null,
  TopFade: () => null,
  BottomFade: () => null,
  useTabBarSpace: () => 0,
  useTabHeaderScroll: () => undefined,
}));
jest.mock('@/newlook/duo/BookTab', () => ({ BookTab: ({ left }: { left: React.ReactNode }) => left }));

const DASHBOARD = {
  friends: [],
  presence: [],
  homePresence: [],
  incomingRequests: [],
  friendStats: {},
  settings: { shareDrinksWithParta: true, ghostMode: false },
  myPresence: null,
} as unknown as FriendsDashboard;

const LINK = 'https://na-pivo.cz/p/Ab3xK9_pQ2sT';
let mounted: any = null;

async function pressSendInvite() {
  await act(async () => {
    mounted = TestRenderer.create(<PartaScreen />);
  });
  const [button] = mounted.root.findAll((n: any) => n.props.accessibilityRole === 'button' && n.props.accessibilityLabel === t.nv.parta.sendInvite);
  await act(async () => button.props.onPress());
}

beforeEach(() => {
  jest.clearAllMocks();
  usePartaStore.setState({ dashboard: DASHBOARD, plans: [], failed: false, loading: false, load: jest.fn(async () => undefined), refresh: jest.fn(async () => undefined) });
  (fetchFriendInviteCode as jest.Mock).mockResolvedValue({ code: 'Ab3xK9_pQ2sT', url: '', webUrl: LINK, expiresAt: '' });
  jest.spyOn(Share, 'share').mockResolvedValue({ action: Share.sharedAction, activityType: undefined });
});
afterEach(() => {
  act(() => mounted?.unmount());
  mounted = null;
});

describe('Poslat pozvánku on Parta', () => {
  it('opens the share sheet with the Správa party invite message in one tap and counts it as an invite share', async () => {
    useAccountStore.setState({ session: { authenticated: true }, profile: { nickname: 'tomas', displayName: 'Tomáš' } } as never);
    await pressSendInvite();
    expect(Share.share).toHaveBeenCalledWith({ message: t.friends.shareMessage(LINK) });
    expect(trackUiInteraction).toHaveBeenCalledWith('friend_invite_share', 'share');
    expect(mockPush).not.toHaveBeenCalled();
  });

  it.each([
    ['without an account', { session: null, profile: null }],
    ['without a nickname', { session: { authenticated: true }, profile: { nickname: null, displayName: '' } }],
  ])('sends someone %s to Správa party, which offers the missing step', async (_label, account) => {
    useAccountStore.setState(account as never);
    await pressSendInvite();
    expect(mockPush).toHaveBeenCalledWith('/nv/sprava-party');
    expect(fetchFriendInviteCode).not.toHaveBeenCalled();
    expect(Share.share).not.toHaveBeenCalled();
  });
});
