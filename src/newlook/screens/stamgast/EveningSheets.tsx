import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { TextInput, View } from 'react-native';
import { useFocusEffect, useLocalSearchParams, useRouter } from 'expo-router';
import { nvBack } from '@/newlook/navigation';

import { countDrink, placeKey, type CountPlace } from '@/counter/countDrink';
import { formatClock, formatPromile, formatZeroAt, isMorning, useAlcoholEstimate } from '@/counter/useAlcoholEstimate';
import { geohash8 } from '@/data/geohash';
import type { Pub } from '@/data/pubs';
import { BODY_LIMITS, drinkAbv, isBodyValueValid, type BodyProfile, type BodySex } from '@/drinks/alcoholEstimate';
import { contextFromPubKey, isContextPubKey, normalizeDrinkType } from '@/drinks/drinkTypes';
import { useNowTick } from '@/friends/useNowTick';
import { intlLocale, t } from '@/i18n';
import { useSettingsStore } from '@/stores/settingsStore';
import { rejectedFieldOf, useTallyStore, type TallyDrink, type TallySession } from '@/stores/tallyStore';
import { deleteSessionDrink, fixSessionDrink, moveSessionDrink, renameSessionDrinks } from '@/myBeers/drinkEdits';
import { formatPrice, parsePriceInputToCzk } from '@/utils/currency';

import { BackHeader, Screen } from '../../components/chrome';
import { Field, Input } from '../../components/forms';
import { Icon } from '../../components/Icon';
import { Sheet } from '../../components/overlays';
import { Button, Card, D, IconButton, Press, Row, Segmented, T } from '../../components/ui';
import { C, font, s } from '../../theme';
import { dialog, toast } from '../../ui/store';
import { PubVerdictSection } from './PubVerdict';
import { NightHangsNote, useNightHangs } from './NightHangsNote';
import { beerTally, canFixRejectedField, dateOfDay, dayKeyOf, hourlyTempo, isBeer, minutesBetween, nightsOf, type Night } from './eveningData';
import { durationLabel, nightDayLabel, priceInputOf, servingLine } from './stamgastFormat';
import { NO_VALUE } from '../../format';
import { useCountPlace } from './placeStore';
import { clamp, clockLabel, dayBounds, DayChips, dayChipLabel, floorToStep, PickerRow, pubFromSession, PubSearch, sameClockOn, stepWithin, TimeStepper, usePlaceSuggestions, type PlaceSuggestion } from './WhenWhere';
import { useNvParams, useNvRouter } from '../../duo/details';

function Counter({ value, onChange }: { value: number; onChange: (n: number) => void }) {
  const copy = t.nv.stamgast;
  return (
    <View style={[s.row, { gap: 10 }]}>
      <IconButton icon="minus" size={30} iconSize={14} onPress={() => onChange(Math.max(0, value - 1))} label={copy.minus} />
      <D s={24} lh={1} style={{ minWidth: 14, textAlign: 'center' }}>
        {String(value)}
      </D>
      <IconButton icon="plus" size={30} iconSize={14} onPress={() => onChange(value + 1)} label={copy.plus} />
    </View>
  );
}

function useAllNights() {
  const current = useTallyStore((st) => st.current);
  const history = useTallyStore((st) => st.history);
  return useMemo(() => {
    const sessions = current ? [current, ...history] : history;
    return { sessions, nights: nightsOf(sessions) };
  }, [current, history]);
}

/** The currency sign alone, for the price column. */
function currencySign(currency: Parameters<typeof formatPrice>[1]): string {
  return formatPrice(0, currency).replace(/[\d\s.,]/g, '');
}

type Open = 'when' | 'where' | null;
type BeerRow = { key: string; name: string; n: number; price: string };

const HOUR_MS = 3600000;
const SPACING_MS = 30 * 60000;

/** Today: now where I sit, else an hour before the evening. An earlier day: after its last drink, else 19:00. */
function defaultFrom(day: string, today: string, now: number, night: Night | undefined, whereISit: boolean): number {
  const { start, end } = dayBounds(day);
  const d = dateOfDay(day);
  const guess =
    day === today
      ? whereISit
        ? now
        : (night ? night.startMs : now) - HOUR_MS
      : night
        ? night.endMs + SPACING_MS
        : new Date(d.getFullYear(), d.getMonth(), d.getDate(), 19).getTime();
  return clamp(floorToStep(guess), start, Math.min(end, floorToStep(now)));
}

function placeOfSession(session: TallySession): CountPlace {
  const outside = contextFromPubKey(session.pubKey);
  return outside ? { kind: 'outside', context: outside } : { kind: 'pub', pub: pubFromSession(session) };
}

/** The place of the night's latest sitting, else where the counter stands today. */
function initialPlace(night: Night | undefined, live: CountPlace | null, isToday: boolean): CountPlace | null {
  const last = night?.sessions[night.sessions.length - 1];
  if (last) return placeOfSession(last);
  return isToday && live?.kind === 'pub' ? live : null;
}

function placeName(place: CountPlace): string {
  return place.kind === 'pub' ? place.pub.name : t.nv.stamgast.noPub;
}

export function DopsatSheet() {
  const router = useRouter();
  const copy = t.nv.stamgast;
  const { day: dayParam } = useLocalSearchParams<{ day?: string }>();
  const now = useNowTick();
  const today = dayKeyOf(new Date(now));
  const { sessions, nights } = useAllNights();
  const live = useCountPlace();
  const currency = useSettingsStore((st) => st.priceCurrency);
  const [day, setDay] = useState(() => (dayParam && /^\d{4}-\d{2}-\d{2}$/.test(dayParam) && dayParam <= today ? dayParam : today));
  const night = nights.find((n) => n.day === day);
  const running = useTallyStore((st) => (st.current && st.current.drinks.length > 0 ? st.current.pubKey : null));
  const sitsAt = (candidate: CountPlace | null, onDay: string) =>
    onDay === today && candidate?.kind === 'pub' && (placeKey(candidate) === running || (live?.kind === 'pub' && placeKey(candidate) === placeKey(live)));
  const [place, setPlace] = useState<CountPlace | null>(() => initialPlace(night, live, day === today));
  const [fromMs, setFromMs] = useState(() => defaultFrom(day, today, now, night, sitsAt(place, day)));
  const [toMs, setToMs] = useState<number | null>(null);
  const [editing, setEditing] = useState<'from' | 'to'>('from');
  const [timeTouched, setTimeTouched] = useState(false);
  const [placeTouched, setPlaceTouched] = useState(false);
  const [open, setOpen] = useState<Open>(() => (place ? 'when' : 'where'));
  const [scope, setScope] = useState<'me' | 'parta'>('me');
  const [typing, setTyping] = useState<number | null>(null);
  const [rows, setRows] = useState<BeerRow[]>(() => {
    const lastOfNight = night?.drinks.filter(isBeer).at(-1);
    const top = beerTally(sessions)[0];
    const name = lastOfNight?.beerName ?? top?.name ?? '';
    const priceCzk = lastOfNight ? lastOfNight.priceCzk : top?.last.priceCzk;
    return [{ key: 'r0', name, n: 1, price: typeof priceCzk === 'number' ? priceInputOf(priceCzk, currency) : '' }];
  });

  const total = rows.reduce((a, r) => a + (r.name.trim() ? r.n : 0), 0);
  const { start, end } = dayBounds(day);
  const latest = Math.min(end, now);
  const from = clamp(fromMs, start, latest);
  const to = toMs === null || total < 2 ? null : clamp(toMs, from, latest);
  const editingTo = editing === 'to' && total > 1;

  const firstPlaces = useMemo(() => {
    const out: PlaceSuggestion[] = [];
    for (const session of night?.sessions ?? []) {
      if (!isContextPubKey(session.pubKey)) out.push({ key: session.pubKey, place: placeOfSession(session), sub: dayChipLabel(day, today) });
    }
    if (live?.kind === 'pub') out.push({ key: placeKey(live), place: live });
    return out;
  }, [day, live, night, today]);
  const suggestions = usePlaceSuggestions(firstPlaces, sessions, today);

  const pickDay = (next: string) => {
    const nextNight = nights.find((n) => n.day === next);
    const nextPlace = placeTouched ? place : initialPlace(nextNight, live, next === today);
    setDay(next);
    setPlace(nextPlace);
    setFromMs(timeTouched ? sameClockOn(next, from) : defaultFrom(next, today, now, nextNight, sitsAt(nextPlace, next)));
    setToMs(null);
    setEditing('from');
  };
  const pickPlace = (next: CountPlace) => {
    setPlace(next);
    setPlaceTouched(true);
    if (!timeTouched) setFromMs(defaultFrom(day, today, now, night, sitsAt(next, day)));
    setOpen('when');
  };
  const pickEditing = (k: 'from' | 'to') => {
    if (k === 'to' && toMs === null) setToMs(clamp(from + (total - 1) * SPACING_MS, from, latest));
    setEditing(k);
  };
  const stepTime = (dir: 1 | -1) => {
    setTimeTouched(true);
    if (editingTo) setToMs((prev) => stepWithin(prev ?? from, dir, from, latest));
    else setFromMs((prev) => stepWithin(prev, dir, start, latest));
  };

  const save = () => {
    if (!place || !total) return;
    const step = total > 1 ? (to !== null ? (to - from) / (total - 1) : SPACING_MS) : 0;
    let i = 0;
    for (const row of rows) {
      const name = row.name.trim();
      if (!name) continue;
      const priceCzk = row.price.trim() ? parsePriceInputToCzk(row.price, currency) : null;
      for (let k = 0; k < row.n; k++) {
        const at = new Date(Math.min(from + step * i, latest)).toISOString();
        countDrink(
          place,
          {
            name,
            drinkType: 'beer',
            ...(priceCzk !== null ? { priceCzk } : {}),
            ...(place.kind === 'pub' ? { volumeMl: 500 } : {}),
          },
          { at },
        );
        i += 1;
      }
    }
    nvBack(router);
    toast({ kind: 'saved', title: copy.savedTitle, sub: copy.savedSub(nightDayLabel(day), total, place.kind === 'pub' ? place.pub.name : copy.noPubLower), at: 'bottom' });
    if (scope === 'parta') router.push({ pathname: '/nv/vyvesit', params: { day } });
  };

  const clock = to !== null ? `${clockLabel(from)}–${clockLabel(to)}` : clockLabel(from);
  return (
    <Sheet
      title={copy.backfillTitle}
      top={110}
      footer={<Button testID="backfill-save" label={copy.backfillSave(total)} sub={place ? undefined : copy.needPlace} disabled={!place || !total} onPress={save} />}
    >
      <Card pad={0} style={{ paddingHorizontal: 16 }}>
        <PickerRow testID="backfill-where" icon="map-pin" label={copy.where} value={place ? placeName(place) : copy.pickPub} muted={!place} open={open === 'where'} onPress={() => setOpen(open === 'where' ? null : 'where')} />
        {open === 'where' ? (
          <View style={{ borderBottomWidth: 1, borderBottomColor: C.hairline }}>
            <PubSearch selected={place ? placeKey(place) : null} suggestions={suggestions} noPub onPick={pickPlace} />
          </View>
        ) : null}
        <PickerRow last testID="backfill-when" icon="calendar" label={copy.when} value={copy.whenValue(dayChipLabel(day, today), clock)} open={open === 'when'} onPress={() => setOpen(open === 'when' ? null : 'when')} />
        {open === 'when' ? (
          <View style={{ gap: 14, paddingTop: 4, paddingBottom: 16 }}>
            <DayChips day={day} today={today} onChange={pickDay} />
            {total > 1 ? (
              <Segmented
                height={38}
                options={[
                  { key: 'from', label: copy.fromAt(clockLabel(from)) },
                  { key: 'to', label: to !== null ? copy.toAt(clockLabel(to)) : copy.to },
                ]}
                value={editingTo ? 'to' : 'from'}
                onChange={pickEditing}
              />
            ) : null}
            <TimeStepper testID="backfill-time" value={editingTo && to !== null ? to : from} min={editingTo ? from : start} max={latest} onStep={stepTime} />
          </View>
        ) : null}
      </Card>
      <View style={{ gap: 12 }}>
        <T s={15} w={700} c={C.muted}>
          {copy.beers}
        </T>
        <View style={{ backgroundColor: C.card, borderRadius: 24, paddingHorizontal: 16, paddingBottom: 8 }}>
          <View style={[s.row, { height: 40, borderBottomWidth: 1, borderBottomColor: C.hairline }]}>
            <T s={11} w={800} c={C.muted} style={[s.fill, { letterSpacing: 1 }]}>
              {copy.colBeer}
            </T>
            <T s={11} w={800} c={C.muted} style={{ width: 100, textAlign: 'center', letterSpacing: 1 }}>
              {copy.colCount}
            </T>
            <T s={11} w={800} c={C.muted} style={{ width: 80, textAlign: 'right', letterSpacing: 1 }}>
              {copy.colPrice}
            </T>
          </View>
          {rows.map((r, i) => (
            <View key={r.key} style={[s.row, { height: 62, borderBottomWidth: 1, borderBottomColor: C.hairline }]}>
              <View style={[s.fill, { gap: 2 }]}>
                <TextInput
                  testID={`backfill-name-${i}`}
                  value={r.name}
                  selection={typing === i ? undefined : { start: 0, end: 0 }}
                  onFocus={() => setTyping(i)}
                  onBlur={() => setTyping(null)}
                  onChangeText={(name) => setRows(rows.map((x, j) => (j === i ? { ...x, name } : x)))}
                  placeholder={copy.beerName}
                  placeholderTextColor={C.muted}
                  keyboardAppearance="dark"
                  selectionColor={C.yellow}
                  maxFontSizeMultiplier={1.4}
                  style={[font(15, 700), { padding: 0 }]}
                />
                <T s={12} c={C.muted}>
                  {place?.kind === 'outside' ? copy.noPubLower : servingLine({ volumeMl: 500 }, true)}
                </T>
              </View>
              <View style={{ width: 106, alignItems: 'center' }}>
                <Counter value={r.n} onChange={(n) => setRows(rows.map((x, j) => (j === i ? { ...x, n } : x)))} />
              </View>
              <View style={[s.row, { width: 76, height: 40, borderRadius: 12, paddingHorizontal: 10, backgroundColor: C.control, borderWidth: 1, borderColor: C.tint }]}>
                <TextInput
                  testID={`backfill-price-${i}`}
                  accessibilityLabel={copy.colPrice}
                  value={r.price}
                  onChangeText={(price) => setRows(rows.map((x, j) => (j === i ? { ...x, price: price.replace(/[^0-9.,]/g, '').slice(0, 6) } : x)))}
                  keyboardType="decimal-pad"
                  keyboardAppearance="dark"
                  maxFontSizeMultiplier={1.4}
                  style={[font(14, 600), { flex: 1, textAlign: 'right', padding: 0 }]}
                />
                <T s={14} w={600} c={r.price ? C.white : C.muted}>
                  {` ${currencySign(currency)}`}
                </T>
              </View>
            </View>
          ))}
          <Press accessibilityRole="button" accessibilityLabel={copy.addBeer} onPress={() => setRows([...rows, { key: `r${Date.now()}`, name: '', n: 1, price: '' }])} style={[s.row, { height: 56, gap: 12 }]}>
            <View style={[{ width: 32, height: 32, borderRadius: 16, backgroundColor: C.control }, s.center]}>
              <Icon name="plus" size={18} color={C.yellow} />
            </View>
            <T s={16} w={700} c={C.yellow}>
              {copy.addBeer}
            </T>
          </Press>
        </View>
      </View>
      <View>
        <View style={[s.row, { height: 42, borderRadius: 21, padding: 3, backgroundColor: C.tintSoft }]}>
          {(
            [
              ['me', copy.onlyMe, 'lock'],
              ['parta', copy.parta, 'users'],
            ] as const
          ).map(([k, label, icon]) => (
            <Press key={k} accessibilityRole="tab" accessibilityState={{ selected: scope === k }} onPress={() => setScope(k)} style={[s.fill, s.row, { alignSelf: 'stretch', justifyContent: 'center', gap: 6, borderRadius: 18 }, scope === k && { backgroundColor: C.white }]}>
              <Icon name={icon} size={15} color={scope === k ? C.black : C.text2} />
              <T s={15} w={scope === k ? 800 : 600} c={scope === k ? C.black : C.text2}>
                {label}
              </T>
            </Press>
          ))}
        </View>
      </View>
    </Sheet>
  );
}

/** The fix-form line for a refused field the form can change. */
function rejectedFieldHint(field: string | undefined): string | undefined {
  if (field === 'beer.volume_ml') return t.myBeers.fixDrinkHintVolume;
  if (field === 'beer.price_czk') return t.myBeers.fixDrinkHintPrice;
  if (field === 'beer.name') return t.myBeers.fixDrinkHintName;
  return undefined;
}

function rejectedLine(drink: TallyDrink): string {
  const field = rejectedFieldOf(drink);
  if (!canFixRejectedField(field)) return t.myBeers.drinkRejectedRemoveOnly;
  const hint = rejectedFieldHint(field);
  return hint ? t.nv.stamgast.rejectedWhy(hint) : t.myBeers.drinkRejected;
}

export function drinkActions(
  router: ReturnType<typeof useRouter>,
  day: string,
  startedAt: string,
  drink: TallyDrink,
  { onRemoved, removeDrink = (id) => deleteSessionDrink(startedAt, id) }: { onRemoved?: () => void; removeDrink?: (id: string) => boolean } = {},
) {
  const old = t.myBeers;
  const rejected = drink.syncStatus === 'rejected';
  const edit = () => router.push({ pathname: '/nv/opravit-pivo', params: { day, id: drink.id } });
  const remove = () => {
    if (removeDrink(drink.id)) onRemoved?.();
  };
  dialog({
    title: drink.beerName,
    ...(rejected ? { body: rejectedLine(drink) } : {}),
    actions: [
      { label: old.editDrinkCancel },
      ...(!rejected
        ? [{ label: t.nv.stamgast.editDrink, kind: 'raised' as const, onPress: edit }]
        : canFixRejectedField(rejectedFieldOf(drink))
          ? [{ label: t.nv.stamgast.fixDrink, kind: 'raised' as const, onPress: edit }]
          : []),
      {
        label: old.deleteDrinkConfirm,
        kind: 'danger',
        onPress: () =>
          dialog({
            title: old.deleteDrinkTitle,
            body: old.deleteDrinkBody,
            actions: [{ label: old.deleteDrinkCancel }, { label: old.deleteDrinkConfirm, kind: 'danger', onPress: remove }],
          }),
      },
    ],
  });
}

function FixDrinkSheet({ startedAt, drink }: { startedAt: string; drink: TallyDrink }) {
  const router = useRouter();
  const old = t.myBeers;
  const copy = t.nv.stamgast;
  const field = rejectedFieldOf(drink);
  const hint = rejectedFieldHint(field);
  const [name, setName] = useState(drink.beerName);
  const [volume, setVolume] = useState(typeof drink.volumeMl === 'number' ? String(drink.volumeMl) : '');
  const currency = useSettingsStore((st) => st.priceCurrency);
  const [price, setPrice] = useState(typeof drink.priceCzk === 'number' ? priceInputOf(drink.priceCzk, currency) : '');
  const priceCzk = price.trim() ? parsePriceInputToCzk(price, currency) : undefined;
  const volumeMl = Number(volume) > 0 ? Number(volume) : undefined;
  const problem = !name.trim() ? old.editDrinkEmpty : priceCzk === null ? old.fixDrinkHintPrice : null;
  const save = () => {
    if (problem) return;
    const fix = {
      beerName: name.trim(),
      drinkType: normalizeDrinkType(drink.drinkType),
      ...(priceCzk != null ? { priceCzk } : {}),
      ...(volumeMl !== undefined ? { volumeMl } : {}),
      ...(drink.servingType ? { servingType: drink.servingType } : {}),
    };
    if (fixSessionDrink(startedAt, drink, fix)) toast({ kind: 'saved', title: old.fixDrinkSaved, icon: 'pencil' });
    nvBack(router);
  };
  return (
    <Sheet title={old.fixDrinkTitle} top={150} footer={<Button testID="drink-fix-save" label={old.fixDrinkSubmit} sub={problem ?? undefined} disabled={!!problem} onPress={save} />}>
      {hint ? (
        <View style={[s.row, { gap: 8, alignItems: 'flex-start' }]}>
          <Icon name="circle-alert" size={16} color={C.yellow} />
          <T s={14} c={C.text2} lh={1.4} style={s.fill}>
            {hint}
          </T>
        </View>
      ) : null}
      <Field label={copy.fixName}>
        <Input testID="drink-fix-name" value={name} onChangeText={setName} placeholder={old.editDrinkPlaceholder} maxLength={80} autoFocus={!field || field === 'beer.name'} />
      </Field>
      <View style={[s.row, { gap: 10 }]}>
        <Field label={copy.fixVolume} style={s.fill}>
          <Input testID="drink-fix-volume" value={volume} onChangeText={(v) => setVolume(v.replace(/[^0-9]/g, '').slice(0, 4))} keyboardType="number-pad" autoFocus={field === 'beer.volume_ml'} />
        </Field>
        <Field label={copy.fixPrice} style={s.fill}>
          <Input testID="drink-fix-price" value={price} onChangeText={(v) => setPrice(v.replace(/[^0-9.,]/g, '').slice(0, 6))} keyboardType="decimal-pad" autoFocus={field === 'beer.price_czk'} />
        </Field>
      </View>
    </Sheet>
  );
}

function EditDrinkSheet({ session, drink }: { session: TallySession; drink: TallyDrink }) {
  const router = useRouter();
  const copy = t.nv.stamgast;
  const now = useNowTick();
  const today = dayKeyOf(new Date(now));
  const { sessions, nights } = useAllNights();
  const inPub = !isContextPubKey(session.pubKey);
  const originalAt = Date.parse(drink.at);
  const [name, setName] = useState(drink.beerName);
  const [atMs, setAtMs] = useState(originalAt);
  const [day, setDay] = useState(() => dayKeyOf(new Date(originalAt)));
  const [pub, setPub] = useState<Pub>(() => pubFromSession(session));
  const [open, setOpen] = useState<Open>(null);
  const { start, end } = dayBounds(day);
  const at = clamp(atMs, start, Math.min(end, now));
  const night = nights.find((n) => n.day === day);

  const firstPlaces = useMemo<PlaceSuggestion[]>(
    () => [session, ...(night?.sessions ?? [])].filter((x) => !isContextPubKey(x.pubKey)).map((x) => ({ key: x.pubKey, place: placeOfSession(x), sub: dayChipLabel(day, today) })),
    [day, night, session, today],
  );
  const suggestions = usePlaceSuggestions(firstPlaces, sessions, today);

  const next = name.trim();
  const pubKey = geohash8(pub.lat, pub.lng);
  const moved = inPub && pubKey !== session.pubKey;
  const changed = next !== drink.beerName || moved || at !== originalAt;
  const save = () => {
    if (!next || !changed) return;
    if (next !== drink.beerName) renameSessionDrinks(session.startedAt, [drink], next);
    if (moved || at !== originalAt) moveSessionDrink(session.startedAt, drink.id, { at: new Date(at).toISOString(), ...(moved ? { pub } : {}) });
    nvBack(router);
    toast({ kind: 'saved', title: copy.editDrinkSaved, icon: 'pencil', at: 'bottom' });
  };

  return (
    <Sheet title={copy.editDrinkTitle} footer={<Button testID="drink-edit-save" label={copy.editDrinkSave} sub={next ? undefined : t.myBeers.editDrinkEmpty} disabled={!next || !changed} onPress={save} />}>
      <Field label={copy.fixName}>
        <Input testID="drink-rename-input" value={name} onChangeText={setName} placeholder={t.myBeers.editDrinkPlaceholder} maxLength={160} returnKeyType="done" />
      </Field>
      <Card pad={0} style={{ paddingHorizontal: 16 }}>
        {inPub ? (
          <>
            <PickerRow testID="drink-edit-where" icon="map-pin" label={copy.where} value={pub.name} open={open === 'where'} onPress={() => setOpen(open === 'where' ? null : 'where')} />
            {open === 'where' ? (
              <View style={{ borderBottomWidth: 1, borderBottomColor: C.hairline }}>
                <PubSearch
                  selected={pubKey}
                  suggestions={suggestions}
                  onPick={(place) => {
                    if (place.kind === 'pub') setPub(place.pub);
                    setOpen(null);
                  }}
                />
              </View>
            ) : null}
          </>
        ) : null}
        <PickerRow last testID="drink-edit-when" icon="calendar" label={copy.when} value={copy.whenValue(dayChipLabel(day, today), clockLabel(at))} open={open === 'when'} onPress={() => setOpen(open === 'when' ? null : 'when')} />
        {open === 'when' ? (
          <View style={{ gap: 14, paddingTop: 4, paddingBottom: 16 }}>
            <DayChips
              day={day}
              today={today}
              onChange={(d) => {
                setDay(d);
                setAtMs(sameClockOn(d, at));
              }}
            />
            <TimeStepper testID="drink-edit-time" value={at} min={start} max={Math.min(end, now)} onStep={(dir) => setAtMs((prev) => stepWithin(prev, dir, start, Math.min(end, now)))} />
          </View>
        ) : null}
      </Card>
    </Sheet>
  );
}

/** Edits one logged drink of a past or running evening; a drink the server refused gets the fix form. */
export function OpravitPivoSheet() {
  const { day, id } = useLocalSearchParams<{ day: string; id: string }>();
  const { nights } = useAllNights();
  const [found] = useState(() => {
    const session = nights.find((n) => n.day === day)?.sessions.find((x) => x.drinks.some((d) => d.id === id));
    const drink = session?.drinks.find((d) => d.id === id);
    return session && drink ? { session, drink } : null;
  });
  if (!found) return null;
  if (found.drink.syncStatus === 'rejected') return <FixDrinkSheet startedAt={found.session.startedAt} drink={found.drink} />;
  return <EditDrinkSheet session={found.session} drink={found.drink} />;
}

export function EveningDetailScreen() {
  const router = useNvRouter();
  const copy = t.nv.stamgast;
  const { id } = useNvParams<{ id: string }>();
  const { nights } = useAllNights();
  const currency = useSettingsStore((st) => st.priceCurrency);
  const night = nights.find((n) => n.day === id);
  const hangs = useNightHangs(id ?? '');
  const shown = useRef(false);
  const gone = !night;
  useEffect(() => {
    if (night) shown.current = true;
  }, [night]);
  useFocusEffect(
    useCallback(() => {
      if (gone && shown.current) nvBack(router);
    }, [gone, router]),
  );
  if (!night) {
    return (
      <Screen header={<BackHeader />}>
        <T s={16} c={C.text2}>
          {copy.eveningMissing}
        </T>
      </Screen>
    );
  }
  const d = dateOfDay(night.day);
  const tempo = hourlyTempo(night);
  const peak = tempo.reduce((best, h) => (h.count > best.count ? h : best), { hour: 0, count: 0 });
  const sessionOf = new Map(night.sessions.flatMap((session) => session.drinks.map((drink) => [drink.id, session] as const)));
  const minutes = minutesBetween(night.startMs, night.endMs);
  const share = () => router.push({ pathname: '/nv/vyvesit', params: { day: night.day } });
  return (
    <Screen
      header={<BackHeader actions={hangs ? undefined : [{ icon: 'share', label: copy.share, onPress: share }]} />}
      footer={
        <View style={[s.row, { gap: 10 }]}>
          {hangs ? null : <Button label={copy.postToVycep} icon="megaphone" flex onPress={share} />}
          <Button testID="evening-add-beer" label={copy.addToNight} icon="plus" kind="raised" flex={!!hangs} style={{ paddingHorizontal: 18 }} onPress={() => router.push({ pathname: '/nv/dopsat', params: { day: night.day } })} />
        </View>
      }
    >
      <View style={{ gap: 8 }}>
        <D s={44}>{copy.eveningTitle(copy.weekdaysLong[d.getDay()], d.getDate(), d.getMonth() + 1)}</D>
        <T s={15} w={500} c={C.text2}>
          {night.pubs.map((p) => p.name).join(copy.pubSep)}
        </T>
        {hangs ? <NightHangsNote visibility={hangs.visibility} align="flex-start" /> : null}
      </View>
      <View style={[s.row, { justifyContent: 'space-between' }]}>
        {(
          [
            [String(night.beers), copy.statBeers(night.beers), C.yellow],
            [night.priced ? formatPrice(night.spentCzk, currency) : NO_VALUE, copy.statSpent, C.white],
            [durationLabel(minutes), copy.statTable, C.white],
          ] as const
        ).map(([v, l, c]) => (
          <View key={l} style={{ gap: 2 }}>
            <D s={36} lh={1} c={c}>
              {v}
            </D>
            <T s={12} c={C.muted}>
              {l}
            </T>
          </View>
        ))}
      </View>
      {tempo.length > 1 ? (
        <View style={{ backgroundColor: C.card, borderRadius: 24, padding: 16, gap: 14 }}>
          <View style={[s.row, { justifyContent: 'space-between' }]}>
            <T s={15} w={700}>
              {copy.tempo}
            </T>
            <T s={13} c={C.muted}>
              {copy.tempoPeak(peak.count, peak.hour)}
            </T>
          </View>
          <View style={[s.row, { gap: 8, height: 76, alignItems: 'flex-end' }]}>
            {tempo.map((h, i) => (
              <View key={i} style={{ flex: 1, alignItems: 'center', gap: 6 }}>
                <View
                  style={{
                    width: '100%',
                    height: h.count ? Math.min(52, 26 * h.count) : 4,
                    borderRadius: 6,
                    backgroundColor: h.count && h.count === peak.count ? C.white : h.count ? '#FFFFFF4D' : C.control,
                  }}
                />
                <T s={11} c={C.muted}>
                  {copy.hourLabel(h.hour)}
                </T>
              </View>
            ))}
          </View>
        </View>
      ) : null}
      <T s={19} w={700}>
        {copy.whatPoured}
      </T>
      <Card>
        {night.drinks.map((drink, i, arr) => {
          const session = sessionOf.get(drink.id);
          const inPub = !!session && !isContextPubKey(session.pubKey);
          return (
            <Row
              key={drink.id}
              last={i === arr.length - 1}
              onPress={session ? () => drinkActions(router, night.day, session.startedAt, drink, { onRemoved: arr.length === 1 ? () => nvBack(router) : undefined }) : undefined}
              chevron={!!session && drink.syncStatus === 'rejected'}
              leading={
                <T s={13} c={C.muted} style={{ width: 38 }}>
                  {formatClock(new Date(drink.at))}
                </T>
              }
              title={drink.beerName}
              titleWeight={700}
              sub={
                drink.syncStatus === 'rejected' ? (
                  <View style={{ gap: 4 }}>
                    <T s={13} w={500} c={C.muted}>
                      {[session?.pubName, servingLine(drink, inPub)].filter(Boolean).join(' · ')}
                    </T>
                    <View testID="drink-rejected" style={[s.row, { gap: 6, alignItems: 'flex-start' }]}>
                      <Icon name="circle-alert" size={14} color={C.yellow} />
                      <T s={13} w={600} c={C.text2} style={s.fill}>
                        {rejectedLine(drink)}
                      </T>
                    </View>
                  </View>
                ) : (
                  [session?.pubName, servingLine(drink, inPub)].filter(Boolean).join(' · ')
                )
              }
              trailing={
                typeof drink.priceCzk === 'number' ? (
                  <T s={15} w={700}>
                    {formatPrice(drink.priceCzk, currency)}
                  </T>
                ) : null
              }
            />
          );
        })}
      </Card>
      <PubVerdictSection night={night} />
    </Screen>
  );
}

function abvLabel(abv: number): string {
  return abv.toLocaleString(intlLocale, { maximumFractionDigits: 1 });
}

function BodySetup({ initial, onDone }: { initial: BodyProfile | null; onDone: () => void }) {
  const copy = t.nv.stamgast;
  const [sex, setSex] = useState<BodySex>(initial?.sex ?? 'male');
  const [age, setAge] = useState(initial ? String(initial.age) : '');
  const [height, setHeight] = useState(initial ? String(initial.heightCm) : '');
  const [weight, setWeight] = useState(initial ? String(initial.weightKg) : '');
  const valid = isBodyValueValid('age', Number(age)) && isBodyValueValid('heightCm', Number(height)) && isBodyValueValid('weightKg', Number(weight));
  const confirm = () => {
    if (!valid) return;
    const settings = useSettingsStore.getState();
    settings.setBodyProfile({ sex, age: Number(age), heightCm: Number(height), weightKg: Number(weight) });
    settings.setAlcoholEstimateHidden(false);
    onDone();
  };
  const fields = [
    [copy.age, age, setAge, copy.ageUnit, BODY_LIMITS.age],
    [copy.height, height, setHeight, copy.heightUnit, BODY_LIMITS.heightCm],
    [copy.weight, weight, setWeight, copy.weightUnit, BODY_LIMITS.weightKg],
  ] as const;
  return (
    <Sheet title={copy.odhadTitle} top={190} footer={<Button label={copy.odhadConfirm} disabled={!valid} onPress={confirm} />}>
      <T s={16} c={C.text2} lh={1.4} style={{ marginTop: -6 }}>
        {copy.odhadIntro}
      </T>
      <View style={{ gap: 12 }}>
        <T s={15} w={700} c={C.muted}>
          {copy.sex}
        </T>
        <Segmented
          height={44}
          options={[
            { key: 'male', label: copy.male },
            { key: 'female', label: copy.female },
          ]}
          value={sex}
          onChange={setSex}
        />
      </View>
      <Card>
        {fields.map(([label, value, setValue, unit, limits], i) => (
          <Row
            key={label}
            last={i === fields.length - 1}
            title={label}
            titleWeight={500}
            trailing={
              <View style={[s.row, { height: 36, borderRadius: 12, paddingHorizontal: 12, gap: 4, backgroundColor: C.control }]}>
                <TextInput
                  value={value}
                  onChangeText={(v) => setValue(v.replace(/[^0-9]/g, '').slice(0, 3))}
                  keyboardType="number-pad"
                  keyboardAppearance="dark"
                  selectionColor={C.yellow}
                  placeholder={String(Math.round((limits.min + limits.max) / 2))}
                  placeholderTextColor={C.muted}
                  style={[font(20, 800), { minWidth: 40, textAlign: 'right', padding: 0 }]}
                />
                <T s={13} c={C.muted}>
                  {unit}
                </T>
              </View>
            }
          />
        ))}
      </Card>
      <View style={[s.row, { gap: 8 }]}>
        <Icon name="lock" size={15} color={C.muted} />
        <T s={14} c={C.muted}>
          {copy.notSent}
        </T>
      </View>
      <View style={[s.row, { gap: 12, padding: 16, borderRadius: 20, borderWidth: 1, borderColor: C.hairline, alignItems: 'flex-start' }]}>
        <Icon name="triangle-alert" size={18} color={C.text2} />
        <T s={14} c={C.text2} lh={1.4} style={s.fill}>
          {copy.odhadWarning}
        </T>
      </View>
    </Sheet>
  );
}

export function OdhadSheet() {
  const router = useRouter();
  const copy = t.nv.stamgast;
  const profile = useSettingsStore((st) => st.bodyProfile);
  const { estimate, nowMs } = useAlcoholEstimate();
  const [editing, setEditing] = useState(false);

  if (!profile || editing) return <BodySetup initial={profile} onDone={() => setEditing(false)} />;

  const morning = !!estimate && isMorning(estimate);
  const live = !morning;
  const grouped = new Map<string, { n: number; abv: number }>();
  for (const drink of estimate?.drinks ?? []) {
    const entry = grouped.get(drink.beerName) ?? { n: 0, abv: drinkAbv(drink) };
    entry.n += 1;
    grouped.set(drink.beerName, entry);
  }
  const big = !estimate ? formatPromile(0) : morning ? formatClock(estimate.zeroAt) : formatPromile(estimate.now);
  const sexLabel = profile.sex === 'male' ? copy.male : copy.female;

  return (
    <Sheet
      title={copy.odhadTitle}
      top={live ? 130 : 330}
      footer={
        live ? (
          <Button
            label={copy.odhadOff}
            kind="raised"
            onPress={() => {
              const settings = useSettingsStore.getState();
              settings.setBodyProfile(null);
              settings.setAlcoholEstimateHidden(true);
              nvBack(router);
            }}
          />
        ) : undefined
      }
    >
      <View style={[s.row, { alignItems: 'flex-end', gap: 8, marginTop: -6 }]}>
        <D s={96} lh={0.95} c={C.yellow}>
          {big}
        </D>
        {live ? (
          <T s={34} w={700} style={{ marginBottom: 6 }}>
            ‰
          </T>
        ) : null}
      </View>
      <T s={15} c={C.text2} style={{ marginTop: -10 }}>
        {!estimate
          ? copy.odhadNothing
          : morning
            ? copy.odhadZeroAt(formatZeroAt(estimate.zeroAt, nowMs))
            : copy.odhadNow(formatPromile(estimate.low), formatPromile(estimate.high))}
      </T>
      {estimate && !morning ? (
        <Card>
          {estimate.rising ? (
            <Row
              leading={<Icon name="trending-up" size={20} />}
              title={copy.odhadRising(formatPromile(estimate.rising.promile), formatClock(estimate.rising.at))}
              titleWeight={700}
              sub={copy.odhadRisingSub}
            />
          ) : null}
          <Row last leading={<Icon name="moon" size={20} />} title={copy.odhadZero(formatZeroAt(estimate.zeroAt, nowMs))} titleWeight={700} sub={copy.odhadZeroSub} />
        </Card>
      ) : null}
      <T s={15} w={700} c={C.muted}>
        {copy.odhadCounts}
      </T>
      <View>
        {[...grouped.entries()].map(([name, g]) => (
          <Row key={name} title={copy.odhadDrink(g.n, name)} titleWeight={700} sub={copy.odhadAbv(abvLabel(g.abv))} />
        ))}
        <Row
          last
          title={copy.odhadProfile(sexLabel, profile.age, profile.heightCm, profile.weightKg)}
          titleWeight={700}
          sub={copy.odhadProfileSub}
          trailing={
            <Press onPress={() => setEditing(true)} style={[s.row, { gap: 4 }]}>
              <T s={14} w={700}>
                {copy.edit}
              </T>
              <Icon name="chevron-right" size={14} color={C.text2} />
            </Press>
          }
        />
      </View>
      <T s={13} c={C.muted} lh={1.4}>
        {copy.odhadFooter}
      </T>
    </Sheet>
  );
}

