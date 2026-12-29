import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ScrollView, View } from 'react-native';
import Animated, { LayoutAnimationConfig } from 'react-native-reanimated';
import * as Linking from 'expo-linking';
import { useFocusEffect, useRouter } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { create } from 'zustand';

import { formatClock, formatPromile, useAlcoholEstimate } from '@/counter/useAlcoholEstimate';
import { placeKey, removeCountedDrink, type CountableDrink } from '@/counter/countDrink';
import { fetchBeerPage, submitBeerStyle, type BeerDegree, type StyleAnswer } from '@/data/beersClient';
import { trackCounterTabOpened } from '@/data/counterTelemetry';
import { cancelQueuedPubBroadcasts } from '@/data/friendsQueue';
import { trackClientEvent } from '@/data/telemetryClient';
import { normalizeBeerName } from '@/data/communityHours';
import { trackUiInteraction } from '@/data/uxTelemetry';
import { isContextPubKey, normalizeDrinkType } from '@/drinks/drinkTypes';
import { useNowTick } from '@/friends/useNowTick';
import { beerCountLabel, t } from '@/i18n';
import { useHomeTransitStore } from '@/stores/homeTransitStore';
import { useSettingsStore } from '@/stores/settingsStore';
import {
  drinkingDayKey,
  resumableSession,
  sessionCount,
  sessionDayKey,
  sessionLastActivityMs,
  sessionTotalCzk,
  tonightSittings,
  useTallyStore,
  type TallyDrink,
  type TallySession,
} from '@/stores/tallyStore';
import { useToursStore } from '@/stores/toursStore';
import { pubFromStop } from '@/tours/counterLink';
import { runGlance } from '@/tours/glance';
import { formatDepartureTime, idosConnectionUrl, isUpcomingDeparture } from '@/transit/homeTransit';
import { formatPrice } from '@/utils/currency';

import { AvatarSlot, BottomFade, TabHeader, TopFade, useTabBarSpace } from '../../components/chrome';
import { BookTab } from '../../duo/BookTab';
import { useBook, useIsDuo } from '../../duo/layout';
import { Icon, type IconName } from '../../components/Icon';
import { Button, D, IconButton, Press, Segmented, Stack, T, Tile } from '../../components/ui';
import { fadeIn, fadeOut, riseIn, sinkOut } from '../../motion';
import { C, SCREEN_X, s, shadow } from '../../theme';
import { useHidePubNames } from '../../hiddenPubNames';
import { dialog, toast } from '../../ui/store';
import { TourRunContent } from '../tour/TourScreens';
import { useTourSegment } from '../tour/tourSegment';
import { useCounterSegment } from './counterSegment';
import { logDrink, useCounterNudges } from './counterActions';
import { DegreePicker, KindPicker } from '../piva/StylePicker';
import { FriendEveningCard, leaveFriendHome, useFriendHomeEvening } from '../parta/FriendEveningCard';
import { joinNames, personInitial } from '../parta/partaModel';
import { CounterTalk } from '../parta/Talk';
import { useTablemates } from '../parta/tablemates';
import { DiaryView } from './DiaryView';
import { drinkActions } from './EveningSheets';
import { durationLabel, nameStatesDegree, servingLine } from './stamgastFormat';
import { OUTSIDE_ICON, currentCountPlace, useCountPlace, useCountPlaceHost, useNvPlaceStore } from './placeStore';

type Mode = 'pocitat' | 'denik' | 'tour';

function useTourGlance() {
  const activeRun = useToursStore((st) => st.activeRun);
  const now = useNowTick();
  useEffect(() => {
    void useToursStore.getState().hydrate();
  }, []);
  return useMemo(() => ({ run: activeRun, glance: runGlance(activeRun, now) }), [activeRun, now]);
}

// What I already answered about the beer just logged, so a question does not come back.
const useBeerAnswered = create<{ name: string | null; kind: boolean; degree: boolean }>(() => ({ name: null, kind: false, degree: false }));

type BeerQuestion = { key: string; step: 'kind' | 'degree' };

/** The next question about the beer just logged: its kind, then its degrees, only while nobody settled them. */
function useBeerQuestion(beerName: string | null): BeerQuestion | null {
  const [known, setKnown] = useState<{ name: string; key: string; kind: boolean; degree: boolean } | null>(null);
  const answered = useBeerAnswered();
  useEffect(() => {
    if (!beerName) return;
    const controller = new AbortController();
    void fetchBeerPage({ beerName }, null, controller.signal).then((page) => {
      if (controller.signal.aborted || !page?.productKey) return;
      setKnown({ name: beerName, key: page.productKey, kind: !page.styleSettled && !page.myStyle, degree: !page.degree && !page.myDegree && !nameStatesDegree(beerName) });
    });
    return () => controller.abort();
  }, [beerName]);
  if (!known || known.name !== beerName) return null;
  const done = answered.name === beerName ? answered : { kind: false, degree: false };
  if (known.kind && !done.kind) return { key: known.key, step: 'kind' };
  if (known.degree && !done.degree) return { key: known.key, step: 'degree' };
  return null;
}

export function StamgastScreen() {
  const insets = useSafeAreaInsets();
  const tabSpace = useTabBarSpace();
  useCountPlaceHost();
  const { glance } = useTourGlance();
  const tourActive = !!glance;
  const [stored, setStored] = useState<Mode>('pocitat');
  const [headerH, setHeaderH] = useState(0);
  const tourRequested = useTourSegment((st) => st.requested);
  const [seenTourRequest, setSeenTourRequest] = useState(0);
  if (tourRequested !== seenTourRequest) {
    setSeenTourRequest(tourRequested);
    setStored('tour');
  }
  const counterRequested = useCounterSegment((st) => st.requested);
  const [seenCounterRequest, setSeenCounterRequest] = useState(counterRequested);
  if (counterRequested !== seenCounterRequest) {
    setSeenCounterRequest(counterRequested);
    setStored('pocitat');
  }
  const mode = stored === 'tour' && !tourActive ? 'pocitat' : stored;
  // The tab mounts before the tally may have loaded; the counter counts as opened the first time it is on screen.
  const counterOpened = useRef(false);
  useFocusEffect(
    useCallback(() => {
      if (mode !== 'pocitat' || counterOpened.current) return;
      counterOpened.current = true;
      void trackCounterTabOpened((useTallyStore.getState().current?.drinks.length ?? 0) > 0);
    }, [mode]),
  );
  const changeMode = (next: Mode) => {
    if (next !== mode && next !== 'tour') trackUiInteraction(next === 'pocitat' ? 'beer_counter_segment' : 'beer_diary_segment', 'select');
    setStored(next);
  };
  const copy = t.nv.stamgast;
  const { book } = useBook();
  const duo = useIsDuo();
  // On the open Duo the diary is the right half, so the left half keeps counting.
  const leftMode = book && mode === 'denik' ? 'pocitat' : mode;
  const options: { key: Mode; label: string; dot?: boolean }[] = [
    { key: 'pocitat', label: copy.segCount },
    ...(book ? [] : [{ key: 'denik' as const, label: copy.segDiary }]),
    ...(tourActive ? [{ key: 'tour' as const, label: copy.segTour, dot: true }] : []),
  ];
  const left = (
    <View style={{ flex: 1, backgroundColor: C.bg }}>
      <View style={[s.row, { paddingTop: insets.top + 8, paddingHorizontal: SCREEN_X, gap: 12, zIndex: 2 }]} onLayout={(e) => setHeaderH(e.nativeEvent.layout.height)}>
        {options.length > 1 ? (
          <Segmented style={s.fill} options={options} value={leftMode} onChange={changeMode} />
        ) : (
          <D s={44} accessibilityRole="header" numberOfLines={1} style={s.fill}>
            {t.nv.common.tabStamgast}
          </D>
        )}
        <AvatarSlot />
      </View>
      {leftMode === 'pocitat' ? (
        // The count, a new row and the nudge animate when they change, not when the counter opens.
        <LayoutAnimationConfig skipEntering>
          <CounterView />
        </LayoutAnimationConfig>
      ) : leftMode === 'denik' ? (
        <DiaryView onToday={() => setStored('pocitat')} />
      ) : (
        <TourTab tabSpace={tabSpace} />
      )}
      {headerH > 0 ? <TopFade below={headerH} /> : null}
    </View>
  );
  // Passed on any Duo pose: folded it waits hidden, so the diary keeps its month and scroll.
  const right = duo ? (
    <View style={{ flex: 1, backgroundColor: C.bg }}>
      <View style={{ paddingTop: insets.top + 8, paddingHorizontal: SCREEN_X }}>
        <TabHeader tab="stamgast-denik" title={copy.segDiary} />
      </View>
      <DiaryView />
    </View>
  ) : undefined;
  return <BookTab tab="stamgast" left={left} right={right} />;
}

/** The drink a repeat logs again: the same kind, pour, serving and price. */
function repeatOf(drink: TallyDrink | undefined): CountableDrink | null {
  if (!drink) return null;
  return {
    name: drink.beerName,
    drinkType: normalizeDrinkType(drink.drinkType),
    ...(typeof drink.priceCzk === 'number' ? { priceCzk: drink.priceCzk } : {}),
    ...(typeof drink.volumeMl === 'number' ? { volumeMl: drink.volumeMl } : {}),
    ...(drink.servingType ? { servingType: drink.servingType } : {}),
  };
}

interface DrinkGroup {
  key: string;
  latest: TallyDrink;
  count: number;
  totalCzk: number | null;
}

/** Tonight's drinks, one row per identical pour, in the order each was first logged. */
function groupDrinks(drinks: readonly TallyDrink[]): DrinkGroup[] {
  const groups = new Map<string, DrinkGroup>();
  for (const drink of drinks) {
    const serving = drink.servingType && drink.servingType !== 'unknown' && drink.servingType !== 'draft' ? drink.servingType : '';
    const key = [normalizeDrinkType(drink.drinkType), normalizeBeerName(drink.beerName), drink.volumeMl ?? '', serving].join('|');
    const price = typeof drink.priceCzk === 'number' ? drink.priceCzk : null;
    const group = groups.get(key);
    if (group) {
      group.latest = drink;
      group.count += 1;
      group.totalCzk = group.totalCzk !== null && price !== null ? group.totalCzk + price : null;
    } else {
      groups.set(key, { key, latest: drink, count: 1, totalCzk: price });
    }
  }
  return [...groups.values()];
}

function DrinkGroupRow({ group, inPub, done = false, onPress, children }: { group: DrinkGroup; inPub: boolean; done?: boolean; onPress: () => void; children?: React.ReactNode }) {
  const priceCurrency = useSettingsStore((st) => st.priceCurrency);
  const sub = [servingLine(group.latest, inPub), group.totalCzk !== null ? formatPrice(group.totalCzk, priceCurrency) : null].filter(Boolean).join(' · ');
  return (
    <Animated.View entering={fadeIn} style={[s.row, { height: 68, gap: 12 }]}>
      <Press
        accessibilityRole="button"
        accessibilityLabel={t.nv.stamgast.drinkRowA11y(group.latest.beerName, group.count)}
        onPress={onPress}
        style={[s.row, s.fill, { gap: 12 }]}
      >
        <Tile icon={normalizeDrinkType(group.latest.drinkType) === 'beer' ? 'beer' : 'circle-dot'} color={done ? C.muted : undefined} />
        <View style={[s.fill, { gap: 2 }]}>
          <T s={15} w={600} c={done ? C.text2 : undefined} numberOfLines={1}>
            {group.latest.beerName}
          </T>
          {sub ? (
            <T s={13} c={C.muted} numberOfLines={1}>
              {sub}
            </T>
          ) : null}
        </View>
        {done ? (
          <T s={15} w={600} c={C.muted}>
            {`${group.count}×`}
          </T>
        ) : null}
      </Press>
      {children}
    </Animated.View>
  );
}

function SittingLabel({ name, done = false }: { name: string; done?: boolean }) {
  return (
    <View style={[s.row, { gap: 4, paddingTop: 6 }]}>
      <T s={13} w={700} c={C.muted} numberOfLines={1} style={{ flexShrink: 1 }}>
        {name}
      </T>
      {done ? (
        <T s={13} w={700} c={C.muted}>
          {t.nv.stamgast.sittingDone}
        </T>
      ) : null}
    </View>
  );
}

function latestBeer(sittings: readonly TallySession[]) {
  let latest: { drink: TallyDrink; sitting: TallySession; ms: number } | undefined;
  for (const sitting of sittings) {
    for (const drink of sitting.drinks) {
      const ms = Date.parse(drink.at);
      if (normalizeDrinkType(drink.drinkType) !== 'beer' || !Number.isFinite(ms)) continue;
      if (!latest || ms >= latest.ms) latest = { drink, sitting, ms };
    }
  }
  return latest;
}

function lastBeerOf(session: TallySession | null): TallyDrink | undefined {
  return session ? latestBeer([session])?.drink : undefined;
}

function TourTab({ tabSpace }: { tabSpace: number }) {
  const router = useRouter();
  const { run, glance } = useTourGlance();
  const current = useTallyStore((st) => st.current);
  const copy = t.nv.stamgast;
  const next = glance?.next;
  const index = next && run ? run.snapshot.stops.findIndex((stop) => stop.id === next.id) : -1;

  const logAtStop = () => {
    if (!next) return;
    const pub = pubFromStop(next);
    useNvPlaceStore.getState().pickPub(pub);
    const repeat = repeatOf(lastBeerOf(current));
    if (repeat) {
      // Another pub pours at its own price; the stop's price is asked in the drink sheet.
      logDrink({ kind: 'pub', pub }, { name: repeat.name, drinkType: 'beer', volumeMl: repeat.volumeMl }, undefined, { silentTap: true });
    } else {
      router.push('/nv/zapis');
    }
  };

  return (
    <View style={{ flex: 1 }}>
      <ScrollView showsVerticalScrollIndicator={false} contentContainerStyle={{ paddingHorizontal: SCREEN_X, paddingTop: 18, paddingBottom: tabSpace + 100 }}>
        <TourRunContent embedded />
      </ScrollView>
      <BottomFade height={tabSpace + 110} />
      <View style={[s.row, { position: 'absolute', left: SCREEN_X, right: SCREEN_X, bottom: tabSpace + 12, gap: 10 }]}>
        {next && index >= 0 ? (
          <>
            <Button label={copy.tourLogAt(index)} icon="beer" flex height={56} haptic={!repeatOf(lastBeerOf(current))} onPress={logAtStop} />
            {typeof glance?.minutes === 'number' ? (
              <Button label={copy.tourWalk(glance.minutes)} icon="navigation" kind="raised" height={56} onPress={() => router.push('/nv/tour-mapa')} />
            ) : null}
          </>
        ) : (
          <Button label={copy.tourEnd} icon="flag" flex height={56} onPress={() => router.push('/nv/tour-ukoncit')} />
        )}
      </View>
    </View>
  );
}

function Stat({ value, label, color = C.white, onPress }: { value: string; label: string; color?: string; onPress?: () => void }) {
  const body = (
    <View style={{ alignItems: 'center', gap: 1 }}>
      <T s={16} w={700} c={color}>
        {value}
      </T>
      <T s={12} c={C.dim}>
        {label}
      </T>
    </View>
  );
  return onPress ? (
    <Press onPress={onPress} hitSlop={8}>
      {body}
    </Press>
  ) : (
    body
  );
}

function QuickAction({ icon, label, onPress }: { icon: IconName; label: string; onPress: () => void }) {
  return (
    <Press haptic onPress={onPress} accessibilityLabel={label} style={{ flex: 1, alignItems: 'center', gap: 8 }}>
      <View style={[{ width: 56, height: 56, borderRadius: 28, backgroundColor: C.control }, s.center, shadow.raised]}>
        <Icon name={icon} size={22} />
      </View>
      <T s={12} w={600} c={C.text2}>
        {label}
      </T>
    </Press>
  );
}

function CounterView() {
  const router = useRouter();
  const tabSpace = useTabBarSpace();
  const copy = t.nv.stamgast;
  const place = useCountPlace();
  const current = useTallyStore((st) => st.current);
  const history = useTallyStore((st) => st.history);
  const priceCurrency = useSettingsStore((st) => st.priceCurrency);
  const hidePubNames = useHidePubNames();
  const profile = useSettingsStore((st) => st.bodyProfile);
  const { estimate } = useAlcoholEstimate();
  const now = useNowTick();
  const nudges = useCounterNudges();
  const question = useBeerQuestion(nudges.newBeer?.name ?? null);
  const answer = (reply: { style?: StyleAnswer; degree?: BeerDegree }, skip = false) => {
    if (!question) return;
    const prev = useBeerAnswered.getState();
    const name = nudges.newBeer?.name ?? null;
    const base = prev.name === name ? prev : { name, kind: false, degree: false };
    // "Nevím" on the kind skips the degree too; one shrug is enough.
    useBeerAnswered.setState({ ...base, name, kind: true, degree: base.degree || question.step === 'degree' || skip });
    if (!reply.style && !reply.degree) return;
    void submitBeerStyle({ productKey: question.key }, reply).then((ok) => {
      if (ok && !skip) toast({ kind: 'saved', title: t.nv.piva.stylePick.thanks, icon: 'check' });
    });
  };
  const { run } = useTourGlance();
  const friendHome = useFriendHomeEvening();
  const atFriend = !!friendHome && place?.kind === 'outside';
  useEffect(() => {
    const st = useNvPlaceStore.getState();
    if (friendHome && !st.picked && !st.outside) st.setOutside('private');
  }, [friendHome]);

  const key = place ? placeKey(place) : null;
  const session = key && current?.pubKey === key ? current : null;
  const inPub = place?.kind === 'pub';
  const night = useMemo(() => tonightSittings(current, history, now), [current, history, now]);
  const earlier = useMemo(() => night.filter((sitting) => sitting !== session).reverse(), [night, session]);
  const count = night.reduce((sum, sitting) => sum + sessionCount(sitting), 0);
  const spent = night.reduce((sum, sitting) => sum + sessionTotalCzk(sitting), 0);
  const nightClosed = night.length > 0 && !(current && current.drinks.length > 0);
  const closedAtMs = nightClosed ? Math.max(...night.map((sitting) => Date.parse(sitting.closedAt ?? '') || sessionLastActivityMs(sitting))) : 0;
  const hereCount = sessionCount(session);
  const groups = useMemo(() => groupDrinks(session?.drinks ?? []), [session]);
  const lastBeer = lastBeerOf(session);
  const repeat = repeatOf(lastBeer);
  const resumable = key && hereCount === 0 ? resumableSession(current, history, key, now) : null;
  const sittingMinutes = session ? Math.max(0, Math.round((now - Date.parse(session.startedAt)) / 60000)) : 0;
  const company = useTablemates(inPub && session ? key : null, hereCount, now);

  const openPlace = () => {
    trackUiInteraction('counter_place_open');
    router.push('/nv/zmenit-misto');
  };

  const addAnother = (drink: TallyDrink) => {
    const target = currentCountPlace();
    const again = repeatOf(drink);
    if (target && again) logDrink(target, again, undefined, { deliberate: true });
  };

  const removeOne = (g: DrinkGroup) => {
    if (g.count > 1) {
      removeCountedDrink(g.latest.id);
      return;
    }
    const old = t.myBeers;
    dialog({
      title: old.deleteDrinkTitle,
      body: old.deleteDrinkBody,
      actions: [{ label: old.deleteDrinkCancel }, { label: old.deleteDrinkConfirm, kind: 'danger', onPress: () => removeCountedDrink(g.latest.id) }],
    });
  };

  const openAddDrink = () => {
    trackUiInteraction('counter_add_drink_open');
    router.push('/nv/zapis');
  };

  const oneMore = () => {
    const target = currentCountPlace();
    if (!target) {
      openPlace();
      return;
    }
    if (resumable) {
      trackUiInteraction('counter_resume');
      if (useTallyStore.getState().resumeLast(placeKey(target))) {
        void trackClientEvent({ event: 'counter_session_resumed' });
        return;
      }
    }
    if (!repeat) {
      openAddDrink();
      return;
    }
    trackUiInteraction('counter_repeat_drink');
    logDrink(target, repeat, undefined, { silentTap: true });
  };

  const finish = () => {
    trackUiInteraction('counter_finish_open');
    const { current: live, history: past } = useTallyStore.getState();
    if (!live || live.drinks.length === 0) {
      const closed = tonightSittings(live, past, now).at(-1);
      if (closed) router.push({ pathname: '/nv/uctenka', params: { day: sessionDayKey(closed) } });
      else toast({ kind: 'info', title: copy.nothingYet, icon: 'beer' });
      return;
    }
    const day = drinkingDayKey(new Date(live.startedAt));
    const droppedPings = cancelQueuedPubBroadcasts(live.pubKey, new Date().toISOString());
    useTallyStore.getState().archiveCurrent('manual');
    void droppedPings.then((count) => {
      if (count > 0) toast({ kind: 'offline', title: t.nv.parta.pingDropped, sub: t.nv.parta.pingDroppedSub, icon: 'cloud-off' });
    });
    leaveFriendHome();
    useCounterNudges.getState().set({ stickerFor: null, tourBanner: null, newBeer: null });
    void trackClientEvent({ event: 'counter_session_closed', context: { reason: 'manual' } });
    router.push({ pathname: '/nv/uctenka', params: { day } });
  };

  const promile = profile ? (estimate ? copy.estimateValue(formatPromile(estimate.now)) : copy.estimateValue(formatPromile(0))) : copy.estimateSetup;
  const secretPlace = hidePubNames && !atFriend && place?.kind === 'pub';
  const placeName = secretPlace
    ? t.nv.common.secretPub
    : atFriend && friendHome
    ? t.nv.parta.homePlace(friendHome.hostName)
    : place?.kind === 'outside'
      ? t.counter.outsideLabel(place.context)
      : place?.pub.name ?? copy.placeUnknown;
  const stickerShown = !!session && nudges.stickerFor === session.clientId && hereCount >= 3;
  const sittingName = (sitting: TallySession) => (hidePubNames && !isContextPubKey(sitting.pubKey) ? t.nv.common.secretPub : sitting.pubName);
  const tourBanner = nudges.tourBanner && run?.statuses[nudges.tourBanner.stopId] === 'visited' ? nudges.tourBanner : null;

  // A direct log gives its own impact; a second buzz from the button would double it.
  const logsDirectly = !!place && !resumable && !!repeat;
  const ctaLabel = !place || (!repeat && !resumable) ? copy.logBeer : resumable ? t.counter.resumeEvening : copy.oneMore;
  const nightLast = lastBeer ? null : latestBeer(night);
  const ctaSub = resumable
    ? t.counter.resumeSub(beerCountLabel(sessionCount(resumable)))
    : lastBeer
      ? [lastBeer.beerName, copy.lastBeerAt(formatClock(new Date(lastBeer.at)))].join(' · ')
      : nightLast
        ? copy.lastBeerElsewhere(formatClock(new Date(nightLast.drink.at)), sittingName(nightLast.sitting))
        : undefined;

  return (
    <View style={{ flex: 1 }}>
      <ScrollView showsVerticalScrollIndicator={false} contentContainerStyle={{ paddingHorizontal: SCREEN_X, paddingTop: 20, gap: 20, paddingBottom: tabSpace + 100 }}>
        <View style={{ alignItems: 'center' }}>
          <Press
            haptic
            testID="counter-place"
            onPress={openPlace}
            style={[s.row, { height: 34, borderRadius: 17, paddingHorizontal: 14, gap: 6, backgroundColor: C.tint }]}
          >
            <Icon name={secretPlace ? 'eye-off' : atFriend ? 'house' : place?.kind === 'outside' ? OUTSIDE_ICON[place.context] : 'map-pin'} size={15} color={C.yellow} />
            <T s={14} w={700} numberOfLines={1} style={{ maxWidth: 260 }}>
              {placeName}
            </T>
            <Icon name="chevron-down" size={15} color={C.text2} />
          </Press>
        </View>
        <View style={{ alignItems: 'center', gap: 4 }}>
          <Animated.View key={count} entering={fadeIn} exiting={fadeOut}>
            <D s={120} lh={1} c={nightClosed ? C.muted : C.yellow} style={{ letterSpacing: -2 }} accessibilityLabel={copy.tonightA11y(count)}>
              {String(count)}
            </D>
          </Animated.View>
          <T s={17} w={600} c={C.text2}>
            {atFriend && friendHome && !earlier.length ? copy.atFriend(count) : copy.tonight(count)}
          </T>
          <View style={[s.row, { gap: 28, paddingTop: 8 }]}>
            {atFriend ? null : <Stat value={formatPrice(spent, priceCurrency)} label={copy.statSpent} />}
            {nightClosed ? (
              <Stat value={formatClock(new Date(closedAtMs))} label={copy.statClosed} />
            ) : (
              <Stat value={durationLabel(sittingMinutes)} label={copy.statTable} />
            )}
            <Stat value={promile} label={profile ? copy.statEstimate : copy.statEstimateSetup} color={profile ? C.white : C.yellow} onPress={() => router.push('/nv/odhad')} />
          </View>
          {company.length ? (
            <Animated.View entering={fadeIn} style={[s.row, { marginTop: 12, height: 34, borderRadius: 17, paddingLeft: 5, paddingRight: 14, gap: 8, backgroundColor: C.card, maxWidth: '100%' }]}>
              <Stack initials={company.slice(0, 3).map(personInitial)} size={24} />
              <T s={14} w={600} c={C.text2} numberOfLines={1} style={{ flexShrink: 1 }}>
                {copy.tablemates(joinNames(company))}
              </T>
            </Animated.View>
          ) : null}
        </View>
        <View style={[s.row, { paddingTop: 4 }]}>
          <QuickAction icon="plus" label={copy.quickOther} onPress={openAddDrink} />
          <QuickAction icon="bell-ring" label={copy.quickPing} onPress={() => router.push('/nv/cinknout')} />
          <QuickAction icon="camera" label={copy.quickPhoto} onPress={() => router.push('/nv/do-denicku')} />
          {nightClosed ? (
            <QuickAction icon="receipt-text" label={copy.quickReceipt} onPress={finish} />
          ) : (
            <QuickAction icon="circle-check" label={copy.quickDone} onPress={finish} />
          )}
        </View>
        {atFriend ? <FriendEveningCard /> : null}
        {session && hereCount > 0 && !atFriend ? <TransitCard session={session} /> : null}
        <View style={{ backgroundColor: C.card, borderRadius: 24, paddingTop: 4, paddingHorizontal: 16, paddingBottom: 8 }}>
          <View style={[s.row, { height: 50 }]}>
            <T s={16} w={700}>
              {copy.tonightList}
            </T>
          </View>
          {session && groups.length ? (
            <>
              {earlier.length ? <SittingLabel name={placeName} /> : null}
              {groups.map((g) => (
                <DrinkGroupRow
                  key={g.key}
                  group={g}
                  inPub={inPub}
                  onPress={() => drinkActions(router, sessionDayKey(session), session.startedAt, g.latest, { removeDrink: removeCountedDrink })}
                >
                  <View style={[s.row, { gap: 4 }]}>
                    <IconButton icon="minus" iconSize={20} color={C.text2} testID="counter-row-minus" label={copy.removeOneA11y(g.latest.beerName)} onPress={() => removeOne(g)} />
                    <D s={24} c={C.yellow} accessibilityElementsHidden importantForAccessibility="no" style={{ minWidth: 26, textAlign: 'center' }}>
                      {String(g.count)}
                    </D>
                    <IconButton icon="plus" iconSize={20} color={C.text2} haptic={false} testID="counter-row-plus" label={copy.addOneA11y(g.latest.beerName)} onPress={() => addAnother(g.latest)} />
                  </View>
                </DrinkGroupRow>
              ))}
            </>
          ) : null}
          {earlier.map((sitting) => (
            <View key={sitting.clientId}>
              <SittingLabel name={sittingName(sitting)} done={sitting.archivedReason === 'manual'} />
              {groupDrinks(sitting.drinks).map((g) => (
                <DrinkGroupRow key={g.key} group={g} inPub={!isContextPubKey(sitting.pubKey)} done onPress={() => drinkActions(router, sessionDayKey(sitting), sitting.startedAt, g.latest)} />
              ))}
            </View>
          ))}
          {(session && groups.length) || earlier.length ? null : (
            <T s={14} c={C.muted} style={{ paddingVertical: 14 }}>
              {copy.tonightEmpty}
            </T>
          )}
        </View>
        {nudges.newBeer && question ? (
          <Animated.View key={question.step} entering={riseIn} exiting={sinkOut}>
            <View style={{ gap: 10 }}>
              <T s={15} w={700} style={{ paddingHorizontal: 4 }}>
                {question.step === 'kind' ? t.nv.piva.stylePick.nudgeTitle(nudges.newBeer.name) : t.nv.piva.stylePick.nudgeDegree(nudges.newBeer.name)}
              </T>
              {question.step === 'kind' ? (
                <KindPicker onPick={(style) => answer({ style })} onUnknown={() => answer({ style: 'unknown' }, true)} />
              ) : (
                <DegreePicker onPick={(degree) => answer({ degree })} onUnknown={() => answer({}, true)} />
              )}
            </View>
          </Animated.View>
        ) : nudges.newBeer ? (
          <Animated.View key="rate" entering={riseIn} exiting={sinkOut}>
            <View style={[s.row, { padding: 14, paddingRight: 16, borderRadius: 22, backgroundColor: C.card, gap: 12 }]}>
              <View style={[s.fill, { gap: 2 }]}>
                <T s={15} w={700}>
                  {copy.newBeerTitle}
                </T>
                {nudges.newBeer ? (
                  <T s={13} c={C.muted} numberOfLines={1}>
                    {nudges.newBeer.name}
                  </T>
                ) : null}
              </View>
              <Press
                haptic
                onPress={() => {
                  const beer = nudges.newBeer;
                  nudges.set({ newBeer: null });
                  if (beer) router.push({ pathname: '/nv/hodnoceni', params: { id: '-', name: beer.name, pub: beer.pubName } });
                }}
                style={[s.row, { height: 40, borderRadius: 20, paddingHorizontal: 14, gap: 6, backgroundColor: C.control }]}
              >
                <Icon name="star" size={16} color={C.yellow} />
                <T s={15} w={700}>
                  {copy.rate}
                </T>
                <Icon name="chevron-right" size={14} color={C.text2} />
              </Press>
              <Press onPress={() => nudges.set({ newBeer: null })} hitSlop={10} accessibilityLabel={copy.close}>
                <Icon name="x" size={16} color={C.muted} />
              </Press>
            </View>
          </Animated.View>
        ) : null}
        {stickerShown ? (
          <Animated.View entering={fadeIn} style={[s.row, { gap: 12, padding: 12, borderRadius: 22, backgroundColor: C.yellowWash, borderWidth: 1, borderColor: C.yellowEdge }]}>
            <View style={[{ width: 52, height: 52, borderRadius: 26, backgroundColor: C.white, borderWidth: 3, borderColor: C.yellow }, s.center]}>
              <T s={22} w={900} c={C.black} style={{ letterSpacing: 2 }}>
                III
              </T>
            </View>
            <View style={[s.fill, { gap: 2 }]}>
              <T s={15} w={700}>{copy.stickerTitle(hereCount)}</T>
              <T s={12} c={C.muted}>
                {copy.stickerSub}
              </T>
            </View>
            <Press
              haptic
              onPress={() => {
                nudges.set({ stickerFor: null });
                router.push('/nv/nalepky');
              }}
              style={{ height: 36, borderRadius: 18, paddingHorizontal: 14, justifyContent: 'center', backgroundColor: C.white }}
            >
              <T s={14} w={800} c={C.black}>
                {copy.stickerCta}
              </T>
            </Press>
            <Press onPress={() => nudges.set({ stickerFor: null })} hitSlop={10} accessibilityLabel={copy.close}>
              <Icon name="x" size={16} color={C.muted} />
            </Press>
          </Animated.View>
        ) : null}
        {tourBanner ? (
          <Animated.View entering={fadeIn} style={[s.row, { gap: 12, padding: 16, borderRadius: 20, backgroundColor: C.card, borderWidth: 1, borderColor: C.hairline }]}>
            <Icon name="route" size={18} color={C.yellow} />
            <T s={15} w={700} style={s.fill}>{copy.tourChecked(tourBanner.beers, tourBanner.index)}</T>
            <Press
              onPress={() => {
                void useToursStore.getState().markStop(tourBanner.stopId, null);
                nudges.set({ tourBanner: null });
              }}
            >
              <T s={15} w={700} c={C.yellow}>
                {copy.undo}
              </T>
            </Press>
          </Animated.View>
        ) : null}
      </ScrollView>
      <BottomFade height={tabSpace + 130} />
      <CounterTalk bottom={tabSpace + 82} />
      <View style={{ position: 'absolute', left: SCREEN_X, right: SCREEN_X, bottom: tabSpace + 12 }}>
        <Button testID="counter-primary" height={60} label={ctaLabel} sub={ctaSub} haptic={!logsDirectly} onPress={oneMore} />
      </View>
    </View>
  );
}

/** Tonight's last direct ride home; nothing without a home point, outside PID or once it left. */
function TransitCard({ session }: { session: TallySession }) {
  const departure = useHomeTransitStore((state) => (state.lookupKey?.startsWith(`${session.clientId}|`) ? state.departure : null));
  const now = useNowTick();
  if (!isUpcomingDeparture(departure, now)) return null;
  const minutes = Math.ceil((departure.departsAtMs - now) / 60_000);
  const line = departure.line ? t.homeTransit.vehicleLine(departure.routeType, departure.line) : '';
  return (
    <View style={{ backgroundColor: C.card, borderRadius: 24, padding: 16, gap: 12 }}>
      <View style={[s.row, { gap: 12, alignItems: 'flex-start' }]}>
        <Tile icon="tram-front" color={C.white} />
        <View style={[s.fill, { gap: 2 }]}>
          <T s={16} w={700}>
            {t.homeTransit.title}
          </T>
          <T s={13} c={C.muted}>
            {t.homeTransit.route(line, departure.fromStopName, departure.toStopName)}
          </T>
        </View>
        <View style={{ alignItems: 'flex-end' }}>
          <D s={28} lh={1}>
            {formatDepartureTime(departure.departsAtMs)}
          </D>
          <T s={13} w={700} c={C.white}>
            {t.homeTransit.leavesIn(minutes)}
          </T>
        </View>
      </View>
      <View style={[s.row, { justifyContent: 'space-between', borderTopWidth: 1, borderTopColor: C.hairline, paddingTop: 10 }]}>
        <T s={11} c={C.muted} style={s.fill}>
          {t.homeTransit.footnote}
        </T>
        <Press
          onPress={() => void Linking.openURL(idosConnectionUrl(departure)).catch(() => undefined)}
          accessibilityRole="link"
          accessibilityLabel={t.homeTransit.openIdosA11y}
          style={[s.row, { gap: 4 }]}
        >
          <T s={13} w={700}>
            {t.homeTransit.openIdos}
          </T>
          <Icon name="arrow-up-right" size={14} />
        </Press>
      </View>
    </View>
  );
}
