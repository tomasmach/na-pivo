import React, { useEffect, useMemo, useState } from 'react';
import { ScrollView, View } from 'react-native';
import Animated from 'react-native-reanimated';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { haversineMeters } from '@/compass/distance';
import { fetchPubRanking, type Position, type PubRankingPage } from '@/data/beersClient';
import { decodeGeohash8 } from '@/data/geohash';
import { fetchPubBoard, type PubBoard } from '@/data/pubBoardClient';
import { t } from '@/i18n';
import { usePubRatingsStore } from '@/stores/pubRatingsStore';
import { useTallyStore } from '@/stores/tallyStore';

import { BottomFade, TabHeader, TopFade, useTabBarSpace, useTabHeaderScroll } from '../../components/chrome';
import { StatusCard } from '../../components/StatusCard';
import { Chip, Row, Segmented } from '../../components/ui';
import { useDetailPages, useNvRouter } from '../../duo/details';
import { useBook } from '../../duo/layout';
import { useEdgeBleed } from '../../duo/paneContext';
import { NO_VALUE } from '../../format';
import { fadeIn } from '../../motion';
import { C, SCREEN_X } from '../../theme';
import { pubRatingSummary, PubStars } from '../stamgast/PubVerdict';
import { fmtCount, fmtDistance, fmtRating, lastKnownPosition } from './model';
import { useRankingRegion } from './RankingFilterSheets';
import { KIND_SWITCH_SPACE, LeadText, RankGhosts, RankRow, RatingHead } from './RankParts';
import { useLoad } from './states';

export type PubTab = 'best' | 'visits' | 'mine';

type Router = ReturnType<typeof useNvRouter>;

function openPub(router: Router, pub: { cacheKey: string; name: string; lat: number; lng: number }) {
  router.push({ pathname: '/nv/hospoda/[id]', params: { id: pub.cacheKey, name: pub.name, lat: String(pub.lat), lng: String(pub.lng) } });
}

function usePosition(): Position | null {
  const [position, setPosition] = useState<Position | null>(null);
  useEffect(() => {
    let alive = true;
    void lastKnownPosition().then((next) => {
      if (alive) setPosition(next);
    });
    return () => {
      alive = false;
    };
  }, []);
  return position;
}

/** The pub ranking from stars, the pubs where the most beers went down, and the pubs I rated. */
export function PubList({ tab, onTab, switcher }: { tab: PubTab; onTab?: (tab: PubTab) => void; switcher?: React.ReactNode }) {
  const router = useNvRouter();
  const insets = useSafeAreaInsets();
  const tabSpace = useTabBarSpace();
  const p = t.nv.piva;
  const copy = p.pubs;
  const myHalf = !onTab;
  const { book } = useBook();
  const openPage = useDetailPages('piva')[0];
  const bleed = useEdgeBleed(SCREEN_X);
  const city = useRankingRegion((st) => st.city);
  const order = useRankingRegion((st) => st.order);
  const ratings = usePubRatingsStore((st) => st.ratings);
  const position = usePosition();
  const onScroll = useTabHeaderScroll(myHalf ? 'piva-sbirka' : 'piva');

  const ranking = useLoad<PubRankingPage>(`${order}:${city ?? ''}`, (signal) => fetchPubRanking({ order, city }, signal), tab === 'best', 'pub-ranking');
  const board = useLoad<PubBoard>(`week:${city ?? ''}`, () => fetchPubBoard('week', city), tab === 'visits', 'pub-board');
  const page = ranking.state.status === 'ready' ? ranking.state.data : null;
  const boardData = board.state.status === 'ready' ? board.state.data : null;
  const cities = tab === 'best' ? page?.cities : tab === 'visits' ? boardData?.cities.map((c) => c.name) : undefined;
  useEffect(() => {
    if (cities) useRankingRegion.getState().setCities(cities);
  }, [cities]);

  const sub = (parts: (string | null | undefined)[], lat: number, lng: number) =>
    [...parts, position ? fmtDistance(haversineMeters(position, { lat, lng })) : null].filter(Boolean).join(' · ');
  const selected = (cacheKey: string) => openPage?.route === 'hospoda' && openPage.params.id === cacheKey;
  const state = tab === 'best' ? ranking.state : board.state;
  const retry = tab === 'best' ? ranking.retry : board.retry;

  return (
    <View style={{ flex: 1, backgroundColor: C.bg }}>
      <Animated.ScrollView
        onScroll={onScroll}
        scrollEventThrottle={16}
        showsVerticalScrollIndicator={false}
        contentContainerStyle={{ paddingTop: insets.top + 8, paddingHorizontal: SCREEN_X, gap: 16, paddingBottom: tabSpace + 30 + (switcher ? KIND_SWITCH_SPACE : 0) }}
      >
        {myHalf ? (
          <TabHeader tab="piva-sbirka" title={copy.tabs.mine} />
        ) : (
          <>
            <TabHeader tab="piva" title={p.pubsTitle} />
            <Segmented
              height={38}
              options={[
                { key: 'best', label: copy.tabs.best },
                { key: 'visits', label: copy.tabs.visits },
                ...(book ? [] : [{ key: 'mine' as const, label: copy.tabs.mine }]),
              ]}
              value={tab}
              onChange={onTab}
            />
          </>
        )}
        {tab === 'mine' ? (
          <MyPubs onOpen={(pub) => openPub(router, pub)} />
        ) : (
          <>
            <ScrollView horizontal showsHorizontalScrollIndicator={false} style={bleed.style} contentContainerStyle={[bleed.contentStyle, { gap: 8 }]}>
              <Chip label={city ?? copy.city} trailing="chevron-down" active={!!city} plain onPress={() => router.push('/nv/mesto')} />
            </ScrollView>
            {tab === 'visits' ? <LeadText>{copy.visitsLead}</LeadText> : page?.items.length ? <RatingHead /> : null}
            {state.status === 'loading' ? (
              <RankGhosts />
            ) : state.status === 'error' ? (
              <StatusCard text={copy.failed} action={p.retry} onAction={retry} />
            ) : tab === 'best' && page?.items.length ? (
              <Animated.View entering={fadeIn}>
                {page.items.map((pub) => (
                  <RankRow
                    key={pub.cacheKey}
                    position={pub.position}
                    lead={order === 'best'}
                    move={city ? undefined : pub.move}
                    early={page.early}
                    title={pub.name}
                    known={!!ratings[pub.cacheKey]?.stars}
                    sub={sub([city ? null : pub.city, pub.brandName], pub.lat, pub.lng)}
                    stars={pub.stars}
                    score={pub.ratingAvg !== null ? fmtRating(pub.ratingAvg) : NO_VALUE}
                    raters={pub.ratingCount}
                    selected={selected(pub.cacheKey)}
                    onPress={() => openPub(router, pub)}
                  />
                ))}
              </Animated.View>
            ) : tab === 'visits' && boardData?.entries.length ? (
              <Animated.View entering={fadeIn}>
                {boardData.entries.map((pub) => (
                  <RankRow
                    key={pub.key}
                    position={pub.rank}
                    title={pub.name}
                    known={!!ratings[pub.key]?.stars}
                    sub={sub([city ? null : pub.city], pub.lat, pub.lng)}
                    score={fmtCount(pub.beers)}
                    unit={p.unitBeers(pub.beers)}
                    selected={selected(pub.key)}
                    onPress={() => openPub(router, { cacheKey: pub.key, name: pub.name, lat: pub.lat, lng: pub.lng })}
                  />
                ))}
              </Animated.View>
            ) : (
              <StatusCard text={tab === 'visits' ? copy.visitsEmpty : city ? copy.cityEmpty : copy.rankingEmpty} />
            )}
          </>
        )}
      </Animated.ScrollView>
      <TopFade />
      <BottomFade height={tabSpace + 40 + (switcher ? KIND_SWITCH_SPACE : 0)} tabBar />
      {switcher}
    </View>
  );
}

/** Pubs I gave stars, best first, read from the phone so they show offline too. */
function MyPubs({ onOpen }: { onOpen: (pub: { cacheKey: string; name: string; lat: number; lng: number }) => void }) {
  const ratings = usePubRatingsStore((st) => st.ratings);
  const history = useTallyStore((st) => st.history);
  const mine = useMemo(() => {
    const names = new Map(history.map((session) => [session.pubKey, session.pubName]));
    return Object.entries(ratings)
      .filter(([, rating]) => rating.stars)
      .map(([pubKey, rating]) => ({ pubKey, rating, name: rating.name || names.get(pubKey) || '' }))
      .filter((pub) => pub.name)
      .sort((a, b) => (b.rating.stars ?? 0) - (a.rating.stars ?? 0) || b.rating.updatedAt.localeCompare(a.rating.updatedAt));
  }, [ratings, history]);
  if (!mine.length) return <StatusCard text={t.nv.piva.pubs.mineEmpty} />;
  return (
    <Animated.View entering={fadeIn}>
      {mine.map(({ pubKey, rating, name }, i) => {
        const { lat, lng } = decodeGeohash8(pubKey);
        return (
          <Row
            key={pubKey}
            last={i === mine.length - 1}
            title={name}
            titleWeight={700}
            sub={pubRatingSummary(rating) || undefined}
            onPress={() => onOpen({ cacheKey: pubKey, name, lat, lng })}
            trailing={<PubStars stars={rating.stars} />}
          />
        );
      })}
    </Animated.View>
  );
}
