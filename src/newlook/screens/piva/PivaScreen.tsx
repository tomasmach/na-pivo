import React, { useCallback, useEffect, useState } from 'react';
import { ScrollView, View } from 'react-native';
import Animated from 'react-native-reanimated';
import { useFocusEffect, useRouter } from 'expo-router';
import { nvBack } from '@/newlook/navigation';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { BottomFade, TabHeader, TopFade, useTabBarSpace, useTabHeaderScroll } from '../../components/chrome';
import { BookTab } from '../../duo/BookTab';
import { useDetailPages, useNvRouter } from '../../duo/details';
import { useBook, useIsDuo } from '../../duo/layout';
import { Ghost, StatusCard } from '../../components/StatusCard';
import { Icon } from '../../components/Icon';
import { D, T, Card, Chip, IconButton, Press, Row, Segmented, Tile } from '../../components/ui';
import { NO_VALUE } from '../../format';
import { Input } from '../../components/forms';
import { fadeIn } from '../../motion';
import { C, SCREEN_X, s } from '../../theme';
import {
  fetchBeerCollection,
  fetchBeerRanking,
  searchBeers,
  type BeerCollection,
  type BeerDegree,
  type BeerRankingPage,
  type CzRegion,
  type BeerSearchItem,
  type BeerStyle,
  type RankedBeer,
  type RankingOrder,
} from '@/data/beersClient';
import { t } from '@/i18n';
import { useBeerWatchStore } from '@/stores/beerWatchStore';

import { STYLE_FILTERS, fmtCount, fmtDistance, fmtRating, kindLine, lastKnownPosition, myRating, styleFilterLabel } from './model';
import { PubList, type PubTab } from './PubRankingList';
import { KIND_SWITCH_SPACE, KindSwitch, LeadText, RankGhosts, RankRow, RatingHead, type RankingKind } from './RankParts';
import { useMyRatings } from './useMyRatings';
import { degreeLabel, regionLabel, useRankingRegion } from './RankingFilterSheets';
import { useLoad, type Load } from './states';
import { useEdgeBleed } from '../../duo/paneContext';

const ROMAN = ['I', 'II', 'III', 'IV', 'V'];
// Loading stand-ins at the size of what replaces them: the collection's count and taster card, a page of search rows.
const COLLECTION_HERO_HEIGHT = 79;
const COLLECTION_TASTER_HEIGHT = 174;
const SEARCH_GHOST_HEIGHT = 5 * 62 + 8;

export function openBeer(router: ReturnType<typeof useRouter>, productKey: string, replace = false) {
  const href = { pathname: '/nv/pivo/[id]' as const, params: { id: productKey } };
  if (replace) router.replace(href);
  else router.push(href);
}

function useRanking(order: RankingOrder, style: BeerStyle | null, degree: BeerDegree | null, region: CzRegion | null, enabled: boolean) {
  return useLoad<BeerRankingPage>(`${order}:${style ?? ''}:${degree ?? ''}:${region ?? ''}`, (signal) => fetchBeerRanking({ order, style, degree, region }, signal), enabled, 'beer-ranking');
}

function useCollection() {
  const [state, setState] = useState<Load<BeerCollection>>({ status: 'loading' });
  const load = useCallback(() => {
    let alive = true;
    void lastKnownPosition()
      .then((position) => fetchBeerCollection(position))
      .then((data) => {
        if (!alive) return;
        setState((prev) => (data ? { status: 'ready', data } : prev.status === 'ready' ? prev : { status: 'error' }));
      });
    return () => {
      alive = false;
    };
  }, []);
  useFocusEffect(load);
  return {
    state,
    retry: () => {
      setState({ status: 'loading' });
      load();
    },
  };
}

type PivaTab = 'best' | 'drunk' | 'mine';

/** The Žebříčky tab: the beer and the pub rankings, switched by the floating pill above the tab bar. */
export function PivaScreen() {
  const [kind, setKind] = useState<RankingKind>('beers');
  const [beerTab, setBeerTab] = useState<PivaTab>('best');
  const [pubTab, setPubTab] = useState<PubTab>('best');
  const { book } = useBook();
  const duo = useIsDuo();
  const switcher = <KindSwitch kind={kind} onKind={setKind} />;
  // The open Duo keeps your collection in the right half, so the left half switches only the rankings.
  if (kind === 'pubs') {
    const left = <PubList tab={book && pubTab === 'mine' ? 'best' : pubTab} onTab={setPubTab} switcher={switcher} />;
    return <BookTab tab="piva" left={left} right={book || duo ? <PubList tab="mine" /> : undefined} />;
  }
  const left = <PivaList tab={book && beerTab === 'mine' ? 'best' : beerTab} onTab={setBeerTab} switcher={switcher} />;
  // Folded the collection half waits hidden, so unfolding finds it where it was.
  return <BookTab tab="piva" left={left} right={book || duo ? <PivaList tab="mine" /> : undefined} />;
}

/** The rankings and your collection. Without `onTab` it is the collection in the right half of the open Duo. */
function PivaList({ tab, onTab, switcher }: { tab: PivaTab; onTab?: (tab: PivaTab) => void; switcher?: React.ReactNode }) {
  const router = useNvRouter();
  const insets = useSafeAreaInsets();
  const tabSpace = useTabBarSpace();
  const p = t.nv.piva;
  const { book } = useBook();
  const collectionHalf = !onTab;
  const openPage = useDetailPages('piva')[0];
  const bleed = useEdgeBleed(SCREEN_X);
  const [style, setStyle] = useState<BeerStyle | null>(null);
  const region = useRankingRegion((st) => st.region);
  const degree = useRankingRegion((st) => st.degree);
  const sort = useRankingRegion((st) => st.order);
  const order: RankingOrder = tab === 'drunk' ? 'drunk' : sort;
  const ranking = useRanking(order, style, degree, region, tab !== 'mine');
  const collection = useCollection();
  const myRatings = useMyRatings();
  const watchedCount = useBeerWatchStore((st) => st.watches.length);
  const watchesLoaded = useBeerWatchStore((st) => st.loaded);
  useEffect(() => {
    if (!watchesLoaded) void useBeerWatchStore.getState().refresh();
  }, [watchesLoaded]);

  const page = ranking.state.status === 'ready' ? ranking.state.data : null;
  const best = tab === 'best' && order === 'best';
  const early = page?.early === true && best;
  const unrated = collection.state.status === 'ready' ? collection.state.data.unrated : [];
  const onScroll = useTabHeaderScroll(collectionHalf ? 'piva-sbirka' : 'piva');

  const row = (b: RankedBeer) => {
    const common = {
      position: b.position,
      title: b.name,
      known: myRating(myRatings, b.name) !== null,
      selected: openPage?.route === 'pivo' && openPage.params.id === b.productKey,
      onPress: () => openBeer(router, b.productKey),
    };
    if (tab === 'drunk') {
      const drunk = region ? b.drunkTotal : b.drunkWeek;
      return (
        <RankRow
          key={b.productKey}
          {...common}
          move={region ? undefined : b.move}
          sub={[b.brandName, kindLine(b.styles, b.degree)].filter(Boolean).join(' · ')}
          score={fmtCount(drunk)}
          unit={p.unitBeers(drunk)}
        />
      );
    }
    const sub = region
      ? [b.brandName, b.drunkTotal ? p.drunkInRegion(b.drunkTotal) : ''].filter(Boolean).join(' · ')
      : order === 'bottom' && b.topTag
        ? p.mostOften(p.rating.tags[b.topTag])
        : [b.brandName, kindLine(b.styles, b.degree)].filter(Boolean).join(' · ');
    return (
      <RankRow
        key={b.productKey}
        {...common}
        lead={order === 'best'}
        move={b.move}
        early={early && !region}
        sub={sub}
        stars={b.stars}
        score={b.ratingAvg !== null ? fmtRating(b.ratingAvg) : NO_VALUE}
        raters={b.ratingCount}
      />
    );
  };

  return (
    <View style={{ flex: 1, backgroundColor: C.bg }}>
      <Animated.ScrollView
        onScroll={onScroll}
        scrollEventThrottle={16}
        showsVerticalScrollIndicator={false}
        contentContainerStyle={{ paddingTop: insets.top + 8, paddingHorizontal: SCREEN_X, gap: 16, paddingBottom: tabSpace + 30 + (switcher ? KIND_SWITCH_SPACE : 0) }}
      >
        {collectionHalf ? (
          <TabHeader tab="piva-sbirka" title={p.tabs.mine} />
        ) : (
          <>
            <TabHeader tab="piva" title={p.title}>
              <IconButton icon="search" iconSize={20} onPress={() => router.push('/nv/hledat-pivo')} label={p.searchA11y} />
            </TabHeader>
            <Segmented
              height={38}
              options={[
                { key: 'best', label: p.tabs.best },
                { key: 'drunk', label: p.tabs.drunk },
                ...(book ? [] : [{ key: 'mine' as const, label: p.tabs.mine }]),
              ]}
              value={tab}
              onChange={onTab}
            />
          </>
        )}
        {tab !== 'mine' ? (
          <>
            <ScrollView horizontal showsHorizontalScrollIndicator={false} style={bleed.style} contentContainerStyle={[bleed.contentStyle, { gap: 8 }]}>
              <Chip label={regionLabel(region)} trailing="chevron-down" active={!!region} plain onPress={() => router.push('/nv/kraj')} />
              <Chip label={degreeLabel(degree)} trailing="chevron-down" active={!!degree} plain onPress={() => router.push('/nv/stupen')} />
              {STYLE_FILTERS.map((f) => (
                <Chip key={f ?? 'all'} label={styleFilterLabel(f)} active={style === f} plain onPress={() => setStyle(f)} />
              ))}
            </ScrollView>
            {tab === 'drunk' ? <LeadText>{region ? p.drunkLeadRegion : p.drunkLead}</LeadText> : page?.items.length ? <RatingHead /> : null}
            {ranking.state.status === 'loading' ? (
              <RankGhosts />
            ) : ranking.state.status === 'error' ? (
              <StatusCard text={p.rankingFailed} action={p.retry} onAction={ranking.retry} />
            ) : page && page.items.length ? (
              <Animated.View entering={fadeIn}>{page.items.map(row)}</Animated.View>
            ) : tab === 'drunk' ? (
              <StatusCard text={region ? p.drunkEmptyRegion : p.drunkEmpty} />
            ) : (
              <StatusCard
                text={region ? p.regionEmpty : p.rankingEmpty}
                action={region ? undefined : p.findBeer}
                actionIcon="search"
                onAction={() => router.push('/nv/hledat-pivo')}
              />
            )}
            {best && (early || (page && !page.items.length)) && unrated.length ? (
              <>
                <View style={[s.row, { justifyContent: 'space-between' }]}>
                  <T s={17} w={700}>
                    {p.unratedTitle}
                  </T>
                  <T s={13} c={C.muted}>
                    {p.unratedHint}
                  </T>
                </View>
                {unrated.map((beer) => (
                  <Row
                    key={beer.productKey}
                    leading={<Icon name="beer" size={18} color={C.muted} />}
                    title={beer.name}
                    titleWeight={700}
                    sub={p.drankTimes(beer.count)}
                    trailing={
                      <Press
                        haptic
                        onPress={() => router.push({ pathname: '/nv/hodnoceni', params: { id: beer.productKey, name: beer.name, brewery: beer.brandName } })}
                        style={[s.row, { height: 38, borderRadius: 19, paddingHorizontal: 12, gap: 6, backgroundColor: C.control }]}
                      >
                        <Icon name="star" size={15} color={C.yellow} />
                        <T s={14} w={700}>
                          {p.rate}
                        </T>
                      </Press>
                    }
                  />
                ))}
              </>
            ) : null}
          </>
        ) : collection.state.status === 'loading' ? (
          <>
            <Ghost height={COLLECTION_HERO_HEIGHT} radius={16} />
            <Ghost height={COLLECTION_TASTER_HEIGHT} />
          </>
        ) : collection.state.status === 'error' ? (
          <StatusCard text={p.collection.failed} action={p.retry} onAction={collection.retry} />
        ) : (
          <Animated.View entering={fadeIn} style={{ gap: 16 }}>
            <Collection data={collection.state.data} watchedCount={watchedCount} />
          </Animated.View>
        )}
      </Animated.ScrollView>
      <TopFade />
      <BottomFade height={tabSpace + 40 + (switcher ? KIND_SWITCH_SPACE : 0)} tabBar />
      {switcher}
    </View>
  );
}

export function Stars({ n, size = 16 }: { n: number; size?: number }) {
  return (
    <View style={[s.row, { gap: 1 }]}>
      {[1, 2, 3, 4, 5].map((i) => (
        <Icon key={i} name="star" size={size} color={i <= n ? C.yellow : C.muted} fill={i <= n ? C.yellow : 'none'} />
      ))}
    </View>
  );
}

function Collection({ data, watchedCount }: { data: BeerCollection; watchedCount: number }) {
  const router = useNvRouter();
  const c = t.nv.piva.collection;
  const taster = data.taster;
  const progress = taster && taster.target ? taster.have / taster.target : 0;
  return (
    <>
      <View style={[s.row, { gap: 14 }]}>
        <D s={88} lh={0.9} c={C.yellow}>
          {fmtCount(data.distinctBeers)}
        </D>
        <View style={{ gap: 2 }}>
          <T s={19} w={700}>
            {c.distinct(data.distinctBeers)}
          </T>
          <T s={13} c={C.muted}>
            {c.fromDrunk(data.drunkTotal, data.breweries)}
          </T>
        </View>
      </View>
      {taster ? (
        <View style={{ backgroundColor: C.card, borderRadius: 24, padding: 16, gap: 14 }}>
          <View style={[s.row, { gap: 12 }]}>
            <View style={{ width: 44, height: 44 }}>
              <View style={[{ width: 44, height: 44, borderRadius: 22, borderWidth: 2, borderColor: C.yellow, backgroundColor: C.yellowSoft }, s.center]}>
                <Icon name="medal" size={20} color={C.yellow} />
              </View>
            </View>
            <View style={[s.fill, { gap: 2 }]}>
              <T s={16} w={700}>
                {c.taster(ROMAN[taster.level - 1] ?? String(taster.level))}
              </T>
              <T s={12} c={C.muted}>
                {c.tasterSub(taster.tier)}
              </T>
            </View>
            <D s={26}>{`${taster.have}/${taster.target}`}</D>
          </View>
          <View style={{ height: 8, borderRadius: 4, backgroundColor: C.control }}>
            <View style={{ width: `${Math.round(progress * 100)}%`, height: 8, borderRadius: 4, backgroundColor: C.yellow }} />
          </View>
          {taster.missing ? (
            <Row
              last
              title={taster.missing.name}
              sub={taster.missing.nearestDistanceM !== null ? c.missingNear(fmtDistance(taster.missing.nearestDistanceM)) : c.missing}
              chevron
              onPress={() => openBeer(router, taster.missing!.productKey)}
            />
          ) : (
            <Row last title={c.tasterDone} />
          )}
        </View>
      ) : null}
      {data.against.length ? (
        <>
          <T s={17} w={700}>
            {c.against}
          </T>
          <Card>
            {data.against.map((beer, i) => (
              <Row
                key={beer.productKey}
                last={i === data.against.length - 1}
                title={beer.name}
                sub={c.national(fmtRating(beer.ratingAvg))}
                onPress={() => openBeer(router, beer.productKey)}
                trailing={
                  <View style={{ alignItems: 'flex-end', gap: 2 }}>
                    <Stars n={Math.round(beer.myRating)} />
                    <T s={11} c={C.muted}>
                      {c.yours}
                    </T>
                  </View>
                }
              />
            ))}
          </Card>
        </>
      ) : null}
      <Card>
        <Row
          last
          leading={<Tile icon="bell" />}
          title={c.watched}
          trailing={
            <T s={15} w={600}>
              {String(watchedCount)}
            </T>
          }
          chevron
          onPress={() => router.push('/nv/hlidana-piva')}
        />
      </Card>
    </>
  );
}

export function HledatPivoScreen() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const p = t.nv.piva.search;
  const [q, setQ] = useState('');
  const [state, setState] = useState<Load<BeerSearchItem[]>>({ status: 'loading' });
  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => {
      void searchBeers(q, controller.signal).then((items) => {
        if (!controller.signal.aborted) setState(items ? { status: 'ready', data: items } : { status: 'error' });
      });
    }, q ? 250 : 0);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [q]);
  const list = state.status === 'ready' ? state.data : [];
  return (
    <View style={{ flex: 1, backgroundColor: C.bg, paddingTop: insets.top + 8 }}>
      <View style={[s.row, { paddingHorizontal: SCREEN_X, gap: 12 }]}>
        <View style={s.fill}>
          <Input icon="search" value={q} onChangeText={setQ} placeholder={p.placeholder} autoFocus height={48} />
        </View>
        <Press onPress={() => nvBack(router)} hitSlop={10}>
          <T s={15} w={700} c={C.yellow}>
            {p.cancel}
          </T>
        </Press>
      </View>
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ padding: SCREEN_X, paddingBottom: insets.bottom + 30 }}>
        {state.status === 'loading' ? (
          <Ghost height={SEARCH_GHOST_HEIGHT} />
        ) : state.status === 'error' ? (
          <StatusCard text={p.failed} />
        ) : !list.length ? (
          <StatusCard text={p.empty} />
        ) : (
          <Card>
            {list.map((b, i) => (
              <Row
                key={b.productKey}
                last={i === list.length - 1}
                leading={<Tile icon="beer" />}
                title={b.name}
                sub={[b.brandName, kindLine(b.styles, null)].filter(Boolean).join(' · ')}
                trailing={b.ratingAvg !== null ? <D s={22}>{fmtRating(b.ratingAvg)}</D> : undefined}
                onPress={() => openBeer(router, b.productKey, true)}
              />
            ))}
          </Card>
        )}
      </ScrollView>
    </View>
  );
}
