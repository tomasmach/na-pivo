import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ScrollView, View, type ScrollViewInstance } from 'react-native';

import { placeKey, type CountPlace } from '@/counter/countDrink';
import { formatClock } from '@/counter/useAlcoholEstimate';
import { decodeGeohash8 } from '@/data/geohash';
import { localPubSearch, resolvePubSearchResult, searchPubNames, type PubSearchResult } from '@/data/pubSearchClient';
import type { Pub } from '@/data/pubs';
import { isContextPubKey } from '@/drinks/drinkTypes';
import { t } from '@/i18n';
import { sessionDayKey, type TallySession } from '@/stores/tallyStore';

import { Input } from '../../components/forms';
import { Icon } from '../../components/Icon';
import { Chip, D, IconButton, Row, Spinner, T } from '../../components/ui';
import { C, s } from '../../theme';
import { toast } from '../../ui/store';
import { distanceLabel } from '../kompas/format';
import { useNvPlaceStore } from './placeStore';
import { dateOfDay, dayString } from './eveningData';
import { nightDayLabel } from './stamgastFormat';

const BACKFILL_DAYS = 60;
const STEP_MS = 15 * 60000;
const DAY_START_HOUR = 4;

/** 04:00 of the drinking day up to 03:59 the next morning. */
export function dayBounds(day: string): { start: number; end: number } {
  const d = dateOfDay(day);
  const start = new Date(d.getFullYear(), d.getMonth(), d.getDate(), DAY_START_HOUR).getTime();
  const next = new Date(d.getFullYear(), d.getMonth(), d.getDate() + 1, DAY_START_HOUR).getTime();
  return { start, end: next - 60000 };
}

export function floorToStep(ms: number): number {
  return Math.floor(ms / STEP_MS) * STEP_MS;
}

/** The same clock time on another drinking day; 01:30 stays after midnight of that night. */
export function sameClockOn(day: string, ms: number): number {
  const at = new Date(ms);
  const d = dateOfDay(day);
  const nextMorning = at.getHours() < DAY_START_HOUR ? 1 : 0;
  return new Date(d.getFullYear(), d.getMonth(), d.getDate() + nextMorning, at.getHours(), at.getMinutes()).getTime();
}

export function clamp(ms: number, min: number, max: number): number {
  return Math.min(Math.max(ms, min), Math.max(min, max));
}

function backfillDays(today: string): string[] {
  const d = dateOfDay(today);
  return Array.from({ length: BACKFILL_DAYS + 1 }, (_, i) => dayString(new Date(d.getFullYear(), d.getMonth(), d.getDate() - i, 12)));
}

export function dayChipLabel(day: string, today: string): string {
  const days = backfillDays(today);
  if (day === days[0]) return t.nv.stamgast.today;
  if (day === days[1]) return t.nv.stamgast.yesterday;
  return nightDayLabel(day);
}

export function clockLabel(ms: number): string {
  return formatClock(new Date(ms));
}

export function PickerRow({ icon, label, value, open, onPress, muted, last, testID }: { icon: 'map-pin' | 'calendar'; label: string; value: string; open: boolean; onPress: () => void; muted?: boolean; last?: boolean; testID?: string }) {
  return (
    <Row
      last={last && !open}
      height={56}
      leading={<Icon name={icon} size={18} color={C.muted} />}
      title={<T s={15} c={C.muted}>{label}</T>}
      trailing={
        <View testID={testID} style={[s.row, { gap: 8, flexShrink: 1 }]}>
          <T s={15} w={700} c={muted ? C.muted : C.white} numberOfLines={1} style={{ flexShrink: 1, maxWidth: 210 }}>
            {value}
          </T>
          <Icon name={open ? 'chevron-up' : 'chevron-down'} size={16} color={C.muted} />
        </View>
      }
      onPress={onPress}
    />
  );
}

export function DayChips({ day, today, onChange }: { day: string; today: string; onChange: (day: string) => void }) {
  const days = useMemo(() => backfillDays(today), [today]);
  const scroller = useRef<ScrollViewInstance>(null);
  const placed = useRef(false);
  return (
    <ScrollView ref={scroller} horizontal showsHorizontalScrollIndicator={false} style={{ marginHorizontal: -16 }} contentContainerStyle={{ gap: 8, paddingHorizontal: 16 }}>
      {days.map((d) => (
        <View
          key={d}
          onLayout={(e) => {
            if (d !== day || placed.current) return;
            placed.current = true;
            if (days.indexOf(d) > 1) scroller.current?.scrollTo({ x: Math.max(0, e.nativeEvent.layout.x - 48), animated: false });
          }}
        >
          <Chip plain label={dayChipLabel(d, today)} active={d === day} onPress={() => onChange(d)} />
        </View>
      ))}
    </ScrollView>
  );
}

const REPEAT_MS = 110;

/** A clock in quarter hours: − and + step once on a tap and keep stepping while held; adjustable for VoiceOver and TalkBack. */
export function TimeStepper({ value, min, max, onStep, testID }: { value: number; min: number; max: number; onStep: (dir: 1 | -1) => void; testID?: string }) {
  const canEarlier = value - STEP_MS >= min;
  const canLater = value + STEP_MS <= max;
  const label = clockLabel(value);
  const repeat = useRef<ReturnType<typeof setInterval> | null>(null);
  const stop = () => {
    if (repeat.current) clearInterval(repeat.current);
    repeat.current = null;
  };
  const hold = (dir: 1 | -1) => {
    stop();
    onStep(dir);
    repeat.current = setInterval(() => onStep(dir), REPEAT_MS);
  };
  useEffect(() => stop, []);
  const button = (dir: 1 | -1) => (
    <IconButton
      icon={dir < 0 ? 'minus' : 'plus'}
      size={44}
      iconSize={20}
      color={(dir < 0 ? canEarlier : canLater) ? C.white : C.dim}
      label={dir < 0 ? t.nv.stamgast.earlier : t.nv.stamgast.later}
      testID={testID ? `${testID}-${dir < 0 ? 'earlier' : 'later'}` : undefined}
      onPress={() => onStep(dir)}
      onLongPress={() => hold(dir)}
      onPressOut={stop}
    />
  );
  return (
    <View style={[s.row, { gap: 20, justifyContent: 'center' }]}>
      {button(-1)}
      <View
        accessible
        accessibilityRole="adjustable"
        accessibilityValue={{ text: label }}
        accessibilityActions={[{ name: 'increment' }, { name: 'decrement' }]}
        onAccessibilityAction={(e) => onStep(e.nativeEvent.actionName === 'increment' ? 1 : -1)}
        style={{ minWidth: 112, alignItems: 'center' }}
      >
        <D s={44} testID={testID ? `${testID}-value` : undefined}>
          {label}
        </D>
      </View>
      {button(1)}
    </View>
  );
}

/** One quarter hour from `ms` in `dir`, unless it would leave `min`..`max`. */
export function stepWithin(ms: number, dir: 1 | -1, min: number, max: number): number {
  const at = clamp(ms, min, max);
  const next = at + dir * STEP_MS;
  return next < min || next > max ? at : next;
}

/** The pub of an earlier evening, rebuilt from its geohash cell. */
export function pubFromSession(session: Pick<TallySession, 'pubKey' | 'pubName' | 'pubExternalId' | 'pubCity'>): Pub {
  const { lat, lng } = decodeGeohash8(session.pubKey);
  return { id: session.pubExternalId ?? `tally:${session.pubKey}`, name: session.pubName, lat, lng, ...(session.pubCity ? { city: session.pubCity } : {}) };
}

export type PlaceSuggestion = { key: string; place: CountPlace; sub?: string };

/** Pubs worth offering before any search: the given ones first, then recent evenings and the pubs around. */
export function usePlaceSuggestions(first: readonly PlaceSuggestion[], sessions: readonly TallySession[], today: string, limit = 6): PlaceSuggestion[] {
  const nearby = useNvPlaceStore((st) => st.candidates);
  return useMemo(() => {
    const out: PlaceSuggestion[] = [];
    const add = (item: PlaceSuggestion) => {
      if (out.length < limit && !out.some((o) => o.key === item.key)) out.push(item);
    };
    first.forEach(add);
    for (const session of sessions) {
      if (isContextPubKey(session.pubKey) || session.drinks.length === 0) continue;
      add({ key: session.pubKey, place: { kind: 'pub', pub: pubFromSession(session) }, sub: dayChipLabel(sessionDayKey(session), today) });
    }
    for (const c of nearby) add({ key: c.pubKey, place: { kind: 'pub', pub: c.pub }, sub: distanceLabel(c.distanceMeters) });
    return out;
  }, [first, sessions, nearby, today, limit]);
}

/** Search pubs by name, anywhere and without location; before typing it offers `suggestions`. */
export function PubSearch({
  selected,
  suggestions,
  noPub,
  onPick,
}: {
  selected: string | null;
  suggestions: readonly PlaceSuggestion[];
  noPub?: boolean;
  onPick: (place: CountPlace) => void;
}) {
  const copy = t.nv.stamgast;
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState<{ query: string; pubs: PubSearchResult[]; failed: boolean } | null>(null);
  const [resolving, setResolving] = useState<string | null>(null);
  const pickRun = useRef(0);
  const searching = query.trim().length >= 2;
  const settled = searching && search?.query === query;
  const results = !searching ? [] : settled ? (search?.pubs ?? []) : localPubSearch(query).slice(0, 6);

  useEffect(() => {
    if (!searching) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      void searchPubNames(query, controller.signal).then((res) => {
        if (controller.signal.aborted) return;
        setSearch({ query, pubs: res.pubs.slice(0, 6), failed: res.failed });
      });
    }, 300);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [searching, query]);

  const pick = (place: CountPlace) => {
    pickRun.current += 1;
    setResolving(null);
    onPick(place);
  };
  const pickResult = (r: PubSearchResult) => {
    if (resolving) return;
    const run = ++pickRun.current;
    setResolving(r.id);
    void resolvePubSearchResult(r).then((pub) => {
      if (run !== pickRun.current) return;
      setResolving(null);
      if (!pub) {
        toast({ kind: 'error', title: copy.pubLoadFailed, icon: 'circle-alert' });
        return;
      }
      setQuery('');
      onPick({ kind: 'pub', pub });
    });
  };
  const typeQuery = (next: string) => {
    pickRun.current += 1;
    setResolving(null);
    setQuery(next);
  };

  const check = <Icon name="check" size={18} color={C.yellow} />;
  return (
    <View style={{ gap: 4, paddingBottom: 6 }}>
      <Input testID="backfill-pub-search" value={query} onChangeText={typeQuery} placeholder={copy.pubSearch} icon="search" autoCorrect={false} returnKeyType="search" />
      {searching ? (
        <>
          {!settled && results.length === 0 ? (
            <View style={[s.center, { height: 52 }]}>
              <Spinner />
            </View>
          ) : null}
          {results.map((r, i) => (
            <Row
              key={r.id}
              last={i === results.length - 1 && !(settled && search?.failed)}
              height={52}
              title={r.name}
              sub={r.city || r.address || undefined}
              trailing={resolving === r.id ? <Spinner /> : null}
              onPress={() => pickResult(r)}
            />
          ))}
          {settled && search?.failed ? (
            <View style={[s.row, { gap: 6, minHeight: 40 }]}>
              <Icon name="cloud-off" size={14} color={C.muted} />
              <T s={13} c={C.muted} style={s.fill}>
                {copy.pubSearchOffline}
              </T>
            </View>
          ) : settled && results.length === 0 ? (
            <View>
              <T s={13} c={C.muted} style={{ paddingTop: 12, paddingBottom: noPub ? 0 : 12 }}>
                {copy.pubSearchEmpty}
              </T>
              {noPub ? <Row last height={52} title={copy.noPub} onPress={() => pick({ kind: 'outside', context: 'other' })} /> : null}
            </View>
          ) : null}
        </>
      ) : (
        <>
          {suggestions.map((item, i) => (
            <Row
              key={item.key}
              last={!noPub && i === suggestions.length - 1}
              height={52}
              title={item.place.kind === 'pub' ? item.place.pub.name : copy.noPub}
              sub={item.sub}
              trailing={selected === item.key ? check : null}
              onPress={() => pick(item.place)}
            />
          ))}
          {noPub ? (
            <Row
              last
              height={52}
              title={copy.noPub}
              trailing={selected === placeKey({ kind: 'outside', context: 'other' }) ? check : null}
              onPress={() => pick({ kind: 'outside', context: 'other' })}
            />
          ) : null}
        </>
      )}
    </View>
  );
}
