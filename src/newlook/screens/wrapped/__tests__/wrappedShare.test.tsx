import React from 'react';
import { Linking, Platform, Share } from 'react-native';
import TestRenderer, { act } from 'react-test-renderer';

import { trackClientEvent } from '@/data/telemetryClient';
import { t } from '@/i18n';
import { wrappedEn } from '@/i18n/nv/wrapped.en';

import { useWrappedShare } from '../WrappedShareActions';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const mockSend = jest.fn().mockResolvedValue(undefined);
jest.mock('expo', () => ({ requireOptionalNativeModule: () => ({ share: mockSend }) }));
jest.mock('expo-media-library', () => ({ requestPermissionsAsync: async () => ({ granted: true }), Asset: { create: jest.fn() } }));
jest.mock('@/data/telemetryClient', () => ({ trackClientEvent: jest.fn() }));
jest.mock('@/compass/permissions', () => ({}));
jest.mock('@/newlook/components/ui', () => ({}));
jest.mock('@/newlook/ui/store', () => ({ toast: jest.fn() }));

const share = React.createRef<ReturnType<typeof useWrappedShare>>();

function Card() {
  const actions = useWrappedShare();
  React.useImperativeHandle(share, () => actions);
  return null;
}

afterEach(() => {
  jest.restoreAllMocks();
  jest.clearAllMocks();
});

it('shares one PNG with its localized caption per tap and excludes saves', async () => {
  await act(async () => { TestRenderer.create(<Card />); });
  jest.mocked(Share.share).mockReturnValueOnce(new Promise(() => {}));
  await act(async () => {
    share.current!.shareImage();
    share.current!.shareImage();
  });
  expect(Share.share).toHaveBeenCalledTimes(1);
  expect(Share.share).toHaveBeenCalledWith({ url: 'file:///mock-capture.png', message: expect.stringContaining('https://na-pivo.cz/rok') });
  expect(share.current!.busy).toBe(false);
  await act(async () => share.current!.toInstagram());
  expect(Linking.openURL).toHaveBeenCalledWith('instagram://story-camera');
  await act(async () => share.current!.saveToPhotos());
  expect(trackClientEvent).toHaveBeenCalledTimes(2);
  expect(trackClientEvent).toHaveBeenCalledWith({
    event: 'ui_interaction',
    context: { target: 'beer_year_share', action: 'share', mode: 'image' },
  });
});

it('passes both the image and English link to the Android share module', async () => {
  jest.replaceProperty(Platform, 'OS', 'android');
  jest.replaceProperty(t.nv, 'wrapped', wrappedEn);
  await act(async () => { TestRenderer.create(<Card />); });
  await act(async () => share.current!.shareImage());
  expect(mockSend).toHaveBeenCalledWith('file:///mock-capture.png', expect.stringContaining('https://na-pivo.cz/year'));
  expect(trackClientEvent).toHaveBeenCalledTimes(1);
});
