import { act, renderHook } from '@testing-library/react-native';
import { AppState } from 'react-native';

import type { Pub } from '@/data/pubs';
import { useSettingsStore } from '@/stores/settingsStore';

import { useKompasState } from '../state';
import { useKompas } from '../useKompas';

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('@/data/pubBeersClient', () => ({ fetchPubBeersLastWeek: () => new Promise(() => undefined) }));
jest.mock('@/compass/useArrivalDetector', () => ({
  useArrivalDetector: () => ({ arrived: false, dismiss: () => undefined }),
}));
jest.mock('@/hooks/useCompass', () => ({
  UNLIMITED_SEARCH_RADIUS_KM: 100,
  useCompass: () => ({ currentPosition: null, focusedPub: null, pub: null, arrived: false, dismissArrival: () => undefined }),
}));
jest.mock('@/map/useBeerMap', () => ({ useBeerMap: () => mockMap }));

const pub = (id: string, lat: number, openingHours: string, isOpenNow: boolean): Pub => ({
  id,
  name: id,
  lat,
  lng: 14.42,
  openingHours,
  isOpenNow,
  hoursStatus: 'ok',
});
const pubs = [pub('day', 50.08, 'Mo-Su 08:00-14:00', true), pub('evening', 50.09, 'Mo-Su 16:00-23:00', false)];
const mockMap = { pubs, loadedPubs: pubs, visitedPubs: [], position: null };

it('shows a pub picked on the map open by its hours now, not by the list saved in the morning', async () => {
  jest.useFakeTimers({ now: new Date(2026, 11, 23, 19) });
  jest.spyOn(Date.prototype, 'getTimezoneOffset').mockReturnValue(-60);
  useKompasState.setState({ picked: pubs[1] });
  const { result } = await renderHook(() => useKompas());
  expect(result.current.target?.pub?.isOpenNow).toBe(true);
  useKompasState.setState({ picked: null });
  jest.restoreAllMocks();
  jest.useRealTimers();
});

describe('open pubs on a map that stays on screen', () => {
  beforeEach(() => {
    jest.useFakeTimers({ now: new Date(2026, 11, 23, 13, 58, 30) });
    jest.spyOn(Date.prototype, 'getTimezoneOffset').mockReturnValue(-60);
    useSettingsStore.setState({ hideClosedPubs: true });
  });
  afterEach(() => {
    jest.restoreAllMocks();
    jest.useRealTimers();
  });

  it('redraws only when a pub opens or closes, and at once after hours in the background', async () => {
    let onAppState: (state: string) => void = () => undefined;
    jest.spyOn(AppState, 'addEventListener').mockImplementation((_, listener) => {
      onAppState = listener as typeof onAppState;
      return { remove: () => undefined } as ReturnType<typeof AppState.addEventListener>;
    });
    const started = jest.spyOn(globalThis, 'setInterval');
    const stopped = jest.spyOn(globalThis, 'clearInterval');
    let renders = 0;
    const { result } = await renderHook(() => {
      renders += 1;
      return useKompas();
    });
    const shown = () => result.current.pins.map((pin) => pin.id.split(':')[1]);
    let stop: (() => void) | undefined;
    const show = async () => {
      stop?.();
      await act(async () => {
        stop = result.current.watchOpening();
      });
    };
    await show();
    expect(shown()).toEqual(['day']);

    const settled = renders;
    await act(async () => jest.advanceTimersByTime(60_000));
    expect(renders).toBe(settled);
    await act(async () => jest.advanceTimersByTime(60_000));
    expect(shown()).toEqual([]);

    await show();
    await act(async () => {
      onAppState('background');
      jest.setSystemTime(new Date(2026, 11, 23, 19));
    });
    expect(shown()).toEqual([]);
    await act(async () => onAppState('active'));
    expect(shown()).toEqual(['evening']);

    stop?.();
    const running = started.mock.results.filter(({ value }) => !stopped.mock.calls.some(([id]) => id === value));
    expect(started).toHaveBeenCalled();
    expect(running).toEqual([]);
  });
});
