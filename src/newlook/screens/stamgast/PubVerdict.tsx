import React from 'react';
import { View } from 'react-native';
import { useRouter } from 'expo-router';

import { formatClock } from '@/counter/useAlcoholEstimate';
import { isContextPubKey } from '@/drinks/drinkTypes';
import { t } from '@/i18n';
import { selectPubRating, usePubRatingsStore, type PubRating, type PubVerdict } from '@/stores/pubRatingsStore';

import { Icon } from '../../components/Icon';
import { Card, Press, T } from '../../components/ui';
import { C, s } from '../../theme';
import { dateOfDay, type Night } from './eveningData';

type Router = ReturnType<typeof useRouter>;

export function openPubVerdict(router: Router, pubKey: string, name: string, sub: string) {
  router.push({ pathname: '/nv/palec', params: { pubKey, name, sub } });
}

export function verdictLabel(verdict: PubVerdict): string {
  return verdict === 'like' ? t.myBeers.verdictLike : t.myBeers.verdictDislike;
}

/** Five small stars for a pub's rating, or a call to rate it. */
export function PubStars({ stars, size = 14 }: { stars: number | undefined; size?: number }) {
  if (!stars) {
    return (
      <View style={[s.row, { height: 34, borderRadius: 17, paddingHorizontal: 12, gap: 6, backgroundColor: C.control }]}>
        <Icon name="star" size={14} color={C.yellow} />
        <T s={13} w={700}>
          {t.nv.piva.pubRating.rate}
        </T>
      </View>
    );
  }
  return (
    <View style={[s.row, { gap: 1 }]} accessible accessibilityLabel={t.nv.piva.rating.starsA11y(stars)}>
      {[1, 2, 3, 4, 5].map((i) => (
        <Icon key={i} name="star" size={size} color={i <= stars ? C.yellow : C.muted} fill={i <= stars ? C.yellow : 'none'} />
      ))}
    </View>
  );
}

/** Tags and note of a star rating, e.g. "Dobře čepujou · Rychlá obsluha". */
export function pubRatingSummary(rating: PubRating | undefined): string {
  const tags = (rating?.tags ?? []).map((tag) => t.nv.piva.pubRating.tags[tag]);
  return [...tags, rating?.note ?? ''].filter(Boolean).join(' · ');
}

function PubVerdictRow({ pub, night, last }: { pub: Night['pubs'][number]; night: Night; last: boolean }) {
  const router = useRouter();
  const copy = t.nv.stamgast;
  const rating = usePubRatingsStore(selectPubRating(pub.pubKey));
  const summary = rating?.stars ? pubRatingSummary(rating) : '';
  const open = () => {
    const day = dateOfDay(night.day);
    const dayLabel = copy.eveningTitle(copy.weekdaysLong[day.getDay()], day.getDate(), day.getMonth() + 1);
    openPubVerdict(router, pub.pubKey, pub.name, copy.pubVerdictSheetSub(dayLabel, pub.beers));
  };
  return (
    <Press
      onPress={open}
      accessibilityRole="button"
      accessibilityLabel={copy.pubVerdictOpen(pub.name)}
      style={[s.row, { minHeight: 72, gap: 10 }, !last && { borderBottomWidth: 1, borderBottomColor: C.hairline }]}
    >
      <View style={[s.fill, { gap: 2, paddingVertical: 12 }]}>
        <T s={16} w={600} numberOfLines={1}>
          {pub.name}
        </T>
        <T s={13} c={C.muted} numberOfLines={1}>
          {summary || copy.pubVerdictRowSub(pub.beers, formatClock(new Date(pub.firstAt)))}
        </T>
      </View>
      <PubStars stars={rating?.stars} />
    </Press>
  );
}

/** "Stálo to za návrat?" under the drinks of an evening: one private thumb per pub of the night. */
export function PubVerdictSection({ night }: { night: Night }) {
  const copy = t.nv.stamgast;
  const byKey = new Map<string, Night['pubs'][number]>();
  for (const pub of night.pubs) {
    if (isContextPubKey(pub.pubKey)) continue;
    const seen = byKey.get(pub.pubKey);
    byKey.set(pub.pubKey, seen ? { ...seen, beers: seen.beers + pub.beers } : pub);
  }
  const pubs = [...byKey.values()];
  if (!pubs.length) return null;
  return (
    <>
      <View style={[s.row, { justifyContent: 'space-between' }]}>
        <T s={19} w={700}>
          {copy.pubVerdictTitle}
        </T>
      </View>
      <Card>
        {pubs.map((pub, i) => (
          <PubVerdictRow key={pub.pubKey} pub={pub} night={night} last={i === pubs.length - 1} />
        ))}
      </Card>
    </>
  );
}

/** A small star with my stars after a pub name in lists, or the old thumb, or nothing. */
export function VerdictMark({ pubKey, size = 13 }: { pubKey: string; size?: number }) {
  const rating = usePubRatingsStore(selectPubRating(pubKey));
  if (rating?.stars) {
    return (
      <View style={[s.row, { gap: 2 }]} accessible accessibilityLabel={t.nv.piva.rating.starsA11y(rating.stars)}>
        <Icon name="star" size={size} color={C.yellow} fill={C.yellow} />
        <T s={size} w={700} c={C.yellow}>
          {String(rating.stars)}
        </T>
      </View>
    );
  }
  const verdict = rating?.verdict;
  if (!verdict) return null;
  return (
    <View accessible accessibilityLabel={verdictLabel(verdict)}>
      <Icon name={verdict === 'like' ? 'thumbs-up' : 'thumbs-down'} size={size} color={verdict === 'like' ? C.yellow : C.muted} />
    </View>
  );
}
