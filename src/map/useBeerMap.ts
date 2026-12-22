import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { useFocusEffect } from 'expo-router';
import * as Location from 'expo-location';
import type { Region } from 'react-native-maps';
import { useShallow } from 'zustand/react/shallow';

import type { DevicePosition } from '@/compass/useDevicePosition';
import type { BeerSearchArea } from '@/data/beerSuggestionsClient';
import { updateCurrencyFromCoordinates } from '@/location/locationCurrency';
import {
  checkLocationPermission,
  ensureLocationPermission,
  type PermissionState,
} from '@/compass/permissions';
import { geohash8 } from '@/data/geohash';
import { fetchFriendsLive, type FriendPubActivity } from '@/data/friendsClient';
import { loadFriendsDashboardSnapshot } from '@/data/friendsSnapshot';
import {
  fetchPubsNear,
  getAllLoadedPubs,
  hydratePubsSnapshot,
  isRestaurant,
  type Pub,
} from '@/data/pubs';
import type { WireVisit } from '@/data/visitsClient';
import {
  backendPubSearchFilterKey,
  freshPriceCzks,
  pubMatchesPriceFilter,
  type PubSearchFilters,
} from '@/data/pubSearchFilters';
import {
  loadVisitsSnapshot,
  saveVisitsSnapshot,
  subscribeVisitsBoundary,
  visitsSnapshotGeneration,
} from '@/data/visitsSnapshot';
import { usePubStore } from '@/stores/pubStore';
import { selectIsSignedIn, useAccountStore } from '@/stores/accountStore';
import { useVisitedMarksStore } from '@/stores/visitedMarksStore';
import { allSessionsNewestFirst, useTallyStore, type TallySession } from '@/stores/tallyStore';
import {
  buildLivePubs,
  buildVisitedCities,
  buildVisitedPubs,
  withVisitedMarks,
  type LivePubSummary,
  type VisitedCitySummary,
  type VisitedPubSummary,
} from './mapModel';

const VIEWPORT_DEBOUNCE_MS = 250;
const LIVE_REFRESH_MS = 35_000;
const IDLE_LIVE_REFRESH_MS = 3 * 60_000;

let lastLivePull: { accountId: string | null; generation: number; at: number } | null = null;

function livePulledRecently(accountId: string | null, generation: number): boolean {
  return (
    lastLivePull !== null &&
    lastLivePull.accountId === accountId &&
    lastLivePull.generation === generation &&
    Date.now() - lastLivePull.at < LIVE_REFRESH_MS
  );
}
/** The map draws its own native location dot, so JS only needs one fix to
 *  centre the first view and one per tap on the locate button. */
const MOUNT_FIX_MAX_AGE_MS = 5 * 60 * 1000;
const LOCATE_FIX_MAX_AGE_MS = 15 * 1000;
const CACHED_FIX_REQUIRED_ACCURACY_M = 100;

async function readOneShotPosition(maxAgeMs: number): Promise<DevicePosition | null> {
  try {
    const fix =
      (await Location.getLastKnownPositionAsync({
        maxAge: maxAgeMs,
        requiredAccuracy: CACHED_FIX_REQUIRED_ACCURACY_M,
      })) ??
      (await Location.getCurrentPositionAsync({
        accuracy: Location.Accuracy.Balanced,
        // A passive map fix must not open Android's location-settings dialog on
        // every focus; the watcher it replaces never showed it either.
        mayShowUserSettingsDialog: false,
      }));
    const { latitude, longitude, accuracy } = fix.coords;
    if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) return null;
    // The removed watcher also kept the price currency in step with the country.
    void updateCurrencyFromCoordinates(latitude, longitude);
    return { lat: latitude, lng: longitude, accuracyMeters: accuracy ?? 999 };
  } catch {
    return null;
  }
}

const MAX_PUB_SEARCH_RADIUS_KM = 80;

function viewportRadiusKm(region: Region): number {
  return Math.min(100, Math.max(1, viewportCoverageKm(region) * 1.25));
}

/** Half-diagonal of the visible viewport (km) — what a fetch must actually
 *  cover. Passed to the pubs cache gate so a short pan that reveals uncovered
 *  map refetches instead of hitting the old fixed 2 km move threshold. */
function viewportCoverageKm(region: Region): number {
  const latKm = region.latitudeDelta * 111;
  const lngKm = region.longitudeDelta * 111 * Math.cos((region.latitude * Math.PI) / 180);
  return Math.hypot(latKm / 2, lngKm / 2);
}

function mergePubs(previous: Pub[], incoming: Pub[]): Pub[] {
  const map = new Map(previous.map((pub) => [pub.id, pub]));
  for (const pub of incoming) {
    map.delete(pub.id);
    map.set(pub.id, pub);
  }
  return [...map.values()]
    .filter((pub) => pub.venueKind !== 'not_pub')
    .slice(-600);
}

export interface BeerMapData {
  pubs: Pub[];
  /** The loaded pubs BEFORE the price cap. */
  loadedPubs: Pub[];
  /** Known reference prices of the loaded pubs BEFORE the price cap — feeds
   *  the filter sheet's histogram, which must show the full distribution. */
  nearbyPrices: number[];
  /** Area of the last pub search, for nearby beer suggestions in the filter. */
  searchArea: BeerSearchArea | null;
  visitedPubs: VisitedPubSummary[];
  visitedCities: VisitedCitySummary[];
  livePubs: LivePubSummary[];
  position: { lat: number; lng: number; accuracyMeters: number } | null;
  permissionState: PermissionState;
  loadingPubs: boolean;
  stale: boolean;
  requestPermission: () => Promise<void>;
  /** Take one fresh position fix (locate button); null without permission or a fix. */
  refreshPosition: () => Promise<DevicePosition | null>;
  loadRegion: (region: Region) => void;
  refresh: () => void;
}

export function useBeerMap(
  filters: PubSearchFilters,
  friendsLayerVisible = false,
): BeerMapData {
  // Fetch/cache identity deliberately EXCLUDES the price range: price filtering
  // is client-side over prices already attached to the loaded pubs, so moving
  // the price slider must never trigger a refetch or hide the catalogue.
  const filtersKey = backendPubSearchFilterKey(filters);
  const beerBrandKey = filters.beerBrand?.key ?? null;
  const amenityKeys = filters.amenityKeys;
  const includeOtherPlaces = filters.includeOtherPlaces === true;
  const priceMinCzk = filters.priceMinCzk;
  const priceMaxCzk = filters.priceMaxCzk;
  const includeRestaurants = filters.includeRestaurants === true;
  const hasFilters = Boolean(beerBrandKey || amenityKeys.length > 0);
  const [focused, setFocused] = useState(false);
  const [permissionState, setPermissionState] = useState<PermissionState>('undetermined');
  const [pubs, setPubs] = useState<Pub[]>(() => hasFilters ? [] : getAllLoadedPubs());
  const [loadedFiltersKey, setLoadedFiltersKey] = useState<string | null>(
    hasFilters ? null : filtersKey,
  );
  const [serverVisits, setServerVisits] = useState<WireVisit[]>([]);
  const [friendActivities, setFriendActivities] = useState<FriendPubActivity[]>([]);
  const [loadingPubs, setLoadingPubs] = useState(false);
  const [stale, setStale] = useState(false);
  const [refreshNonce, setRefreshNonce] = useState(0);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [requestedRegion, setRequestedRegion] = useState<Region | null>(null);
  const requestSerial = useRef(0);
  const forceNextPubFetch = useRef(false);
  const privateReadsSuspended = useRef(false);
  const shownTally = useRef<{ current: TallySession | null; history: TallySession[] } | null>(null);
  const tally = useTallyStore(
    useShallow((state) =>
      focused || !shownTally.current ? { current: state.current, history: state.history } : shownTally.current,
    ),
  );
  useEffect(() => {
    shownTally.current = tally;
  }, [tally]);
  const { current, history } = tally;
  const catalogRevision = usePubStore((state) => state.catalogRevision);
  const reportedPubIds = usePubStore((state) => state.reportedPubIds);
  const reportedCacheKeys = usePubStore((state) => state.reportedCacheKeys);
  const accountId = useAccountStore((state) => state.session?.accountId ?? null);
  const signedIn = useAccountStore(selectIsSignedIn);

  useFocusEffect(
    useCallback(() => {
      setFocused(true);
      return () => setFocused(false);
    }, []),
  );

  const [position, setPosition] = useState<DevicePosition | null>(null);
  const positionEnabled = focused && permissionState === 'granted';

  useEffect(() => {
    if (!positionEnabled) return;
    let cancelled = false;
    void readOneShotPosition(MOUNT_FIX_MAX_AGE_MS).then((next) => {
      if (!cancelled && next) setPosition(next);
    });
    return () => {
      cancelled = true;
    };
  }, [positionEnabled]);

  const refreshPosition = useCallback(async (): Promise<DevicePosition | null> => {
    if (!positionEnabled) return null;
    const next = await readOneShotPosition(LOCATE_FIX_MAX_AGE_MS);
    if (next) setPosition(next);
    return next;
  }, [positionEnabled]);

  useEffect(() => {
    let mounted = true;
    const refreshPermission = () => {
      void checkLocationPermission().then((state) => {
        if (mounted) setPermissionState(state);
      });
    };
    refreshPermission();
    const subscription = AppState.addEventListener('change', (state) => {
      if (state === 'active') refreshPermission();
    });
    return () => {
      mounted = false;
      subscription.remove();
    };
  }, []);

  useEffect(() => {
    if (hasFilters) return;
    let cancelled = false;
    void hydratePubsSnapshot().then(() => {
      if (!cancelled) {
        setPubs((previous) => mergePubs(previous, getAllLoadedPubs()));
        setLoadedFiltersKey(filtersKey);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [catalogRevision, filtersKey, hasFilters]);

  useEffect(
    () =>
      subscribeVisitsBoundary(() => {
        privateReadsSuspended.current = true;
        setServerVisits([]);
        setFriendActivities([]);
      }),
    [],
  );

  const diaryVisits = useAccountStore((state) =>
    state.diarySnapshot && state.diarySnapshot.accountId === state.session?.accountId
      ? state.diarySnapshot.data.visits
      : null,
  );
  useEffect(() => {
    if (!diaryVisits || privateReadsSuspended.current) return;
    setServerVisits(diaryVisits);
    void saveVisitsSnapshot(diaryVisits, visitsSnapshotGeneration());
  }, [diaryVisits]);

  const handledRefreshNonce = useRef(0);
  useEffect(() => {
    if (!focused) return;
    privateReadsSuspended.current = false;
    let cancelled = false;
    const generation = visitsSnapshotGeneration();
    if (refreshNonce !== handledRefreshNonce.current) {
      handledRefreshNonce.current = refreshNonce;
      void useAccountStore.getState().refreshDiarySnapshot();
    }
    void (async () => {
      const [visitSnapshot, friendSnapshot] = await Promise.all([
        loadVisitsSnapshot(),
        loadFriendsDashboardSnapshot(),
      ]);
      if (
        cancelled ||
        privateReadsSuspended.current ||
        generation !== visitsSnapshotGeneration()
      ) return;
      const { diarySnapshot, session } = useAccountStore.getState();
      const accountDiaryVisits = diarySnapshot && diarySnapshot.accountId === session?.accountId ? diarySnapshot.data.visits : null;
      setServerVisits((shown) => accountDiaryVisits ?? (shown.length ? shown : visitSnapshot));
      if (friendSnapshot) {
        setFriendActivities((shown) => (shown.length ? shown : friendSnapshot.dashboard.activeFriends));
      }
      if (!signedIn || livePulledRecently(accountId, generation)) return;

      const live = await fetchFriendsLive();
      if (
        cancelled ||
        privateReadsSuspended.current ||
        generation !== visitsSnapshotGeneration()
      ) return;
      setStale(live === null);
      if (live) {
        setFriendActivities(live.activeFriends);
        lastLivePull = { accountId, generation, at: Date.now() };
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [accountId, focused, refreshNonce, signedIn]);

  const hasLive = useMemo(
    () => buildLivePubs(friendActivities, nowMs).length > 0,
    [friendActivities, nowMs],
  );

  // Poll friends' live status at full rate only while it matters on screen:
  // someone is live (their markers must expire/update) or the friends layer is
  // open. Otherwise a slow poll still notices a friend who just sat down.
  const pollFriendsLive = hasLive || friendsLayerVisible;
  useEffect(() => {
    if (!focused || !signedIn) return;
    const timer = setInterval(() => {
      setNowMs(Date.now());
      if (privateReadsSuspended.current) return;
      const generation = visitsSnapshotGeneration();
      void fetchFriendsLive().then((live) => {
        if (
          live &&
          !privateReadsSuspended.current &&
          generation === visitsSnapshotGeneration()
        ) {
          setFriendActivities(live.activeFriends);
          lastLivePull = { accountId: useAccountStore.getState().session?.accountId ?? null, generation, at: Date.now() };
        }
      });
    }, pollFriendsLive ? LIVE_REFRESH_MS : IDLE_LIVE_REFRESH_MS);
    return () => clearInterval(timer);
  }, [focused, pollFriendsLive, signedIn]);

  useEffect(() => {
    if (!focused || !requestedRegion) return;
    const radiusKm = viewportRadiusKm(requestedRegion);
    // The current nearby endpoint is not a country-scale catalogue. Waiting for
    // a city/region zoom avoids a costly, misleading 100 km search on the Czech
    // overview while cached pubs and visited-city markers remain visible.
    if (radiusKm >= MAX_PUB_SEARCH_RADIUS_KM) return;
    const serial = ++requestSerial.current;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      const force = forceNextPubFetch.current;
      forceNextPubFetch.current = false;
      setLoadingPubs(true);
      void fetchPubsNear(requestedRegion.latitude, requestedRegion.longitude, controller.signal, {
        ...(force ? { force: true } : {}),
        radiusKm,
        coverageKm: Math.min(viewportCoverageKm(requestedRegion), radiusKm),
        beerBrandKey,
        amenityKeys,
        includeOtherPlaces,
      })
        .then(() => {
          if (serial !== requestSerial.current) return;
          const loaded = getAllLoadedPubs();
          setPubs((previous) => {
            if (hasFilters) return loaded;
            const compatiblePrevious = includeOtherPlaces
              ? previous
              : previous.filter(
                  (pub) => pub.discoveryKind === undefined || pub.discoveryKind === 'pub',
                );
            return mergePubs(compatiblePrevious, loaded);
          });
          setLoadedFiltersKey(filtersKey);
        })
        .catch(() => {
          if (serial === requestSerial.current) setStale(true);
        })
        .finally(() => {
          if (serial === requestSerial.current) setLoadingPubs(false);
        });
    }, VIEWPORT_DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
      requestSerial.current += 1;
    };
  }, [
    amenityKeys,
    beerBrandKey,
    filtersKey,
    focused,
    hasFilters,
    includeOtherPlaces,
    requestedRegion,
    refreshNonce,
  ]);

  const sessions = useMemo(
    () => allSessionsNewestFirst(current, history),
    [current, history],
  );
  const visitedMarks = useVisitedMarksStore((state) => state.marks);
  const visitedPubs = useMemo(
    () => withVisitedMarks(buildVisitedPubs(serverVisits, sessions, pubs), visitedMarks, pubs),
    [serverVisits, sessions, pubs, visitedMarks],
  );
  const visitedCities = useMemo(() => buildVisitedCities(visitedPubs), [visitedPubs]);
  const livePubs = useMemo(
    () => buildLivePubs(friendActivities, nowMs),
    [friendActivities, nowMs],
  );

  const requestPermission = useCallback(async () => {
    const next = await ensureLocationPermission({ openSettingsIfDenied: true });
    setPermissionState(next);
  }, []);

  const loadRegion = useCallback((region: Region) => setRequestedRegion(region), []);
  const refresh = useCallback(() => {
    forceNextPubFetch.current = true;
    setRefreshNonce((value) => value + 1);
  }, []);
  const visiblePubs = useMemo(() => {
    const loaded = loadedFiltersKey === filtersKey ? pubs : [];
    const discoverable = includeRestaurants ? loaded : loaded.filter((pub) => !isRestaurant(pub));
    if (reportedPubIds.length === 0 && reportedCacheKeys.length === 0) return discoverable;
    const ids = new Set(reportedPubIds);
    const cells = new Set(reportedCacheKeys);
    return discoverable.filter((pub) => !ids.has(pub.id) && !cells.has(geohash8(pub.lat, pub.lng)));
  }, [loadedFiltersKey, filtersKey, pubs, includeRestaurants, reportedPubIds, reportedCacheKeys]);
  const nearbyPrices = useMemo(() => freshPriceCzks(visiblePubs), [visiblePubs]);
  const pricedPubs = useMemo(
    () =>
      priceMinCzk === null && priceMaxCzk === null
        ? visiblePubs
        : visiblePubs.filter((pub) =>
            pubMatchesPriceFilter(pub, priceMinCzk, priceMaxCzk),
          ),
    [priceMaxCzk, priceMinCzk, visiblePubs],
  );

  const searchArea = useMemo(() => {
    if (!requestedRegion) return null;
    const radiusKm = viewportRadiusKm(requestedRegion);
    // No pub search runs at this zoom, so a menu beer could not be found.
    if (radiusKm >= MAX_PUB_SEARCH_RADIUS_KM) return null;
    return { lat: requestedRegion.latitude, lng: requestedRegion.longitude, radiusKm };
  }, [requestedRegion]);

  return {
    pubs: pricedPubs,
    loadedPubs: visiblePubs,
    nearbyPrices,
    searchArea,
    visitedPubs,
    visitedCities,
    livePubs,
    position,
    permissionState,
    loadingPubs,
    stale,
    requestPermission,
    refreshPosition,
    loadRegion,
    refresh,
  };
}
