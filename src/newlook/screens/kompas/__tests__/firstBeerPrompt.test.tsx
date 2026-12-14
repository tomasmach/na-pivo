import React from 'react';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';

import { EMPTY_PUB_SEARCH_FILTERS } from '@/data/pubSearchFilters';
import { trackUiInteraction } from '@/data/uxTelemetry';
import { t } from '@/i18n';
import type { AccountProfile } from '@/data/auth';
import { useAccountStore } from '@/stores/accountStore';
import { useOnboardingStore } from '@/stores/onboardingStore';
import { useTallyStore } from '@/stores/tallyStore';

import { KompasScreen } from '../KompasScreen';
import { useKompasState } from '../state';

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
  const passThrough = ({ children }: { children?: unknown }) => children;
  const extra = {
    Easing: { ...lean.Easing, bezier: () => (x: number) => x },
    ReduceMotion: { System: 'system', Always: 'always', Never: 'never' },
    LayoutAnimationConfig: passThrough,
  };
  return new Proxy({ ...lean, ...extra }, { get: (target, key) => (key in target ? target[key as keyof typeof target] : chain) });
});
jest.mock('react-native-maps', () => ({ __esModule: true, default: () => null, PROVIDER_GOOGLE: 'google' }));
const mockRouter = { push: jest.fn(), navigate: jest.fn(), back: jest.fn(), replace: jest.fn(), canGoBack: () => true };
jest.mock('expo-router', () => ({
  useRouter: () => mockRouter,
  useLocalSearchParams: () => ({}),
  useFocusEffect: () => undefined,
  useIsFocused: () => true,
}));
jest.mock('@/newlook/components/Icon', () => ({ Icon: () => null }));
jest.mock('@/newlook/ui/store', () => ({ dialog: jest.fn(), toast: jest.fn() }));
jest.mock('@/data/uxTelemetry', () => ({ trackUiInteraction: jest.fn() }));
jest.mock('@/newlook/screens/kompas/NvMap', () => ({ NvMap: () => null }));

const mockKompas: { current: Record<string, unknown> } = { current: {} };
jest.mock('@/newlook/screens/kompas/useKompas', () => ({
  useKompas: () => mockKompas.current,
  pinId: () => '',
}));

const PRAGUE = { lat: 50.0876, lng: 14.4211, accuracyMeters: 10 };
const AREA = { lat: 50.0876, lng: 14.4211, radiusKm: 2 };
const PIN = { key: 'u2fkbn6c', id: 'u2fkbn6c:1:U Tygra', lat: 50.085, lng: 14.419, label: null, beers: 0, restaurant: false };

function kompas(permissionState: 'granted' | 'undetermined' | 'denied' = 'granted', pubsHere = true) {
  const position = permissionState === 'granted' ? PRAGUE : null;
  return {
    target: null,
    position,
    pins: permissionState === 'granted' && pubsHere ? [PIN] : [],
    mapPubs: [],
    filterCount: 0,
    hideClosed: false,
    beersByPub: null,
    state: 'normal',
    map: {
      permissionState,
      position,
      searchArea: permissionState === 'granted' ? AREA : null,
      loadingPubs: false,
      loadedPubs: [],
      livePubs: [],
      visitedCities: [],
      visitedPubs: [],
      requestPermission: jest.fn(),
      refreshPosition: jest.fn(),
      loadRegion: jest.fn(),
    },
    compass: { requestPermission: jest.fn(), heading: 0 },
  };
}

const mounted: ReactTestRenderer[] = [];

function render(): ReactTestRenderer {
  let root!: ReactTestRenderer;
  act(() => {
    root = create(<KompasScreen />);
  });
  mounted.push(root);
  return root;
}

function texts(root: ReactTestRenderer): string[] {
  return root.root.findAll((n) => typeof n.props.children === 'string').map((n) => n.props.children as string);
}

function press(root: ReactTestRenderer, label: string) {
  const button = root.root.find((n) => typeof n.props.onPress === 'function' && n.props.accessibilityLabel === label);
  act(() => button.props.onPress());
}

const K = () => t.nv.kompas;
const DRINK = { id: 'd1', beerName: 'Pilsner Urquell', priceCzk: 59, at: '2026-12-14T18:00:00.000Z' };

beforeEach(() => {
  jest.clearAllMocks();
  useKompasState.setState({ view: 'map', mapView: 'okoli', browsingWithoutLocation: false, filters: EMPTY_PUB_SEARCH_FILTERS });
  useOnboardingStore.setState({ completed: false, firstBeerPrompt: false });
  useTallyStore.setState({ current: null, history: [] });
  useAccountStore.setState({ profile: null });
  mockKompas.current = kompas();
});

afterEach(() => {
  act(() => mounted.splice(0).forEach((root) => root.unmount()));
});

test('right after the onboarding the map offers the first beer and one tap opens the counter', () => {
  useOnboardingStore.setState({ completed: true, firstBeerPrompt: true });
  const root = render();

  expect(texts(root)).toContain(K().firstBeerTitle);
  expect(trackUiInteraction).toHaveBeenCalledWith('first_beer_prompt', 'shown');

  press(root, K().firstBeerTitle);
  expect(mockRouter.navigate).toHaveBeenCalledWith('/nv/stamgast');
  expect(trackUiInteraction).toHaveBeenCalledWith('first_beer_prompt', 'tap');
});

test('an install that is not fresh never sees it', () => {
  useOnboardingStore.setState({ completed: true, firstBeerPrompt: false });
  expect(texts(render())).not.toContain(K().firstBeerTitle);
  expect(trackUiInteraction).not.toHaveBeenCalledWith('first_beer_prompt', 'shown');
});

test('a fresh install still in the onboarding does not see it yet', () => {
  useOnboardingStore.setState({ completed: false, firstBeerPrompt: true });
  expect(texts(render())).not.toContain(K().firstBeerTitle);
  expect(trackUiInteraction).not.toHaveBeenCalledWith('first_beer_prompt', 'shown');
});

test('closing it keeps it closed', () => {
  useOnboardingStore.setState({ completed: true, firstBeerPrompt: true });
  const root = render();

  press(root, t.nv.common.close);
  expect(texts(root)).not.toContain(K().firstBeerTitle);
  expect(useOnboardingStore.getState().firstBeerPrompt).toBe(false);
  expect(trackUiInteraction).toHaveBeenCalledWith('first_beer_prompt', 'decline');
});

test('the first logged drink retires it, even after that drink is removed', () => {
  useOnboardingStore.setState({ completed: true, firstBeerPrompt: true });
  const root = render();
  expect(texts(root)).toContain(K().firstBeerTitle);

  act(() => {
    useTallyStore.setState({ current: { clientId: 's1', pubKey: 'u2fkbn6c', pubName: 'U Tygra', startedAt: DRINK.at, drinks: [DRINK] } });
  });
  expect(texts(root)).not.toContain(K().firstBeerTitle);

  act(() => {
    useTallyStore.setState({ current: null, history: [] });
  });
  expect(texts(root)).not.toContain(K().firstBeerTitle);
  expect(useOnboardingStore.getState().firstBeerPrompt).toBe(false);
});

test('signing in to an account that already has beers does not offer the first one', () => {
  useOnboardingStore.setState({ completed: true, firstBeerPrompt: true });
  useAccountStore.setState({ profile: { stats: { totalBeers: 3 } } as AccountProfile });
  expect(texts(render())).not.toContain(K().firstBeerTitle);
});

test('asking for location comes first, a refused location or an empty area gives way to it', () => {
  useOnboardingStore.setState({ completed: true, firstBeerPrompt: true });
  mockKompas.current = kompas('undetermined');
  const asking = render();
  expect(texts(asking)).toContain(K().mapLocationAsk);
  expect(texts(asking)).not.toContain(K().firstBeerTitle);

  mockKompas.current = kompas('denied');
  const refused = render();
  expect(texts(refused)).toContain(K().firstBeerTitle);
  expect(texts(refused)).not.toContain(K().mapLocationDenied);

  mockKompas.current = kompas('granted', false);
  const empty = render();
  expect(texts(empty)).toContain(K().firstBeerTitle);
  expect(texts(empty)).not.toContain(K().mapEmpty);
});
