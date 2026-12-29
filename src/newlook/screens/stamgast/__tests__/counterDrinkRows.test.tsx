import React from 'react';
import { formatClock } from '@/counter/useAlcoholEstimate';
import { t } from '@/i18n';
import type { TallySession } from '@/stores/tallyStore';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('react-native-safe-area-context', () => ({
  useSafeAreaInsets: jest.fn(() => ({ top: 0, right: 0, bottom: 0, left: 0 })),
}));
// The lean mock lacks the layout-animation builders the new look's motion presets chain at import.
jest.mock('react-native-reanimated', () => {
  const lean = jest.requireActual('react-native-reanimated');
  const R = jest.requireActual('react');
  const chain: unknown = new Proxy(() => chain, { get: () => chain, apply: () => chain });
  const extra = {
    Easing: { ...lean.Easing, bezier: () => (x: number) => x },
    ReduceMotion: { System: 'system', Always: 'always', Never: 'never' },
    LayoutAnimationConfig: ({ children }: { children: React.ReactNode }) => R.createElement(R.Fragment, null, children),
  };
  return new Proxy({ ...lean, ...extra }, { get: (target, key) => (key in target ? target[key as keyof typeof target] : chain) });
});
jest.mock('expo-router', () => ({
  useRouter: () => ({ push: jest.fn(), back: jest.fn(), replace: jest.fn(), canGoBack: () => true }),
  useFocusEffect: () => {},
}));
jest.mock('expo-linking', () => ({ openURL: jest.fn() }));
jest.mock('@/newlook/components/Icon', () => ({ Icon: () => null }));
jest.mock('@/newlook/ui/store', () => ({ dialog: jest.fn(), toast: jest.fn() }));
jest.mock('@/newlook/components/chrome', () => ({
  AvatarSlot: () => null,
  BottomFade: () => null,
  TabHeader: () => null,
  TopFade: () => null,
  useTabBarSpace: () => 100,
}));
jest.mock('@/newlook/duo/BookTab', () => ({ BookTab: ({ left }: { left: React.ReactNode }) => left }));
jest.mock('@/newlook/duo/layout', () => ({ useBook: () => ({ book: false }), useIsDuo: () => false }));
jest.mock('@/newlook/screens/tour/TourScreens', () => ({ TourRunContent: () => null }));
jest.mock('@/newlook/screens/stamgast/DiaryView', () => ({ DiaryView: () => null }));
jest.mock('@/newlook/screens/parta/FriendEveningCard', () => ({ FriendEveningCard: () => null, leaveFriendHome: jest.fn(), useFriendHomeEvening: () => null }));
jest.mock('@/newlook/screens/parta/tablemates', () => ({ useTablemates: () => [] }));
jest.mock('@/newlook/screens/parta/Talk', () => ({ CounterTalk: () => null }));
jest.mock('@/data/beersClient', () => ({
  fetchBeerPage: jest.fn(async () => ({ productKey: 'pilsner-urquell', styleSettled: false, myStyle: null, degree: 12, myDegree: null })),
  submitBeerStyle: jest.fn(async () => true),
}));
jest.mock('@/data/counterTelemetry', () => ({ trackCounterTabOpened: jest.fn() }));
jest.mock('@/data/telemetryClient', () => ({ trackClientEvent: jest.fn() }));
jest.mock('@/data/uxTelemetry', () => ({ trackUiInteraction: jest.fn() }));
const mockPlace = { kind: 'pub', pub: { id: 'osm:1', name: 'U Zlatého tygra', lat: 50.08759, lng: 14.42108 } };
jest.mock('@/newlook/screens/stamgast/placeStore', () => ({
  OUTSIDE_ICON: { private: 'house', outdoors: 'tree-pine', other: 'map-pin' },
  currentCountPlace: () => mockPlace,
  useCountPlace: () => mockPlace,
  useCountPlaceHost: () => {},
  useNvPlaceStore: Object.assign(() => null, { getState: () => ({ picked: null, outside: null, setOutside: () => {} }) }),
}));

const TestRenderer = require('react-test-renderer');
const { act } = TestRenderer;
const { placeKey } = require('@/counter/countDrink');
const { useTallyStore } = require('@/stores/tallyStore');
const { useCounterNudges } = require('@/newlook/screens/stamgast/counterActions');
const { StamgastScreen } = require('@/newlook/screens/stamgast/StamgastScreen');

jest.useFakeTimers({
  now: new Date(2026, 11, 23, 20),
  doNotFake: [
    'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'setImmediate', 'clearImmediate',
    'nextTick', 'queueMicrotask', 'requestAnimationFrame', 'cancelAnimationFrame', 'performance',
  ],
});
const startedAt = new Date(Date.now() - 20 * 60000).toISOString();
const drink = (id: string, minutes: number) => ({ id, at: new Date(Date.now() - minutes * 60000).toISOString(), beerName: 'Pilsner Urquell 12°', volumeMl: 500, syncStatus: 'sent' as const });
const session: TallySession = {
  clientId: 's1',
  pubKey: placeKey(mockPlace),
  pubName: 'U Zlatého tygra',
  startedAt,
  drinks: [drink('a', 15), drink('b', 10), drink('c', 5)],
};

function texts(renderer: any): string[] {
  return renderer.root
    .findAll((n: any) => typeof n.type === 'string' && n.type === 'Text')
    .map((n: any) => [n.props.children].flat().join(''));
}

function stepper(renderer: any, testID: string, name: string): any {
  return renderer.root.find((n: any) => n.props.testID === testID && n.props.accessibilityLabel?.endsWith(name) && typeof n.props.onPress === 'function');
}

it('keeps the minus above the beer style question and the story row', async () => {
  useTallyStore.setState({ current: session, history: [] });
  useCounterNudges.getState().set({ newBeer: { name: 'Pilsner Urquell 12°', pubName: 'U Zlatého tygra' }, stickerFor: 's1', tourBanner: null });

  let renderer: any;
  await act(async () => {
    renderer = TestRenderer.create(<StamgastScreen />);
  });

  const order = texts(renderer);
  const row = order.indexOf('Pilsner Urquell 12°');
  const question = order.indexOf(t.nv.piva.stylePick.nudgeTitle('Pilsner Urquell 12°'));
  const story = order.indexOf(t.nv.stamgast.stickerTitle(3));

  expect(stepper(renderer, 'counter-row-minus', 'Pilsner Urquell 12°')).toBeTruthy();
  expect(row).toBeGreaterThan(-1);
  expect(question).toBeGreaterThan(-1);
  expect(story).toBeGreaterThan(-1);
  expect(row).toBeLessThan(question);
  expect(row).toBeLessThan(story);
  await act(async () => renderer.unmount());
});

it('folds identical drinks into one row whose plus logs another without asking', async () => {
  const shot = (id: string, minutes: number) => ({ ...drink(id, minutes), beerName: 'Fernet Stock', volumeMl: 40, drinkType: 'shot' as const, priceCzk: 75 });
  useTallyStore.setState({ current: { ...session, drinks: [drink('a', 15), shot('f1', 3), shot('f2', 1)] }, history: [] });
  useCounterNudges.getState().set({ newBeer: null, stickerFor: null, tourBanner: null });
  const { dialog } = require('@/newlook/ui/store');
  dialog.mockClear();

  let renderer: any;
  await act(async () => {
    renderer = TestRenderer.create(<StamgastScreen />);
  });
  expect(texts(renderer).filter((x) => x === 'Fernet Stock')).toHaveLength(1);
  expect(texts(renderer)).toContain('2');

  await act(async () => stepper(renderer, 'counter-row-plus', 'Fernet Stock').props.onPress());

  const drinks = useTallyStore.getState().current!.drinks;
  expect(dialog).not.toHaveBeenCalled();
  expect(drinks).toHaveLength(4);
  expect(drinks[3]).toMatchObject({ beerName: 'Fernet Stock', drinkType: 'shot', volumeMl: 40, priceCzk: 75 });
  expect(texts(renderer)).toContain('3');

  await act(async () => stepper(renderer, 'counter-row-minus', 'Fernet Stock').props.onPress());
  expect(useTallyStore.getState().current!.drinks.map((d: { id: string }) => d.id)).toEqual(['a', 'f1', 'f2']);

  await act(async () => stepper(renderer, 'counter-row-minus', 'Pilsner Urquell 12°').props.onPress());
  expect(useTallyStore.getState().current!.drinks).toHaveLength(3);
  expect(dialog).toHaveBeenCalledTimes(1);
  const confirm = dialog.mock.calls[0][0].actions.find((a: { kind?: string }) => a.kind === 'danger');
  await act(async () => confirm.onPress());
  expect(useTallyStore.getState().current!.drinks.map((d: { id: string }) => d.id)).toEqual(['f1', 'f2']);
  await act(async () => renderer.unmount());
});

it('goes on counting the night in the next pub after Dopito', async () => {
  const lokal: TallySession = {
    clientId: 'lokal',
    pubKey: 'u2fkbnt0',
    pubName: 'Lokál Dlouhá',
    startedAt: new Date(Date.now() - 3 * 60000).toISOString(),
    drinks: [drink('l1', 3), drink('l2', 3), drink('l3', 2)],
  };
  useTallyStore.setState({ current: lokal, history: [] });
  useCounterNudges.getState().set({ newBeer: null, stickerFor: null, tourBanner: null });
  useTallyStore.getState().archiveCurrent('manual');

  let renderer: any;
  await act(async () => {
    renderer = TestRenderer.create(<StamgastScreen />);
  });
  const count = (n: number) => renderer.root.findAll((node: any) => node.props.accessibilityLabel === t.nv.stamgast.tonightA11y(n) && typeof node.type === 'string');
  expect(count(3)).not.toHaveLength(0);
  expect(texts(renderer)).toEqual(expect.arrayContaining(['Lokál Dlouhá', t.nv.stamgast.sittingDone, '3×']));
  expect(texts(renderer)).not.toContain(t.nv.stamgast.tonightEmpty);
  expect(texts(renderer)).toContain(t.nv.stamgast.logBeer);

  await act(async () => {
    useTallyStore.setState({ current: { ...session, startedAt: new Date(Date.now() - 60000).toISOString(), drinks: [drink('t1', 1)] } });
  });
  expect(count(4)).not.toHaveLength(0);
  expect(texts(renderer)).toEqual(expect.arrayContaining(['U Zlatého tygra', 'Lokál Dlouhá', t.nv.stamgast.sittingDone]));
  expect(stepper(renderer, 'counter-row-minus', 'Pilsner Urquell 12°')).toBeTruthy();
  await act(async () => renderer.unmount());
});

it('does not call an evening closed for inactivity finished', async () => {
  const lokal: TallySession = {
    clientId: 'lokal-idle',
    pubKey: 'u2fkbnt0',
    pubName: 'Lokál Dlouhá',
    startedAt: new Date(Date.now() - 3 * 60000).toISOString(),
    drinks: [drink('i1', 3)],
  };
  useTallyStore.setState({ current: lokal, history: [] });
  useCounterNudges.getState().set({ newBeer: null, stickerFor: null, tourBanner: null });
  useTallyStore.getState().maybeAutoArchive(Date.now() + 4 * 60 * 60000);

  let renderer: any;
  await act(async () => {
    renderer = TestRenderer.create(<StamgastScreen />);
  });
  expect(texts(renderer)).toContain('Lokál Dlouhá');
  expect(texts(renderer)).not.toContain(t.nv.stamgast.sittingDone);
  await act(async () => renderer.unmount());
});

it('names and times the latest beer even when an earlier one was added afterwards', async () => {
  const latest = drink('p1', 5);
  const backdated = { ...drink('k1', 30), beerName: 'Kozel 11°' };
  useTallyStore.setState({ current: { ...session, drinks: [latest, backdated] }, history: [] });
  useCounterNudges.getState().set({ newBeer: null, stickerFor: null, tourBanner: null });

  let renderer: any;
  await act(async () => {
    renderer = TestRenderer.create(<StamgastScreen />);
  });
  const cta = renderer.root.find((n: any) => n.props.testID === 'counter-primary' && typeof n.props.accessibilityLabel === 'string');
  expect(cta.props.accessibilityLabel).toBe(
    `${t.nv.stamgast.oneMore}, Pilsner Urquell 12° · ${t.nv.stamgast.lastBeerAt(formatClock(new Date(latest.at)))}`,
  );
  await act(async () => renderer.unmount());
});
