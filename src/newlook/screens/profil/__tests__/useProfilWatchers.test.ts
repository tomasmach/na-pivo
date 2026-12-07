import React from 'react';
import { act, renderHook } from '@testing-library/react-native';

import type { ReleaseNote } from '@/data/releaseNotesClient';

jest.mock('@react-native-async-storage/async-storage', () =>
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);

const mockPush = jest.fn();
let mockPath = '/nv/kompas';
const mockAccount = {
  needsNickname: false,
  profile: null as { id: string } | null,
  session: null as { accountId: string } | null,
};
const mockMe: { xp: { level: number } | null; isSignedIn: boolean } = { xp: null, isSignedIn: false };
const mockObserveLevel = jest.fn();
const mockPrefetchWrapped = jest.fn();

jest.mock('expo-router', () => ({
  usePathname: () => mockPath,
  useRouter: () => ({ push: mockPush }),
}));
jest.mock('@/data/releaseNotesClient', () => ({ getCurrentAppVersion: () => '3.0.0' }));
jest.mock('@/profile/useAccountBadges', () => ({ useAccountBadges: () => null }));
jest.mock('@/stores/accountStore', () => ({
  useAccountStore: (select: (s: unknown) => unknown) => select(mockAccount),
  selectNeedsNickname: (s: typeof mockAccount) => s.needsNickname,
}));
jest.mock('../profilModel', () => ({
  badgeIcon: () => 'medal',
  observeLevel: (...args: unknown[]) => mockObserveLevel(...args),
  useMe: () => mockMe,
}));
jest.mock('../../../ui/store', () => ({ toast: jest.fn() }));
jest.mock('../../wrapped/useWrapped', () => ({ prefetchWrapped: (...args: unknown[]) => mockPrefetchWrapped(...args) }));

const SEEN_KEY = 'na-pivo-pub-reminder-onboarding-seen-version';
const PUBLIC_ASK_KEY = 'na-pivo-public-nights-ask-seen';
const WRAPPED_SEEN_KEY = 'na-pivo-wrapped-2026-seen';

type Loaded = {
  useProfilWatchers: typeof import('../useProfilWatchers').useProfilWatchers;
  onboarding: typeof import('@/stores/onboardingStore').useOnboardingStore;
  settings: typeof import('@/stores/settingsStore').useSettingsStore;
  vycep: typeof import('@/stores/vycepStore').useVycepStore;
  release: typeof import('@/stores/releaseStore').useReleaseStore;
  storage: typeof import('@react-native-async-storage/async-storage').default;
};

function load(): Loaded {
  let loaded!: Loaded;
  // A fresh module registry resets the hook's once-per-launch flags; React must stay the same instance.
  jest.isolateModules(() => {
    jest.doMock('react', () => React);
    /* eslint-disable @typescript-eslint/no-require-imports */
    loaded = {
      useProfilWatchers: require('../useProfilWatchers').useProfilWatchers,
      onboarding: require('@/stores/onboardingStore').useOnboardingStore,
      settings: require('@/stores/settingsStore').useSettingsStore,
      vycep: require('@/stores/vycepStore').useVycepStore,
      release: require('@/stores/releaseStore').useReleaseStore,
      storage: (({ default: d, ...m }) => d ?? m)(require('@react-native-async-storage/async-storage')),
    };
    /* eslint-enable @typescript-eslint/no-require-imports */
  });
  loaded.release.setState({ checkSettled: true });
  return loaded;
}

async function flush() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

beforeEach(() => {
  mockPush.mockClear();
  mockPath = '/nv/kompas';
  mockAccount.needsNickname = false;
  mockAccount.profile = null;
  mockAccount.session = null;
  mockMe.xp = null;
  mockMe.isSignedIn = false;
  mockObserveLevel.mockReset();
  mockPrefetchWrapped.mockReset();
});

afterEach(() => {
  jest.useRealTimers();
});

/** The pub-reminder tests start after the one-time public-nights ask was answered. */
async function loadAsked(): Promise<Loaded> {
  const loaded = load();
  await loaded.storage.setItem(PUBLIC_ASK_KEY, '1');
  return loaded;
}

const LETTER: ReleaseNote = { version: '2.5.0', title: '', items: [], pager: true };

describe('redesign letter after the 2.5.0 update', () => {
  it('waits for the release check, then opens before every other sheet', async () => {
    const { useProfilWatchers, release } = load();
    release.setState({ checkSettled: false });
    const view = await renderHook(() => useProfilWatchers());
    await flush();
    expect(mockPush).not.toHaveBeenCalled();

    await act(async () => release.setState({ checkSettled: true, pendingNote: LETTER }));
    await flush();
    expect(mockPush.mock.calls).toEqual([['/nv/vzkaz']]);

    mockPath = '/nv/vzkaz';
    await view.rerender({});
    await act(async () => release.getState().dismissNote());
    mockPath = '/nv/kompas';
    await view.rerender({});
    await flush();
    expect(mockPush.mock.calls).toEqual([['/nv/vzkaz'], ['/nv/verejne-noci']]);
    expect(release.getState().lastSeenVersion).toBe('2.5.0');
  });

  it('waits out the welcome session', async () => {
    const { useProfilWatchers, onboarding, release } = load();
    onboarding.setState({ firstLaunchSession: true });
    release.setState({ pendingNote: LETTER });
    await renderHook(() => useProfilWatchers());
    await flush();
    expect(mockPush).not.toHaveBeenCalled();
  });
});

describe('one-time ask to post nights publicly', () => {
  it('opens first, once, and comes before the pub-reminder offer', async () => {
    const { useProfilWatchers, storage } = load();
    const view = await renderHook(() => useProfilWatchers());
    await flush();
    expect(mockPush.mock.calls).toEqual([['/nv/verejne-noci']]);
    expect(await storage.getItem(PUBLIC_ASK_KEY)).toBe('1');

    mockPath = '/nv/verejne-noci';
    await view.rerender({});
    mockPath = '/nv/kompas';
    await view.rerender({});
    await flush();
    expect(mockPush.mock.calls).toEqual([['/nv/verejne-noci'], ['/nv/pripominky']]);
  });

  it('comes before the level-up sheet', async () => {
    mockAccount.profile = { id: 'acc-1' };
    mockMe.isSignedIn = true;
    mockMe.xp = { level: 3 };
    mockObserveLevel.mockResolvedValue({ since: 2 });
    const { useProfilWatchers } = load();
    const view = await renderHook(() => useProfilWatchers());
    await flush();
    expect(mockPush.mock.calls).toEqual([['/nv/verejne-noci']]);

    mockPath = '/nv/verejne-noci';
    await view.rerender({});
    mockPath = '/nv/kompas';
    await view.rerender({});
    await flush();
    expect(mockPush.mock.calls[1]).toEqual([{ pathname: '/nv/novy-level', params: { since: 2 } }]);
  });

  it('stays away for someone who already posts everything to the world', async () => {
    const { useProfilWatchers, vycep, storage } = load();
    vycep.setState({ shareDefault: 'public', nightAutopublish: 'public' });
    await renderHook(() => useProfilWatchers());
    await flush();
    expect(mockPush).not.toHaveBeenCalledWith('/nv/verejne-noci');
    expect(await storage.getItem(PUBLIC_ASK_KEY)).toBeNull();
  });

  it('waits out the welcome session', async () => {
    const { useProfilWatchers, onboarding } = load();
    onboarding.setState({ firstLaunchSession: true });
    await renderHook(() => useProfilWatchers());
    await flush();
    expect(mockPush).not.toHaveBeenCalled();
  });
});

describe('pub reminder offer in the new look', () => {
  it('opens once over a tab and remembers the version', async () => {
    const { useProfilWatchers, storage } = await loadAsked();
    const view = await renderHook(() => useProfilWatchers());
    await flush();
    expect(mockPush).toHaveBeenCalledWith('/nv/pripominky');
    expect(await storage.getItem(SEEN_KEY)).toBe('3.0.0');

    mockPath = '/nv/pripominky';
    await view.rerender({});
    mockPath = '/nv/kompas';
    await view.rerender({});
    await flush();
    expect(mockPush).toHaveBeenCalledTimes(1);
  });

  it('stays away for someone who already saw it in this version', async () => {
    const { useProfilWatchers, storage } = await loadAsked();
    await storage.setItem(SEEN_KEY, '3.0.0');
    await renderHook(() => useProfilWatchers());
    await flush();
    expect(mockPush).not.toHaveBeenCalled();
  });

  it('stays away when reminders are already on', async () => {
    const { useProfilWatchers, settings } = await loadAsked();
    settings.setState({ pubReminderEnabled: true });
    await renderHook(() => useProfilWatchers());
    await flush();
    expect(mockPush).not.toHaveBeenCalled();
  });

  it('waits out the welcome session and non-tab screens', async () => {
    const { useProfilWatchers, onboarding } = await loadAsked();
    onboarding.setState({ firstLaunchSession: true });
    const view = await renderHook(() => useProfilWatchers());
    await flush();
    expect(mockPush).not.toHaveBeenCalled();

    mockPath = '/nv/hospoda/abc';
    await act(async () => onboarding.setState({ firstLaunchSession: false }));
    await flush();
    expect(mockPush).not.toHaveBeenCalled();

    mockPath = '/nv/kompas';
    await view.rerender({});
    await flush();
    expect(mockPush).toHaveBeenCalledWith('/nv/pripominky');
  });

  it('never stacks with the nickname prompt; the prompt follows once the offer closes', async () => {
    mockAccount.needsNickname = true;
    const { useProfilWatchers } = await loadAsked();
    const view = await renderHook(() => useProfilWatchers());
    await flush();
    expect(mockPush.mock.calls).toEqual([['/nv/pripominky']]);

    mockPath = '/nv/pripominky';
    await view.rerender({});
    await flush();
    mockPath = '/nv/kompas';
    await view.rerender({});
    await flush();
    expect(mockPush.mock.calls).toEqual([['/nv/pripominky'], ['/nv/dokoncit-ucet']]);
  });
});

describe('beer year opens by itself once', () => {
  /** Only the clock is fake; timers stay real for the awaited storage. */
  function today(date: Date) {
    jest.useFakeTimers({
      now: date,
      doNotFake: ['hrtime', 'nextTick', 'performance', 'queueMicrotask', 'requestAnimationFrame', 'cancelAnimationFrame', 'requestIdleCallback', 'cancelIdleCallback', 'setImmediate', 'clearImmediate', 'setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'],
    });
  }

  /** The other launch sheets are answered, so only the beer year is left. */
  async function loadQuiet(): Promise<Loaded> {
    const loaded = await loadAsked();
    loaded.settings.setState({ pubReminderEnabled: true });
    return loaded;
  }

  beforeEach(() => {
    today(new Date(2026, 11, 7, 20));
    mockAccount.session = { accountId: 'acc-1' };
  });

  it('opens over a tab once the recap has loaded with beers, and not again this launch', async () => {
    mockPrefetchWrapped.mockResolvedValue(true);
    const { useProfilWatchers } = await loadQuiet();
    const view = await renderHook(() => useProfilWatchers());
    await flush();
    expect(mockPrefetchWrapped).toHaveBeenCalledWith('acc-1');
    expect(mockPush.mock.calls).toEqual([['/nv/wrapped']]);

    mockPath = '/nv/wrapped';
    await view.rerender({});
    mockPath = '/nv/kompas';
    await view.rerender({});
    await flush();
    expect(mockPush).toHaveBeenCalledTimes(1);
    expect(mockPrefetchWrapped).toHaveBeenCalledTimes(1);
  });

  it('waits behind another launch sheet and comes once it closes', async () => {
    mockPrefetchWrapped.mockResolvedValue(true);
    const { useProfilWatchers } = load();
    const view = await renderHook(() => useProfilWatchers());
    await flush();
    expect(mockPush.mock.calls).toEqual([['/nv/verejne-noci']]);

    mockPath = '/nv/verejne-noci';
    await view.rerender({});
    mockPath = '/nv/kompas';
    await view.rerender({});
    await flush();
    expect(mockPush.mock.calls[1]).toEqual(['/nv/wrapped']);
  });

  it('stays away once the stories were seen, from here or from the diary or profile', async () => {
    const { useProfilWatchers, storage } = await loadQuiet();
    await storage.setItem(WRAPPED_SEEN_KEY, '1');
    await renderHook(() => useProfilWatchers());
    await flush();
    expect(mockPrefetchWrapped).not.toHaveBeenCalled();
    expect(mockPush).not.toHaveBeenCalled();
  });

  it('never opens on an error, an empty year or without an account', async () => {
    mockPrefetchWrapped.mockResolvedValue(false);
    const { useProfilWatchers } = await loadQuiet();
    const view = await renderHook(() => useProfilWatchers());
    await flush();
    expect(mockPush).not.toHaveBeenCalled();

    mockAccount.session = null;
    await view.rerender({});
    await flush();
    expect(mockPrefetchWrapped).toHaveBeenCalledTimes(1);
    expect(mockPush).not.toHaveBeenCalled();
  });

  it('drops a recap that finished loading after a switch to another account', async () => {
    let finish!: (ready: boolean) => void;
    mockPrefetchWrapped.mockReturnValueOnce(new Promise<boolean>((resolve) => (finish = resolve))).mockResolvedValue(false);
    const { useProfilWatchers } = await loadQuiet();
    const view = await renderHook(() => useProfilWatchers());
    await flush();

    mockAccount.session = { accountId: 'acc-2' };
    await view.rerender({});
    await act(async () => finish(true));
    await flush();
    expect(mockPrefetchWrapped.mock.calls).toEqual([['acc-1'], ['acc-2']]);
    expect(mockPush).not.toHaveBeenCalled();
  });

  it('is over after the last day of 2026', async () => {
    today(new Date(2027, 0, 1, 0, 0, 1));
    mockPrefetchWrapped.mockResolvedValue(true);
    const { useProfilWatchers } = await loadQuiet();
    await renderHook(() => useProfilWatchers());
    await flush();
    expect(mockPrefetchWrapped).not.toHaveBeenCalled();
    expect(mockPush).not.toHaveBeenCalled();
  });

  it('waits out the welcome session', async () => {
    mockPrefetchWrapped.mockResolvedValue(true);
    const { useProfilWatchers, onboarding } = await loadQuiet();
    onboarding.setState({ firstLaunchSession: true });
    await renderHook(() => useProfilWatchers());
    await flush();
    expect(mockPrefetchWrapped).not.toHaveBeenCalled();
  });
});
