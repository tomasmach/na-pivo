import React from 'react';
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
  const chain: unknown = new Proxy(() => chain, { get: () => chain, apply: () => chain });
  const extra = { Easing: { ...lean.Easing, bezier: () => (x: number) => x }, ReduceMotion: { System: 'system', Always: 'always', Never: 'never' } };
  return new Proxy({ ...lean, ...extra }, { get: (target, key) => (key in target ? target[key as keyof typeof target] : chain) });
});

const mockParams: { current: Record<string, string> } = { current: {} };
const mockRouter = { push: jest.fn(), back: jest.fn(), replace: jest.fn(), dismissTo: jest.fn(), canGoBack: () => true };
jest.mock('expo-router', () => ({
  useRouter: () => mockRouter,
  useLocalSearchParams: () => mockParams.current,
  useFocusEffect: jest.fn(),
}));
jest.mock('@/newlook/navigation', () => ({ nvBack: jest.fn() }));
jest.mock('@/newlook/components/Icon', () => ({ Icon: () => null }));
jest.mock('@/newlook/ui/store', () => ({ dialog: jest.fn(), toast: jest.fn() }));
jest.mock('@/newlook/components/overlays', () => {
  const R = require('react');
  return { Sheet: ({ children, footer }: { children: unknown; footer?: unknown }) => R.createElement(R.Fragment, null, children, footer) };
});
jest.mock('@/newlook/screens/stamgast/PubVerdict', () => ({ PubVerdictSection: () => null, VerdictMark: () => null }));
jest.mock('@/myBeers/drinkEdits', () => ({ fixSessionDrink: jest.fn(), deleteSessionDrink: jest.fn(), renameSessionDrinks: jest.fn(), moveSessionDrink: jest.fn(() => true) }));
jest.mock('@/counter/countDrink', () => ({ ...jest.requireActual('@/counter/countDrink'), countDrink: jest.fn() }));
jest.mock('@/newlook/screens/stamgast/placeStore', () => ({
  useCountPlace: () => null,
  useNvPlaceStore: (select: (st: { candidates: never[] }) => unknown) => select({ candidates: [] }),
}));
const LOKAL = { id: 'mapy:7', name: 'Lokál Dlouhá', lat: 50.09, lng: 14.426, city: 'Praha' };
jest.mock('@/data/pubSearchClient', () => ({
  localPubSearch: jest.fn(() => []),
  searchPubNames: jest.fn(async () => ({ pubs: [{ id: 'mapy:7', name: 'Lokál Dlouhá', city: 'Praha' }], failed: false })),
  resolvePubSearchResult: jest.fn(async () => LOKAL),
}));
jest.mock('@/data/uxTelemetry', () => ({ trackUiInteraction: jest.fn() }));

const TestRenderer = require('react-test-renderer');
const { act } = TestRenderer;
const { countDrink } = require('@/counter/countDrink');
const { geohash8 } = require('@/data/geohash');
const { localPubSearch, searchPubNames } = require('@/data/pubSearchClient');
const { moveSessionDrink, renameSessionDrinks } = require('@/myBeers/drinkEdits');
const { useTallyStore } = require('@/stores/tallyStore');
const { DopsatSheet, OpravitPivoSheet } = require('@/newlook/screens/stamgast/EveningSheets');
const { PickerRow } = require('@/newlook/screens/stamgast/WhenWhere');
const { t } = require('@/i18n');

const copy = t.nv.stamgast;
const at = (day: number, h: number, m = 0) => new Date(2026, 11, day, h, m).toISOString();

let mounted: any = null;
async function render(Component: React.ComponentType): Promise<any> {
  await act(async () => {
    mounted = TestRenderer.create(React.createElement(Component));
  });
  return mounted;
}
const pressable = (renderer: any, match: (props: any) => boolean) => renderer.root.find((n: any) => match(n.props) && typeof n.props.onPress === 'function');
const byTestId = (renderer: any, id: string) => renderer.root.find((n: any) => n.props.testID === id && (typeof n.props.onChangeText === 'function' || typeof n.props.onPress === 'function'));
const pickerRow = (renderer: any, id: string) => renderer.root.find((n: any) => n.type === PickerRow && n.props.testID === id);
const press = async (node: any) => act(async () => node.props.onPress());

beforeEach(() => {
  jest.useFakeTimers({ now: new Date(2026, 11, 9, 21) });
  jest.clearAllMocks();
  useTallyStore.setState({ current: null, history: [] });
});

afterEach(async () => {
  if (mounted) await act(async () => mounted.unmount());
  mounted = null;
  jest.useRealTimers();
});

describe('Dopsat piva', () => {
  it('logs yesterday at a pub found by name, without location, at a time set by taps', async () => {
    mockParams.current = { day: '2026-12-08' };
    const renderer = await render(DopsatSheet);
    const save = () => byTestId(renderer, 'backfill-save');
    expect(save().props.disabled).toBe(true);
    expect(save().props.sub).toBe(copy.needPlace);

    await act(async () => byTestId(renderer, 'backfill-pub-search').props.onChangeText('Lokál'));
    await act(async () => {
      jest.advanceTimersByTime(300);
    });
    expect(searchPubNames).toHaveBeenCalledWith('Lokál', expect.anything());
    await press(pressable(renderer, (p) => p.title === 'Lokál Dlouhá'));
    expect(pickerRow(renderer, 'backfill-where').props.value).toBe('Lokál Dlouhá');
    expect(pickerRow(renderer, 'backfill-when').props.open).toBe(true);
    expect(pickerRow(renderer, 'backfill-when').props.value).toBe(copy.whenValue(copy.yesterday, '19:00'));
    await press(byTestId(renderer, 'backfill-time-later'));
    await press(byTestId(renderer, 'backfill-time-later'));
    await act(async () => byTestId(renderer, 'backfill-name-0').props.onChangeText('Kozel 11°'));
    await press(save());

    expect(countDrink).toHaveBeenCalledTimes(1);
    expect(countDrink).toHaveBeenCalledWith({ kind: 'pub', pub: LOKAL }, expect.objectContaining({ name: 'Kozel 11°', volumeMl: 500 }), { at: at(8, 19, 30) });
  });

  it('offers the pubs the phone knows while the server is still searching', async () => {
    mockParams.current = {};
    localPubSearch.mockReturnValue([{ id: 'known', name: 'Lokál U Zavadilů', city: 'Praha' }]);
    const renderer = await render(DopsatSheet);
    await act(async () => byTestId(renderer, 'backfill-pub-search').props.onChangeText('Lokál'));
    await press(pressable(renderer, (p) => p.title === 'Lokál U Zavadilů'));
    expect(searchPubNames).not.toHaveBeenCalled();
    expect(pickerRow(renderer, 'backfill-where').props.value).toBe('Lokál Dlouhá');
    localPubSearch.mockReturnValue([]);
  });

  it('never steps into the future and jumps between days without walking through them', async () => {
    mockParams.current = {};
    const renderer = await render(DopsatSheet);
    await press(pressable(renderer, (p) => p.title === copy.noPub));
    expect(pickerRow(renderer, 'backfill-when').props.value).toBe(copy.whenValue(copy.today, '20:00'));
    for (let i = 0; i < 8; i++) await press(byTestId(renderer, 'backfill-time-later'));
    expect(pickerRow(renderer, 'backfill-when').props.value).toBe(copy.whenValue(copy.today, '21:00'));

    await press(pressable(renderer, (p) => p.label === '30. 11.' || (typeof p.label === 'string' && p.label.endsWith(' 30. 11.'))));
    expect(pickerRow(renderer, 'backfill-when').props.value).toMatch(/30\. 11\. · 21:00$/);
  });
});

describe('Upravit pivo', () => {
  const tygr: TallySession = {
    clientId: 'tygr',
    pubKey: geohash8(50.0855, 14.4195),
    pubName: 'U Tygra',
    startedAt: at(8, 20),
    drinks: [{ id: 'a', beerName: 'Pilsner Urquell', at: at(8, 20), syncStatus: 'sent' }],
    archivedReason: 'manual',
  };
  const lokal: TallySession = { ...tygr, clientId: 'lokal', pubKey: geohash8(50.09, 14.426), pubName: 'Lokál Dlouhá', startedAt: at(8, 22), drinks: [{ id: 'b', beerName: 'Kozel', at: at(8, 22), syncStatus: 'sent' }] };

  it('moves the beer to another pub of the night and a quarter hour earlier', async () => {
    useTallyStore.setState({ history: [lokal, tygr] });
    mockParams.current = { day: '2026-12-08', id: 'a' };
    const renderer = await render(OpravitPivoSheet);
    expect(byTestId(renderer, 'drink-edit-save').props.disabled).toBe(true);

    await press(pickerRow(renderer, 'drink-edit-where'));
    await press(pressable(renderer, (p) => p.title === 'Lokál Dlouhá'));
    await press(pickerRow(renderer, 'drink-edit-when'));
    await press(byTestId(renderer, 'drink-edit-time-earlier'));
    await press(byTestId(renderer, 'drink-edit-save'));

    expect(renameSessionDrinks).not.toHaveBeenCalled();
    expect(moveSessionDrink).toHaveBeenCalledWith(tygr.startedAt, 'a', { at: at(8, 19, 45), pub: expect.objectContaining({ name: 'Lokál Dlouhá' }) });
  });

  it('a rename alone does not move the beer', async () => {
    useTallyStore.setState({ history: [tygr] });
    mockParams.current = { day: '2026-12-08', id: 'a' };
    const renderer = await render(OpravitPivoSheet);
    await act(async () => byTestId(renderer, 'drink-rename-input').props.onChangeText('Pilsner Urquell 12°'));
    await press(byTestId(renderer, 'drink-edit-save'));

    expect(renameSessionDrinks).toHaveBeenCalledWith(tygr.startedAt, [tygr.drinks[0]], 'Pilsner Urquell 12°');
    expect(moveSessionDrink).not.toHaveBeenCalled();
  });

  it('a beer from home only changes its time', async () => {
    useTallyStore.setState({ history: [{ ...tygr, pubKey: 'ctx:private', pubName: 'Doma', placeContext: 'private' }] });
    mockParams.current = { day: '2026-12-08', id: 'a' };
    const renderer = await render(OpravitPivoSheet);
    expect(renderer.root.findAll((n: any) => n.type === PickerRow && n.props.testID === 'drink-edit-where')).toHaveLength(0);
    await press(pickerRow(renderer, 'drink-edit-when'));
    await press(byTestId(renderer, 'drink-edit-time-later'));
    await press(byTestId(renderer, 'drink-edit-save'));

    expect(moveSessionDrink).toHaveBeenCalledWith(tygr.startedAt, 'a', { at: at(8, 20, 15) });
  });
});
