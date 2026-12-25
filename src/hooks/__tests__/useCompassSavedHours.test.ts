import React from 'react';
import { _init, _reset, type Pub } from '@/data/pubs';
import { fetchPubHours } from '@/data/hoursClient';
import { geohash8 } from '@/data/geohash';
import { closedAt, emptyWeeklyHours, isOnPragueTime } from '@/data/communityHours';
import { useCommunityStore } from '@/stores/communityStore';
import { usePubStore } from '@/stores/pubStore';
import { useSettingsStore, type Mode } from '@/stores/settingsStore';
import { useCompass } from '../useCompass';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('expo-router', () => ({
  useFocusEffect: (cb: () => void | (() => void)) => require('react').useEffect(() => cb(), [cb]),
}));
jest.mock('@/data/pubs', () => ({
  ...jest.requireActual('@/data/pubs'),
  fetchPubsNear: jest.fn(async () => undefined),
}));
jest.mock('@/data/hoursClient', () => ({ fetchPubHours: jest.fn() }));
jest.mock('@/compass/useDevicePosition', () => {
  const position = { lat: 50.08, lng: 14.42, accuracyMeters: 8 };
  return { useDevicePosition: () => ({ position }) };
});
jest.mock('@/compass/useDeviceHeading', () => ({
  useDeviceHeading: () => ({ smoothedHeading: { value: 10 } }),
}));
jest.mock('@/compass/useTargetBearing', () => ({
  useTargetBearing: () => ({ distanceMeters: 750 }),
}));
jest.mock('@/compass/useArrivalDetector', () => ({
  useArrivalDetector: () => ({ arrived: false, dismiss: jest.fn() }),
}));
jest.mock('@/compass/permissions', () => ({
  checkLocationPermission: async () => 'granted',
  ensureLocationPermission: async () => 'granted',
}));

const TestRenderer = require('react-test-renderer');
const { act } = TestRenderer;

const NOON = new Date(2026, 11, 23, 12);
const CLOSED = 'Mo-Su 18:00-02:00';
const OPEN = 'Mo-Su 08:00-23:00';

function pubAt(index: number, openingHours: string): Pub {
  return {
    id: `pub-${index}`,
    name: `Pub ${index}`,
    lat: 50.08 + index * 0.003,
    lng: 14.42,
    venueKind: 'pub',
    openingHours,
    isOpenNow: openingHours !== CLOSED,
    hoursStatus: 'ok',
  };
}

const PUBS = [pubAt(1, CLOSED), pubAt(2, CLOSED), pubAt(3, OPEN)];

describe('useCompass with opening hours saved next to the pubs', () => {
  let unmount = () => {};

  async function shownPubs(): Promise<(string | null)[]> {
    const shown: (string | null)[] = [];
    function Harness() {
      const { pub, isLoading } = useCompass();
      const id = pub?.id ?? null;
      if (!isLoading && shown.at(-1) !== id) shown.push(id);
      return null;
    }
    let renderer: { unmount: () => void };
    await act(async () => {
      renderer = TestRenderer.create(React.createElement(Harness));
    });
    unmount = () => act(() => renderer.unmount());
    for (let i = 0; i < 10; i += 1) await act(async () => Promise.resolve());
    return shown;
  }

  async function shownHours(): Promise<() => [string | undefined, boolean | null | undefined]> {
    let shown: [string | undefined, boolean | null | undefined] = [undefined, undefined];
    function Harness() {
      const { pub } = useCompass();
      shown = [pub?.hoursStatus, pub?.isOpenNow];
      return null;
    }
    let renderer: { unmount: () => void };
    await act(async () => {
      renderer = TestRenderer.create(React.createElement(Harness));
    });
    unmount = () => act(() => renderer.unmount());
    for (let i = 0; i < 10; i += 1) await act(async () => Promise.resolve());
    return () => shown;
  }

  beforeEach(() => {
    jest.useFakeTimers({ now: NOON, doNotFake: ['queueMicrotask', 'nextTick'] });
    jest.spyOn(Date.prototype, 'getTimezoneOffset').mockReturnValue(-60);
    (fetchPubHours as jest.Mock).mockReset().mockImplementation(
      async ([pub]: Pub[]) => new Map([[pub.id, { status: 'ok', isOpenNow: pub.openingHours !== CLOSED }]]),
    );
    useSettingsStore.setState({
      mode: 'nearest',
      maxDistanceKm: null,
      hideClosedPubs: true,
      preferRatedPubs: false,
      surpriseSeed: 17,
    });
    usePubStore.setState({ reportedPubIds: [], reportedCacheKeys: [] });
    useCommunityStore.setState({ overrides: {} });
    _init(PUBS);
  });

  afterEach(() => {
    unmount();
    _reset();
    jest.restoreAllMocks();
    jest.useRealTimers();
  });

  it.each<Mode>(['nearest', 'surprise'])(
    'shows only the open pub and asks only about it (%s)',
    async (mode) => {
      useSettingsStore.setState({ mode });
      expect(await shownPubs()).toEqual(['pub-3']);
      expect(fetchPubHours).toHaveBeenCalledTimes(1);
    },
  );

  it('says at once that everything is closed', async () => {
    _init(PUBS.slice(0, 2));
    expect(await shownPubs()).toEqual([null]);
    expect(fetchPubHours).not.toHaveBeenCalled();
  });

  it('finds a closed pub again once closed pubs are no longer hidden', async () => {
    _init(PUBS.slice(0, 2));
    const shown = await shownPubs();
    await act(async () => useSettingsStore.setState({ hideClosedPubs: false }));
    expect(shown).toEqual([null, 'pub-1']);
  });

  it('finds a pub that opens while everything was closed', async () => {
    _init(PUBS.slice(0, 2));
    const shown = await shownPubs();
    jest.setSystemTime(new Date(2026, 11, 23, 18, 1));
    (fetchPubHours as jest.Mock).mockImplementation(
      async ([pub]: Pub[]) => new Map([[pub.id, { status: 'ok', isOpenNow: true }]]),
    );
    await act(async () => {
      await jest.advanceTimersByTimeAsync(60_000);
    });
    expect(shown).toEqual([null, 'pub-1']);
  });

  it('asks the server pub by pub when the phone is not on Prague time', async () => {
    jest.spyOn(Date.prototype, 'getTimezoneOffset').mockReturnValue(300);
    expect(await shownPubs()).toEqual(['pub-1', 'pub-2', 'pub-3']);
  });

  it('asks the server about a pub whose hours the user edited', async () => {
    const cell = geohash8(PUBS[0].lat, PUBS[0].lng);
    useCommunityStore.setState({ overrides: { [cell]: { hours: emptyWeeklyHours(), updatedAt: 1 } } });
    expect(await shownPubs()).toEqual(['pub-1', 'pub-3']);
  });

  it('keeps a closed pub when closed pubs are not hidden', async () => {
    useSettingsStore.setState({ hideClosedPubs: false });
    expect(await shownPubs()).toEqual(['pub-1']);
  });

  it('shows the saved hours at the current time until the server answers', async () => {
    const savedInTheMorning = { ...pubAt(3, 'Mo-Su 11:30-23:00'), isOpenNow: false };
    _init([savedInTheMorning]);
    let answer: (result: Map<string, unknown>) => void = () => undefined;
    (fetchPubHours as jest.Mock).mockImplementation(() => new Promise((resolve) => { answer = resolve; }));
    const card = await shownHours();
    expect(card()).toEqual(['ok', true]);
    await act(async () => {
      await jest.advanceTimersByTimeAsync(6_000);
    });
    expect(card()).toEqual(['ok', true]);
    await act(async () => answer(new Map()));
    expect(card()).toEqual(['ok', true]);
  });

  it('lets the answer of the server replace the saved hours', async () => {
    _init([pubAt(3, OPEN)]);
    (fetchPubHours as jest.Mock).mockResolvedValue(
      new Map([['pub-3', { status: 'unknown', isOpenNow: null }]]),
    );
    const card = await shownHours();
    expect(card()).toEqual(['unknown', null]);
  });

  it('reads hours past midnight and leaves unreadable ones alone', () => {
    const closed = closedAt(new Date(2026, 11, 23, 1, 30));
    expect(closed('Mo-Su 16:00-02:00')).toBe(false);
    expect(closed('Mo-Su 16:00-01:00')).toBe(true);
    expect(closed('Mo-Su 16:00-20:00; PH off')).toBe(false);
    expect(closed('Mar-Oct Mo-Su 16:00-20:00')).toBe(false);
  });

  it.each([
    ['2026-03-29T00:59:59Z', -60],
    ['2026-03-29T01:00:00Z', -120],
    ['2026-10-25T00:59:59Z', -120],
    ['2026-10-25T01:00:00Z', -60],
  ])('knows the Prague offset at %s', (at, offset) => {
    const deviceOffset = jest.spyOn(Date.prototype, 'getTimezoneOffset');
    deviceOffset.mockReturnValue(offset);
    expect(isOnPragueTime(new Date(at))).toBe(true);
    deviceOffset.mockReturnValue(-180 - offset);
    expect(isOnPragueTime(new Date(at))).toBe(false);
  });
});
