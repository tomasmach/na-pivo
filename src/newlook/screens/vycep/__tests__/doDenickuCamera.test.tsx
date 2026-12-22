import React from 'react';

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

type TransitionListener = (event: { data: { closing: boolean } }) => void;
const mockListeners = new Set<TransitionListener>();
const mockNavigation = {
  addListener: (_type: string, listener: TransitionListener) => {
    mockListeners.add(listener);
    return () => mockListeners.delete(listener);
  },
};
const mockRouter = { push: jest.fn(), back: jest.fn(), replace: jest.fn(), canGoBack: () => true };
jest.mock('expo-router', () => ({
  useRouter: () => mockRouter,
  useNavigation: () => mockNavigation,
  useLocalSearchParams: () => ({}),
}));
jest.mock('expo-location', () => ({}));
jest.mock('@/newlook/navigation', () => ({ nvBack: jest.fn() }));
jest.mock('@/newlook/components/Icon', () => ({ Icon: () => null }));
jest.mock('@/newlook/ui/store', () => ({ dialog: jest.fn(), toast: jest.fn() }));
jest.mock('@/newlook/components/overlays', () => {
  const R = require('react');
  return { Sheet: ({ children, footer }: { children: unknown; footer?: unknown }) => R.createElement(R.Fragment, null, children, footer) };
});
jest.mock('@/data/beerPhotoPicker', () => ({
  pickAndPrepareBeerPhoto: jest.fn(async () => ({ status: 'picked', uri: 'file:///beer.jpg' })),
}));

const TestRenderer = require('react-test-renderer');
const { act } = TestRenderer;
const { pickAndPrepareBeerPhoto } = require('@/data/beerPhotoPicker');
const { DoDenickuSheet } = require('@/newlook/screens/vycep/PhotoScreens');

async function finishTransition(closing: boolean) {
  await act(async () => mockListeners.forEach((listener) => listener({ data: { closing } })));
}

it('opens the camera once, only after the sheet is on screen', async () => {
  let renderer: any;
  await act(async () => {
    renderer = TestRenderer.create(React.createElement(DoDenickuSheet));
  });
  expect(pickAndPrepareBeerPhoto).not.toHaveBeenCalled();

  await finishTransition(false);
  expect(pickAndPrepareBeerPhoto).toHaveBeenCalledTimes(1);

  await finishTransition(true);
  await finishTransition(false);
  expect(pickAndPrepareBeerPhoto).toHaveBeenCalledTimes(1);

  await act(async () => renderer.unmount());
});
