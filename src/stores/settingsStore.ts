import { create } from 'zustand';
import { persist, createJSONStorage } from 'zustand/middleware';
import AsyncStorage from '@react-native-async-storage/async-storage';

import {
  DEFAULT_PRICE_CURRENCY,
  getCurrencyRate,
  setCurrencyRate,
  type PriceCurrency,
} from '@/utils/currency';
import { isBodyProfile, type BodyProfile } from '@/drinks/alcoholEstimate';

export type Mode = 'nearest' | 'surprise';
export type NavigationProvider = 'google' | 'mapy';
export type KompasView = 'map' | 'compass';
export interface HomePoint {
  lat: number;
  lng: number;
}

export const BEER_COUNT_REMINDER_INTERVAL_OPTIONS = [15, 20, 30, 45] as const;
export type BeerCountReminderIntervalMinutes =
  (typeof BEER_COUNT_REMINDER_INTERVAL_OPTIONS)[number];

interface SettingsState {
  mode: Mode;
  homePoint: HomePoint | null;
  navigationProvider: NavigationProvider;
  /** What the first tab opens on, and so what the tab is called. */
  kompasView: KompasView;
  maxDistanceKm: number | null;
  priceCurrency: PriceCurrency;
  priceCurrencyRate: number;
  hapticEnabled: boolean;
  soundEnabled: boolean;
  hideClosedPubs: boolean;
  preferRatedPubs: boolean;
  preferGardenPubs: boolean;
  hidePubNames: boolean;
  /** Map pins show how many beers were logged in each pub last week. */
  showPubBeers: boolean;
  marketingEmailsEnabled: boolean;
  pubReminderEnabled: boolean;
  /** One-shot reminder refreshed by each beer of an active evening. */
  beerCountReminderEnabled: boolean;
  /** Delay used for the first reminder and each user-confirmed follow-up. */
  beerCountReminderIntervalMinutes: BeerCountReminderIntervalMinutes;
  /** Day-of reminder of every dated tour on this phone. */
  tourRemindersEnabled: boolean;
  /** The tour detail asked once for notifications and was turned down or waved off. */
  tourReminderAskDismissed: boolean;
  /** Gentle "grab a water" nudge in the counter every few beers in a row. */
  waterNudgeEnabled: boolean;
  /** Local ping 20 minutes before tonight's last direct connection home. */
  homeTransitReminderEnabled: boolean;
  /** Local ping an hour before tonight's pub closes, with pubs open later. */
  closingTimeReminderEnabled: boolean;
  /** Parta push opt-in (notification permission only, decoupled from reminders). */
  friendPushEnabled: boolean;
  /** Whether the in-context Parta push prompt strip was already shown/dismissed. */
  friendPushPrompted: boolean;
  /**
   * The user explicitly turned Parta notifications OFF from the settings toggle.
   * Persisted so the launch/focus re-register (ensureFriendPushRegisteredIfGranted)
   * never forces the toggle back on over an opt-out. Cleared on an explicit enable.
   */
  friendPushOptedOut: boolean;
  surpriseSeed: number;
  lastSeenPartyStreak: number;
  /** Body numbers for the blood alcohol estimate, null until the user enters them. */
  bodyProfile: BodyProfile | null;
  /** The user turned the estimate off, so the counter stops offering its setup. */
  alcoholEstimateHidden: boolean;
  setMode: (m: Mode) => void;
  setHomePoint: (point: HomePoint | null) => void;
  setNavigationProvider: (provider: NavigationProvider) => void;
  setKompasView: (view: KompasView) => void;
  setMaxDistanceKm: (km: number | null) => void;
  setPriceCurrency: (currency: PriceCurrency, rateCzkPerUnit?: number) => void;
  setHapticEnabled: (v: boolean) => void;
  setSoundEnabled: (v: boolean) => void;
  setHideClosedPubs: (v: boolean) => void;
  setPreferRatedPubs: (v: boolean) => void;
  setPreferGardenPubs: (v: boolean) => void;
  setHidePubNames: (v: boolean) => void;
  setShowPubBeers: (v: boolean) => void;
  setMarketingEmailsEnabled: (v: boolean) => void;
  setPubReminderEnabled: (v: boolean) => void;
  setBeerCountReminderEnabled: (v: boolean) => void;
  setBeerCountReminderIntervalMinutes: (v: BeerCountReminderIntervalMinutes) => void;
  setTourRemindersEnabled: (v: boolean) => void;
  setTourReminderAskDismissed: (v: boolean) => void;
  setWaterNudgeEnabled: (v: boolean) => void;
  setHomeTransitReminderEnabled: (v: boolean) => void;
  setClosingTimeReminderEnabled: (v: boolean) => void;
  setFriendPushEnabled: (v: boolean) => void;
  setFriendPushPrompted: (v: boolean) => void;
  setFriendPushOptedOut: (v: boolean) => void;
  bumpSurpriseSeed: () => void;
  setLastSeenPartyStreak: (v: number) => void;
  setBodyProfile: (profile: BodyProfile | null) => void;
  setAlcoholEstimateHidden: (v: boolean) => void;
}

export const useSettingsStore = create<SettingsState>()(
  persist(
    (set) => ({
      mode: 'nearest',
      homePoint: null,
      navigationProvider: 'google',
      kompasView: 'map',
      maxDistanceKm: null,
      priceCurrency: DEFAULT_PRICE_CURRENCY,
      priceCurrencyRate: 1,
      hapticEnabled: true,
      soundEnabled: false,
      hideClosedPubs: true,
      preferRatedPubs: false,
      preferGardenPubs: false,
      hidePubNames: false,
      showPubBeers: true,
      marketingEmailsEnabled: false,
      pubReminderEnabled: false,
      beerCountReminderEnabled: true,
      beerCountReminderIntervalMinutes: 20,
      tourRemindersEnabled: true,
      tourReminderAskDismissed: false,
      // Explicit opt-in: a responsible-drinking nudge must never appear as an
      // unexpected judgment during an evening.
      waterNudgeEnabled: false,
      // Explicit opt-in: a notification nobody asked for is noise.
      homeTransitReminderEnabled: false,
      // On by default, but it never asks for notification permission by itself.
      closingTimeReminderEnabled: true,
      friendPushEnabled: false,
      friendPushPrompted: false,
      friendPushOptedOut: false,
      surpriseSeed: 1,
      lastSeenPartyStreak: 0,
      bodyProfile: null,
      alcoholEstimateHidden: false,

      setMode: (m) => set({ mode: m }),
      setHomePoint: (point) => set({ homePoint: point }),
      setNavigationProvider: (provider) => set({ navigationProvider: provider }),
      setKompasView: (view) => set({ kompasView: view }),
      setMaxDistanceKm: (km) => set({ maxDistanceKm: km }),
      setPriceCurrency: (currency, rateCzkPerUnit) => {
        const rate = rateCzkPerUnit ?? getCurrencyRate(currency) ?? 1;
        setCurrencyRate(currency, rate);
        set({ priceCurrency: currency, priceCurrencyRate: rate });
      },
      setHapticEnabled: (v) => set({ hapticEnabled: v }),
      setSoundEnabled: (v) => set({ soundEnabled: v }),
      setHideClosedPubs: (v) => set({ hideClosedPubs: v }),
      setPreferRatedPubs: (v) => set({ preferRatedPubs: v }),
      setPreferGardenPubs: (v) => set({ preferGardenPubs: v }),
      setHidePubNames: (v) => set({ hidePubNames: v }),
      setShowPubBeers: (v) => set({ showPubBeers: v }),
      setMarketingEmailsEnabled: (v) => set({ marketingEmailsEnabled: v }),
      setPubReminderEnabled: (v) => set({ pubReminderEnabled: v }),
      setBeerCountReminderEnabled: (v) => set({ beerCountReminderEnabled: v }),
      setBeerCountReminderIntervalMinutes: (v) =>
        set({ beerCountReminderIntervalMinutes: v }),
      setTourRemindersEnabled: (v) => set({ tourRemindersEnabled: v }),
      setTourReminderAskDismissed: (v) => set({ tourReminderAskDismissed: v }),
      setWaterNudgeEnabled: (v) => set({ waterNudgeEnabled: v }),
      setHomeTransitReminderEnabled: (v) => set({ homeTransitReminderEnabled: v }),
      setClosingTimeReminderEnabled: (v) => set({ closingTimeReminderEnabled: v }),
      setFriendPushEnabled: (v) => set({ friendPushEnabled: v }),
      setFriendPushPrompted: (v) => set({ friendPushPrompted: v }),
      setFriendPushOptedOut: (v) => set({ friendPushOptedOut: v }),
      bumpSurpriseSeed: () =>
        set((state) => ({ surpriseSeed: state.surpriseSeed + 1 })),
      setLastSeenPartyStreak: (v) => set({ lastSeenPartyStreak: v }),
      setBodyProfile: (profile) => set({ bodyProfile: profile }),
      setAlcoholEstimateHidden: (v) => set({ alcoholEstimateHidden: v }),
    }),
    {
      name: 'na-pivo-settings',
      storage: createJSONStorage(() => AsyncStorage),
      partialize: (state) => ({
        homePoint: state.homePoint,
        navigationProvider: state.navigationProvider,
        kompasView: state.kompasView,
        maxDistanceKm: state.maxDistanceKm,
        priceCurrency: state.priceCurrency,
        priceCurrencyRate: state.priceCurrencyRate,
        hapticEnabled: state.hapticEnabled,
        soundEnabled: state.soundEnabled,
        hideClosedPubs: state.hideClosedPubs,
        preferRatedPubs: state.preferRatedPubs,
        preferGardenPubs: state.preferGardenPubs,
        hidePubNames: state.hidePubNames,
        showPubBeers: state.showPubBeers,
        marketingEmailsEnabled: state.marketingEmailsEnabled,
        pubReminderEnabled: state.pubReminderEnabled,
        beerCountReminderEnabled: state.beerCountReminderEnabled,
        beerCountReminderIntervalMinutes: state.beerCountReminderIntervalMinutes,
        tourRemindersEnabled: state.tourRemindersEnabled,
        tourReminderAskDismissed: state.tourReminderAskDismissed,
        waterNudgeEnabled: state.waterNudgeEnabled,
        homeTransitReminderEnabled: state.homeTransitReminderEnabled,
        closingTimeReminderEnabled: state.closingTimeReminderEnabled,
        friendPushEnabled: state.friendPushEnabled,
        friendPushPrompted: state.friendPushPrompted,
        friendPushOptedOut: state.friendPushOptedOut,
        surpriseSeed: state.surpriseSeed,
        lastSeenPartyStreak: state.lastSeenPartyStreak,
        bodyProfile: state.bodyProfile,
        alcoholEstimateHidden: state.alcoholEstimateHidden,
      }),
      merge: (persisted, current) => {
        const state = { ...current, ...(persisted as Partial<SettingsState>) };
        return {
          ...state,
          mode: current.mode,
          bodyProfile: isBodyProfile(state.bodyProfile) ? state.bodyProfile : null,
          alcoholEstimateHidden: state.alcoholEstimateHidden === true,
          kompasView: state.kompasView === 'compass' ? 'compass' : 'map',
        };
      },
      onRehydrateStorage: () => (state) => {
        if (state?.priceCurrency && state.priceCurrencyRate > 0) {
          setCurrencyRate(state.priceCurrency, state.priceCurrencyRate);
        }
      },
      version: 2,
      migrate: (persistedState, version) => {
        const { showPubVisitors, ...state } = persistedState as Partial<SettingsState> & {
          showPubVisitors?: unknown;
        };
        return {
          ...state,
          // The old value was an implicit default, not recorded consent.
          ...(version < 1 ? { waterNudgeEnabled: false } : null),
          // The map counts people became counts of beers; an opt-out stays out.
          ...(version < 2 && typeof showPubVisitors === 'boolean'
            ? { showPubBeers: showPubVisitors }
            : null),
        } as SettingsState;
      },
    }
  )
);

export async function waitForSettingsHydration(): Promise<void> {
  const persist = useSettingsStore.persist;
  if (persist.hasHydrated()) return;

  await new Promise<void>((resolve) => {
    const unsubscribe = persist.onFinishHydration(() => {
      unsubscribe();
      resolve();
    });

    if (persist.hasHydrated()) {
      unsubscribe();
      resolve();
    } else {
      void persist.rehydrate();
    }
  });
}
