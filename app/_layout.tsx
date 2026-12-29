import { DarkTheme, Stack, ThemeProvider, useRouter, usePathname, type Href } from 'expo-router';
import { useFonts } from 'expo-font';
import { hideAsync, preventAutoHideAsync } from 'expo-splash-screen';
import { StatusBar } from 'expo-status-bar';
import { AppState, Linking, Platform } from 'react-native';
import { GestureHandlerRootView } from 'react-native-gesture-handler';
import { SafeAreaProvider } from 'react-native-safe-area-context';
import { useEffect, useRef, useState } from 'react';

import { Colors } from '@/theme/colors';
import { flushPubReportQueue } from '@/data/pubReportQueue';
import { flushPubNameCorrectionsQueue } from '@/data/pubNameCorrectionsQueue';
import { flushFeedbackQueue } from '@/data/feedbackQueue';
import { flushCommunityQueue } from '@/data/communityQueue';
import {
  flushAddedPubsQueue,
  restoreQueuedAddedPubs,
  syncOwnAddedPubs,
} from '@/data/addedPubsQueue';
import { flushDrinksQueue } from '@/data/drinksQueue';
import { flushDeleteDrinksQueue } from '@/data/deleteDrinksQueue';
import { flushUpdateDrinksQueue } from '@/data/updateDrinksQueue';
import { restorePubRatings } from '@/data/pubRatingsSync';
import { installPubFavoritesSync, restorePubFavorites } from '@/data/pubFavoritesSync';
import { flushPubFavoritesQueue } from '@/data/pubFavoritesQueue';
import { flushVisitedMarksQueue, installVisitedMarksSync, restoreVisitedMarks } from '@/data/visitedMarksSync';
import { installPubAmenitiesSync, restorePubAmenities } from '@/data/pubAmenitiesSync';
import { flushPubRatingsQueue } from '@/data/pubRatingsQueue';
import { flushPubAmenitiesQueue } from '@/data/pubAmenitiesQueue';
import {
  pulledRecently,
  trackForegroundPull,
  type ForegroundPull,
} from '@/data/foregroundPulls';
import { flushVisitsQueue } from '@/data/visitsQueue';
import { flushFriendsQueue } from '@/data/friendsQueue';
import { fetchPartaBadge } from '@/data/friendsClient';
import {
  consumeAndClaimPendingInviteCode,
  parseInviteCodeFromUrl,
  stashPendingInviteCode,
} from '@/data/friendInviteLink';
import { flushBeerCheckinsQueue } from '@/data/beerCheckinsQueue';
import { flushNightsQueue } from '@/data/nightsQueue';
import { flushSharingPrefs } from '@/data/sharingPrefsClient';
import { flushTourRunQueue } from '@/data/tourRunQueue';
import { flushBeerPhotosQueue } from '@/data/beerPhotosQueue';
import { seedDrinksFromHistory } from '@/data/drinksHistorySync';
import { seedVisitsFromHistory } from '@/data/visitsSync';
import {
  installClientTelemetry,
  setTelemetrySession,
  trackClientEvent,
} from '@/data/telemetryClient';
import { flushWalkingDistance } from '@/data/walkingTelemetry';
import { flushAccountPreferences, getCachedAuthenticationState } from '@/data/account';
import { installBackendLocaleHeader } from '@/data/localeHeader';
import { useAccountStore, selectIsSignedIn } from '@/stores/accountStore';
import { useOnboardingStore } from '@/stores/onboardingStore';
import { usePubStore } from '@/stores/pubStore';
import { useReleaseStore } from '@/stores/releaseStore';
import { onTallySessionClosed, useTallyStore } from '@/stores/tallyStore';
import { usePartaSignalStore } from '@/stores/partaSignalStore';
import {
  consumeInitialTourInviteTap,
  ensureFriendPushRegisteredIfGranted,
  subscribeTourInviteTap,
} from '@/notifications/friendPush';
import {
  consumeInitialBeerOnTapTap,
  subscribeBeerOnTapTap,
  type BeerOnTapPub,
} from '@/notifications/beerWatchPush';
import { syncBeerWatchLocation } from '@/beerWatch/beerWatchLocation';
import { useBeerWatchStore } from '@/stores/beerWatchStore';
import { refreshCurrencyFromLastKnownLocation } from '@/location/locationCurrency';
import {
  cancelPendingPubReminder,
  consumeInitialPubReminderTap,
  initializePubReminderNotifications,
  refreshPubReminderGeofences,
  registerInvitationActions,
  subscribeFriendPushReceived,
  subscribePubReminderTap,
  type FriendTapPayload,
} from '@/notifications/pubReminderNotifications';
import {
  consumeInitialBeerCountReminderTap,
  initializeBeerCountReminderNotifications,
  subscribeBeerCountReminderTap,
} from '@/notifications/beerCountReminder';
import {
  consumeInitialTourReminderTap,
  subscribeTourReminderTap,
  syncTourReminders,
} from '@/notifications/tourReminder';
import {
  initializeLiveBeerActivity,
  reconcileLiveBeerActivityAndAutoArchive,
} from '@/liveActivity/liveBeerActivity';
import {
  consumeInitialClosingTimeTap,
  initializeClosingTimeReminder,
  subscribeClosingTimeTap,
} from '@/notifications/closingTimeReminder';
import { initializeHomeTransitReminder } from '@/notifications/homeTransitReminder';
import { initializeHomeTransit, refreshHomeTransit } from '@/transit/homeTransitSync';
import { answerFromPush } from '@/newlook/screens/parta/planActions';
import { C as NewLookColors, FontFiles as NewLookFontFiles } from '@/newlook/theme';
import { hydratePubsSnapshot } from '@/data/pubs';
import { autopublishClosedNight } from '@/data/nightAutopublish';
import { afterFirstScreen } from '@/navigation/firstScreen';
import { ProductTelemetryTracker } from '@/navigation/ProductTelemetryTracker';

// The native stack paints its container with the theme background, and a fast back swipe overshoots onto it.
const NAV_THEME = { ...DarkTheme, colors: { ...DarkTheme.colors, background: NewLookColors.bg } };

/** Every route outside app/nv falls back to its start, so a deep link into /nv survives a cold start. */
function NewLookGate() {
  const router = useRouter();
  const pathname = usePathname();
  useEffect(() => {
    if (!pathname.startsWith('/nv')) router.replace('/nv' as Href);
  }, [pathname, router]);
  return null;
}

/**
 * One-time gate: when the onboarding store resolves 'show' (fresh install or
 * signed-out existing install, never completed), replace the stack root with
 * the welcome pager. Stays out of the way of a Parta invite deep link — the
 * invite screen wins, and the decision stays 'show' so the gate fires once the
 * invite closes.
 */
function OnboardingGate() {
  const router = useRouter();
  const pathname = usePathname();
  const decision = useOnboardingStore((s) => s.decision);

  useEffect(() => {
    if (
      decision === 'show' &&
      pathname.startsWith('/nv') &&
      pathname !== '/nv/onboarding' &&
      !pathname.startsWith('/nv/pozvanka-do-party') &&
      !pathname.startsWith('/nv/tour-verejna')
    ) {
      router.replace('/nv/onboarding' as Href);
    }
  }, [decision, pathname, router]);

  return null;
}

/**
 * Seed the Parta tab badge once on launch with a single cheap live fetch, so
 * pending requests / live friends surface before the user first opens Parta.
 * Only for signed-in accounts (anonymous devices have no social graph); silent on
 * failure. No polling — the bounded poll stays inside PartaScreen.
 */
function seedPartaBadge(): void {
  if (!selectIsSignedIn(useAccountStore.getState())) return;
  void fetchPartaBadge().then((badge) => {
    if (!badge) return;
    usePartaSignalStore.getState().setSignal({
      pendingRequests: badge.incomingCount,
      unread: badge.unreadCount,
      unreadMessages: badge.unreadMessages,
      liveNow: badge.liveNow,
    });
  });
}

function currentAccountId(): string | null {
  return useAccountStore.getState().session?.accountId ?? null;
}

/** Run a server pull and remember it only when it reached the server. */
function trackPull(name: ForegroundPull, run: () => Promise<boolean>): Promise<boolean> {
  return trackForegroundPull(name, run, currentAccountId);
}

function refreshBeerWatches(pullFromServer: boolean): void {
  if (!currentAccountId()) return;
  const pulled = pullFromServer
    ? trackPull('beerWatches', () => useBeerWatchStore.getState().refresh())
    : Promise.resolve(true);
  void pulled.then(() => syncBeerWatchLocation());
}

function restoreAndFlushAddedPubsQueue(pullOwnAddedPubs = true): void {
  void restoreQueuedAddedPubs()
    .then((restoredCount) => {
      if (restoredCount > 0) {
        usePubStore.getState().bumpCatalogRevision();
      }
      return flushAddedPubsQueue()
        .then(() => (pullOwnAddedPubs ? trackPull('addedPubs', syncOwnAddedPubs) : undefined))
        .then(() => restoredCount);
    })
    .then((restoredCount) => {
      if (restoredCount > 0) {
        usePubStore.getState().bumpCatalogRevision();
      }
    });
}

// Every backend request carries Accept-Language from the first render on.
installBackendLocaleHeader();

preventAutoHideAsync().catch(() => {
  // ignore — splash may already be hidden
});

// Kick the first-run decision off at module scope, BEFORE any component
// mounts: launch effects write persisted stores within the first frames
// (tally auto-archive, currency restore, queue flushes), and decide()'s
// existing-install key sniff must enqueue its AsyncStorage reads ahead of
// those writes or a fresh install gets misread as an upgrade.
const onboardingDecisionPromise = useOnboardingStore
  .getState()
  .decide(getCachedAuthenticationState);

// Expo Router opens the invite screen itself (+native-intent). This only
// stashes the launch code, and the launch claim waits until it is stored.
const launchInviteStashed = Linking.getInitialURL()
  .then(async (url) => {
    const code = parseInviteCodeFromUrl(url);
    if (code) await stashPendingInviteCode(code);
  })
  .catch(() => undefined);

// The first screen is the map; its saved pubs load while the fonts do.
void hydratePubsSnapshot();

export default function RootLayout() {
  const [fontsLoaded, fontError] = useFonts(NewLookFontFiles);
  const router = useRouter();
  const pathname = usePathname();
  const pathnameRef = useRef(pathname);
  const [telemetryReady, setTelemetryReady] = useState(false);
  useEffect(() => {
    pathnameRef.current = pathname;
  }, [pathname]);
  // Hold the splash until the first-run decision resolves too, so a fresh
  // install fades straight into the onboarding instead of flashing the compass.
  const onboardingDecision = useOnboardingStore((s) => s.decision);
  const onboardingDecided = onboardingDecision !== 'pending';

  useEffect(() => {
    if ((fontsLoaded || fontError) && onboardingDecided) {
      hideAsync().catch(() => undefined);
    }
  }, [fontsLoaded, fontError, onboardingDecided]);

  useEffect(() => {
    installClientTelemetry();
    return afterFirstScreen(() => {
      void initializePubReminderNotifications();
      void initializeBeerCountReminderNotifications();
      void syncTourReminders();
      void initializeLiveBeerActivity();
      initializeHomeTransit();
      initializeHomeTransitReminder();
      initializeClosingTimeReminder();
      void refreshCurrencyFromLastKnownLocation();
    });
  }, []);

  useEffect(() => {
    // Tapping a "nejsi v hospodě?" reminder jumps straight to the beer counter.
    // Handle both a running app (listener) and a cold start from the tap.
    const navigateToCounter = () => router.push('/nv/stamgast' as Href);
    // A friend push tap forces a Parta refresh (and scroll to its payload row).
    const navigateToFriends = (payload?: FriendTapPayload) => {
      router.push('/nv/parta' as Href);
      // An answer given under the push goes first, so the ticket opens already answered.
      const answered = payload?.activityId && payload.answer ? answerFromPush(payload.activityId, payload.answer) : null;
      const refresh = () => usePartaSignalStore.getState().requestRefresh(payload ?? undefined);
      if (answered) void answered.then(refresh);
      else refresh();
    };
    // A tour reminder opens its plan; a plan deleted since falls back to the list.
    const navigateToTour = (planId: string | null) =>
      router.push((planId ? { pathname: '/nv/tour-pruchod', params: { id: planId } } : '/nv/tour') as Href);
    // A tour invite tap opens the tour's link screen, where the friend says Jdu or Nejdu.
    const openTourInvite = (token: string) =>
      router.push({ pathname: '/nv/tour-verejna', params: { token } } as Href);
    const openBeerOnTapPub = ({ key, name, lat, lng }: BeerOnTapPub) =>
      router.push({ pathname: '/nv/hospoda/[id]', params: { id: key, name, lat: String(lat), lng: String(lng) } } as Href);
    if (fontsLoaded || fontError) {
      void consumeInitialPubReminderTap(navigateToCounter, navigateToFriends);
      void consumeInitialBeerCountReminderTap(navigateToCounter);
      void consumeInitialTourReminderTap(navigateToTour);
      void consumeInitialTourInviteTap(openTourInvite);
      void consumeInitialBeerOnTapTap(openBeerOnTapPub);
      void consumeInitialClosingTimeTap(openBeerOnTapPub);
    }
    const pubSubscription = subscribePubReminderTap(navigateToCounter, navigateToFriends);
    const beerCountSubscription = subscribeBeerCountReminderTap(navigateToCounter);
    const tourSubscription = subscribeTourReminderTap(navigateToTour);
    const tourInviteSubscription = subscribeTourInviteTap(openTourInvite);
    const beerOnTapSubscription = subscribeBeerOnTapTap(openBeerOnTapPub);
    const closingTimeSubscription = subscribeClosingTimeTap(openBeerOnTapPub);
    return () => {
      pubSubscription.remove();
      beerCountSubscription.remove();
      tourSubscription.remove();
      tourInviteSubscription.remove();
      beerOnTapSubscription.remove();
      closingTimeSubscription.remove();
    };
  }, [fontsLoaded, fontError, router]);

  // A closed evening may publish itself to Výčep when the account asked for it.
  useEffect(() => onTallySessionClosed(autopublishClosedNight), []);

  useEffect(() => {
    const subscription = Linking.addEventListener('url', ({ url }) => {
      const code = parseInviteCodeFromUrl(url);
      if (code) void stashPendingInviteCode(code);
    });
    return () => subscription.remove();
  }, []);

  useEffect(() => {
    let hadActiveCounterSession = (useTallyStore.getState().current?.drinks.length ?? 0) > 0;
    if (hadActiveCounterSession) void cancelPendingPubReminder();

    return useTallyStore.subscribe((state) => {
      const hasActiveCounterSession = (state.current?.drinks.length ?? 0) > 0;
      if (hasActiveCounterSession && !hadActiveCounterSession) {
        void cancelPendingPubReminder();
      }
      hadActiveCounterSession = hasActiveCounterSession;
    });
  }, []);

  useEffect(() => {
    // A friend push received while the app is foregrounded (on any tab) nudges the
    // Parta badge, so it reacts without waiting for a background→foreground cycle
    // or a Parta focus (§D1). Request/accept pushes also reload an already-visible
    // Parta screen; the next dashboard/live fetch reconciles the counts.
    void registerInvitationActions();
    const subscription = subscribeFriendPushReceived((kind, activityId, chat) => {
      const signal = usePartaSignalStore.getState();
      signal.bumpFromPush(kind, activityId, chat);
      if (kind === 'friend_request' || kind === 'friend_accepted') {
        signal.requestRefresh();
      }
    });
    return () => subscription.remove();
  }, []);

  useEffect(() => {
    // Fire-and-forget: ensure an anonymous device account exists. Non-blocking.
    // Once the attempt settles, telemetry can include the bearer auth header so
    // usage counters attach to the anonymous account when possible.
    void useAccountStore
      .getState()
      .initAccount()
      .finally(() => {
        const session = useAccountStore.getState().session;
        setTelemetrySession(session);
        setTelemetryReady(true);
        // Account hydration may restore the legacy CZK/EUR preference after the
        // launch-time location check, so let the cached country win once more.
        afterFirstScreen(() => void refreshCurrencyFromLastKnownLocation());
        void trackClientEvent({ event: 'app_open', severity: 'info' });
        // A Parta invite deep link tapped before the account existed was stashed;
        // now that an account is ready, claim it (fires a Parta refresh on success).
        void launchInviteStashed.then(() => consumeAndClaimPendingInviteCode());
        // Light up the Parta tab badge without waiting for the first Parta visit.
        seedPartaBadge();
        refreshBeerWatches(true);
        // Existing installs may hold local diary drinks from before /v1/drinks
        // sync existed. Seed only after account initialization has settled so
        // the private history cannot race a session rotation.
        void seedDrinksFromHistory();
      });
  }, []);

  useEffect(() => {
    // First-run decision (kicked off at module scope) MUST resolve before the
    // release check: on a fresh install checkForUpdate() writes the
    // `na-pivo-release` baseline, one of the keys decide() reads to tell a
    // fresh install from an upgrade. Then, fire-and-forget: after an app
    // update, surface the "what's new" popup. Waits for persisted state
    // internally and never throws — a miss just retries next launch.
    void onboardingDecisionPromise.finally(() => {
      void useReleaseStore.getState().checkForUpdate();
    });
  }, []);

  useEffect(() => {
    const unsubscribeFavorites = installPubFavoritesSync();
    return unsubscribeFavorites;
  }, []);

  useEffect(() => installVisitedMarksSync(), []);

  useEffect(() => {
    // Install the "Zmapuj hospodu" amenity-vote push subscriber once for the
    // process lifetime: it diffs every store change into a queued per-amenity
    // upsert/delete tombstone.
    const unsubscribeAmenities = installPubAmenitiesSync();
    return unsubscribeAmenities;
  }, []);

  useEffect(() => {
    // Fire-and-forget: re-send pub reports and feedback whose first delivery
    // failed. Runs on launch and whenever the app returns to the foreground;
    // never throws.
    const cancelLaunchSync = afterFirstScreen(() => {
      void flushPubReportQueue();
      void flushPubNameCorrectionsQueue();
      void flushFeedbackQueue();
      void flushCommunityQueue();
      restoreAndFlushAddedPubsQueue();
      void flushDrinksQueue();
      void flushDeleteDrinksQueue();
      void flushUpdateDrinksQueue();
      // Personal ratings: pull + merge the server set (LWW), pushing local-newer
      // ratings, then flush. Visits: one-time seed of existing history, then flush.
      void trackPull('ratings', () => restorePubRatings());
      void trackPull('favorites', () => restorePubFavorites());
      void trackPull('visitedMarks', () => restoreVisitedMarks());
      // Amenity votes: same pull + merge + push + flush as ratings (spec §4.7).
      void trackPull('amenities', () => restorePubAmenities());
      void seedVisitsFromHistory();
      void flushVisitsQueue();
      // Parta: retry queued RSVP/cinknutí/reactions, and light up push for
      // existing notification-permission grantees without a prompt (Parta 3.0).
      void flushFriendsQueue();
      void flushBeerCheckinsQueue();
      void flushBeerPhotosQueue();
      // Výčep: retry queued night publishes/unpublishes and round reactions.
      void flushNightsQueue();
      void flushTourRunQueue();
      void flushAccountPreferences();
      void flushSharingPrefs();
      void ensureFriendPushRegisteredIfGranted();
    });
    // Live Activity initialization and every foreground/focus sweep reconcile
    // lock-screen additions before applying the tally's idle cutoff.
    const subscription = AppState.addEventListener('change', (state) => {
      if (state === 'active') {
        // Rehydrate credentials that were temporarily unavailable, then validate
        // a signed-in session. Only a real 401 opens the recovery screen; an
        // offline/server failure keeps the previous state intact.
        void useAccountStore.getState().resumeSession().then((result) => {
          if (result === 'invalid') {
            if (!pathnameRef.current.startsWith('/nv/prihlaseni')) router.push('/nv/prihlaseni' as Href);
            return;
          }
          // Retry a deferred history seed only after resume has settled.
          void seedDrinksFromHistory();
        });
        void trackClientEvent({ event: 'app_foreground', severity: 'info' });
        // Every queue FLUSH below runs on each foreground. A server PULL that
        // succeeded in the last few minutes is skipped (see foregroundPulls).
        const accountId = currentAccountId();
        const pull = (name: ForegroundPull) => !pulledRecently(name, accountId);
        // Commit any lock-screen `+ pivo` taps before applying the idle cutoff;
        // the native action's timestamp may be the latest activity tonight.
        void reconcileLiveBeerActivityAndAutoArchive();
        void flushPubReportQueue();
        void flushPubNameCorrectionsQueue();
        void flushFeedbackQueue();
        void flushCommunityQueue();
        restoreAndFlushAddedPubsQueue(pull('addedPubs'));
        void flushDrinksQueue();
        void flushDeleteDrinksQueue();
        void flushUpdateDrinksQueue();
        // restore* = flush + pull + merge; a throttled foreground still flushes.
        if (pull('ratings')) void trackPull('ratings', () => restorePubRatings());
        else void flushPubRatingsQueue();
        if (pull('favorites')) void trackPull('favorites', () => restorePubFavorites());
        else void flushPubFavoritesQueue();
        if (pull('visitedMarks')) void trackPull('visitedMarks', () => restoreVisitedMarks());
        else void flushVisitedMarksQueue();
        if (pull('amenities')) void trackPull('amenities', () => restorePubAmenities());
        else void flushPubAmenitiesQueue();
        void flushVisitsQueue();
        void flushFriendsQueue();
        void ensureFriendPushRegisteredIfGranted();
        refreshBeerWatches(pull('beerWatches'));
        void flushBeerCheckinsQueue();
        void flushBeerPhotosQueue();
        void flushNightsQueue();
        void flushTourRunQueue();
        void flushAccountPreferences();
        void flushSharingPrefs();
        if (pull('diary')) {
          void trackPull('diary', () => useAccountStore.getState().refreshDiarySnapshot());
        }
        // Re-seed pub geofences for wherever the user is now (no-op when the
        // feature is off; cheap unless they moved a few km since last fetch).
        if ((useTallyStore.getState().current?.drinks.length ?? 0) > 0) {
          void cancelPendingPubReminder();
        }
        void refreshPubReminderGeofences();
        void syncTourReminders();
        // Tonight's last connection home; skipped while the answer is fresh.
        void refreshHomeTransit();
      } else {
        flushWalkingDistance();
      }
    });
    // Pulling down Android's notification drawer does not change AppState; it
    // emits blur/focus instead. Reconcile the native action as soon as the user
    // returns so its counter and selected beer cannot drift from the diary.
    const focusSubscription =
      Platform.OS === 'android'
        ? AppState.addEventListener('focus', () => {
            void reconcileLiveBeerActivityAndAutoArchive();
            void flushNightsQueue();
          })
        : null;
    return () => {
      cancelLaunchSync();
      flushWalkingDistance();
      subscription.remove();
      focusSubscription?.remove();
    };
  }, [router]);

  if (!fontsLoaded && !fontError) {
    return null;
  }

  return (
    <GestureHandlerRootView style={{ flex: 1, backgroundColor: Colors.stout }}>
      <SafeAreaProvider>
        <ThemeProvider value={NAV_THEME}>
          <StatusBar style="light" />
          <Stack
            screenOptions={{
              headerShown: false,
              contentStyle: { backgroundColor: Colors.stout },
              animation: 'fade',
            }}
          >
            <Stack.Screen name="nv" options={{ animation: 'none', gestureEnabled: false }} />
          </Stack>
          <OnboardingGate />
          <NewLookGate />
          <ProductTelemetryTracker
            enabled={
              telemetryReady &&
              onboardingDecided &&
              !(onboardingDecision === 'show' && pathname !== '/nv/onboarding')
            }
          />
        </ThemeProvider>
      </SafeAreaProvider>
    </GestureHandlerRootView>
  );
}
