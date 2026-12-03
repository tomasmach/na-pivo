import React from 'react';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';

import { NvMap, type NvMapHandle } from '../NvMap';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

type MapProps = Record<string, (...args: unknown[]) => void>;
const mockMap: { props: MapProps | null } = { props: null };
const mockSetCamera = jest.fn();
const mockAnimateToRegion = jest.fn();
jest.mock('react-native-maps', () => {
  const ReactLib = jest.requireActual('react');
  const MapView = ReactLib.forwardRef((props: MapProps, ref: unknown) => {
    mockMap.props = props;
    ReactLib.useImperativeHandle(ref, () => ({ setCamera: mockSetCamera, animateToRegion: mockAnimateToRegion }));
    return null;
  });
  return { __esModule: true, default: MapView, Marker: () => null, Polyline: () => null, PROVIDER_GOOGLE: 'google' };
});
jest.mock('@/newlook/motion', () => ({ DURATION: { base: 220 }, EASE_ENTER: { factory: () => (x: number) => x } }));
jest.mock('@/newlook/components/ui', () => ({ Person: () => null, T: () => null }));
jest.mock('expo-router', () => ({ useIsFocused: () => true }));
jest.mock('@/newlook/components/Icon', () => ({ Icon: () => null }));
jest.mock('@/data/pubReachClient', () => ({ trackPinsSeen: () => undefined }));

const ME = { lat: 50.0835, lng: 14.4255 };
const BRNO = { latitude: 49.195, longitude: 16.608, latitudeDelta: 0.05, longitudeDelta: 0.05 };

const handle = React.createRef<NvMapHandle>();

function map(me: typeof ME | null, view: 'okoli' | 'stopy' = 'okoli') {
  return <NvMap ref={handle} pins={[]} me={me} target={null} friends={[]} cities={[]} view={view} />;
}

function open(me: typeof ME | null): ReactTestRenderer {
  let renderer: ReactTestRenderer | undefined;
  act(() => {
    renderer = create(map(me));
  });
  act(() => {
    mockMap.props?.onLayout({ nativeEvent: { layout: { width: 390, height: 800 } } });
    mockMap.props?.onMapReady();
  });
  return renderer!;
}

describe('NvMap camera', () => {
  beforeEach(() => {
    jest.useFakeTimers();
    mockSetCamera.mockClear();
    mockAnimateToRegion.mockClear();
  });
  afterEach(() => jest.useRealTimers());

  it('opens on the person with one camera move, so a pan right after opening is not pulled back', () => {
    open(ME);
    expect(mockSetCamera).toHaveBeenCalledTimes(1);
    expect(mockAnimateToRegion).not.toHaveBeenCalled();
  });

  it('leaves the map where the person moved it when the first position comes late', () => {
    const renderer = open(null);
    act(() => mockMap.props?.onRegionChangeStart(BRNO, { isGesture: true }));
    act(() => renderer.update(map(ME)));
    expect(mockSetCamera).not.toHaveBeenCalled();
    expect(mockAnimateToRegion).not.toHaveBeenCalled();
  });

  it('still moves the camera when the person switches the layer', () => {
    const renderer = open(ME);
    act(() => mockMap.props?.onRegionChangeStart(BRNO, { isGesture: true }));
    act(() => renderer.update(map(ME, 'stopy')));
    expect(mockAnimateToRegion).toHaveBeenCalledTimes(1);
  });

  it('keeps waiting for the first position across a trip to the traces layer', () => {
    const renderer = open(null);
    act(() => renderer.update(map(null, 'stopy')));
    act(() => renderer.update(map(null)));
    act(() => renderer.update(map(ME)));
    expect(mockSetCamera).toHaveBeenCalledTimes(1);
  });

  it('centers once on the fix that locate asked for, unless the person moves the map before it comes', () => {
    const renderer = open(null);
    act(() => mockMap.props?.onRegionChangeStart(BRNO, { isGesture: true }));
    act(() => handle.current?.centerOnFix());
    act(() => renderer.update(map(ME)));
    expect(mockSetCamera).toHaveBeenCalledTimes(1);
    expect(mockAnimateToRegion).not.toHaveBeenCalled();

    act(() => renderer.unmount());
    mockSetCamera.mockClear();
    const moved = open(null);
    act(() => handle.current?.centerOnFix());
    act(() => mockMap.props?.onRegionChangeStart(BRNO, { isGesture: true }));
    act(() => moved.update(map(ME)));
    expect(mockSetCamera).not.toHaveBeenCalled();
  });
});
