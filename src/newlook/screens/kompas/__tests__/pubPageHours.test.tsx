import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';

import { geohash8 } from '@/data/geohash';
import { fetchPubHours } from '@/data/hoursClient';
import type { Pub } from '@/data/pubs';

import { usePubDetails } from '../usePubPage';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('expo-location', () => ({}));
jest.mock('@/compass/permissions', () => ({}));
jest.mock('@/newlook/duo/details', () => ({ useNvParams: () => ({}) }));
jest.mock('@/data/hoursClient', () => ({ fetchPubHours: jest.fn() }));
jest.mock('@/data/pubAmenitiesClient', () => ({ fetchPubAmenities: jest.fn(async () => null) }));
jest.mock('@/data/pubBeersClient', () => ({ fetchPubBeersLastWeek: jest.fn(async () => null) }));
jest.mock('@/data/pubEventsClient', () => ({ fetchUpcomingPubEvents: jest.fn(async () => null) }));

const SAVED_IN_THE_MORNING: Pub = {
  id: 'p1',
  name: 'U Testu',
  lat: 50.0875,
  lng: 14.4213,
  openingHours: 'Mo-Su 16:00-23:00',
  hoursStatus: 'ok',
  isOpenNow: false,
};

it('shows an evening pub open from its saved hours until the server says otherwise', async () => {
  jest.useFakeTimers({ now: new Date(2026, 11, 23, 19), doNotFake: ['nextTick', 'queueMicrotask'] });
  jest.spyOn(Date.prototype, 'getTimezoneOffset').mockReturnValue(-60);
  let answer: (result: Map<string, unknown>) => void = () => undefined;
  (fetchPubHours as jest.Mock).mockImplementation(() => new Promise((resolve) => { answer = resolve; }));
  let tone = '';
  function Page() {
    tone = usePubDetails(SAVED_IN_THE_MORNING, geohash8(50.0875, 14.4213)).hours.tone;
    return null;
  }
  let renderer: { unmount: () => void };
  await act(async () => {
    renderer = TestRenderer.create(<Page />);
  });
  expect(tone).toBe('open');

  await act(async () => answer(new Map([['p1', { status: 'ok', isOpenNow: false, openingHours: null }]])));
  expect(tone).toBe('closed');
  act(() => renderer.unmount());
  jest.useRealTimers();
});
