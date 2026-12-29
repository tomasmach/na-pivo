import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AppState, ScrollView, View, type ScrollViewInstance } from 'react-native';
import Animated, { useAnimatedStyle } from 'react-native-reanimated';
import { useIsFocused } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import type { FriendPubActivity } from '@/data/friendsClient';
import { TALK_MESSAGE_MAX, type TalkMessage } from '@/data/partaChatClient';
import type { PartaPlan } from '@/data/partaPlansClient';
import { t } from '@/i18n';
import { usePartaSignalStore } from '@/stores/partaSignalStore';

import { BackButton } from '../../components/chrome';
import { Input } from '../../components/forms';
import { Icon } from '../../components/Icon';
import { StatusCard } from '../../components/StatusCard';
import { Button, Card, IconButton, Person, Press, Row, Spinner, T } from '../../components/ui';
import { useNvParams, useNvRouter } from '../../duo/details';
import { nvBack } from '../../navigation';
import { fadeIn, fadeOut, useKeyboardLift } from '../../motion';
import { C, SCREEN_X, s } from '../../theme';
import { messageTime, personInitial, personName, planTitle } from './partaModel';
import { usePartaStore } from './partaStore';
import { askDeleteMessage, askMute, askReportMessage, sendMessage } from './talkActions';
import { loadTalk, markTalkRead, newestUnreadTalk, reloadTalk, useTalkStore, type PendingMessage } from './talkStore';

const POLL_MS = 5_000;
/** Closer to the end than this, a new message scrolls into view; further up I am reading older ones. */
const NEAR_END = 120;

const COUNTER_REFRESH_MS = 60_000;
let lastCounterRefresh = 0;

const openTalk = (id: string) => ({ pathname: '/nv/domluva/[id]', params: { id } }) as const;

function NewCount({ count, dark }: { count: number; dark?: boolean }) {
  return (
    <View style={[{ minWidth: 22, height: 22, borderRadius: 11, paddingHorizontal: 7, backgroundColor: dark ? C.black : C.yellow }, s.center]}>
      <T s={13} w={800} c={dark ? C.yellow : C.black} maxFontSizeMultiplier={1.1}>
        {count > 99 ? '99+' : String(count)}
      </T>
    </View>
  );
}

const lastAuthor = (chat: NonNullable<FriendPubActivity['chat']>) => (chat.last.isMine ? t.nv.parta.you : personName(chat.last.account));

/** The last message on a ticket; a tap opens the talk. Nothing while nobody wrote. */
export function TalkRow({ plan, yellow }: { plan: PartaPlan; yellow?: boolean }) {
  const router = useNvRouter();
  const chat = plan.chat;
  if (!chat) return null;
  const author = lastAuthor(chat);
  const ink = yellow ? C.black : C.text2;
  return (
    <Press
      haptic
      onPress={() => router.push(openTalk(plan.id))}
      accessibilityRole="button"
      accessibilityLabel={t.nv.parta.talkRowA11y(author, chat.last.body, chat.unread)}
      style={[s.row, { height: 44, borderRadius: 14, paddingHorizontal: 12, gap: 8, backgroundColor: yellow ? '#0A0A0A1A' : C.control }]}
    >
      <Icon name="message-circle" size={17} color={ink} />
      <T s={14} w={600} c={ink} numberOfLines={1} style={s.fill}>
        <T s={14} w={800} c={ink}>{`${author}: `}</T>
        {chat.last.body}
      </T>
      {chat.unread ? <NewCount count={chat.unread} dark={yellow} /> : null}
    </Press>
  );
}

/** The talk under an opened ticket: its last two messages and the way in. */
export function TalkCard({ plan }: { plan: PartaPlan }) {
  const router = useNvRouter();
  const focused = useIsFocused();
  const messages = useTalkStore((st) => st.talks[plan.id]?.talk?.messages);
  const pings = usePartaSignalStore((st) => st.talkPings);
  const unread = plan.chat?.unread ?? 0;
  const count = plan.chat?.count ?? 0;
  useEffect(() => {
    if (focused) void loadTalk(plan.id);
  }, [focused, plan.id, count, pings]);
  const last = messages?.slice(-2) ?? (plan.chat ? [{ id: 'last', ...plan.chat.last }] : []);
  const open = () => router.push(openTalk(plan.id));
  return (
    <Card>
      {/* The button below says the same to a screen reader, which reads the messages here one by one. */}
      <Press accessible={false} onPress={open}>
        <View style={[s.row, { height: 46, justifyContent: 'space-between' }]}>
          <T s={16} w={700}>
            {t.nv.parta.talk}
          </T>
          {unread ? <NewCount count={unread} /> : null}
        </View>
        {last.map((m, i) => (
          <Row
            key={m.id}
            last={i === last.length - 1}
            height={56}
            leading={<Person initial={personInitial(m.account)} uri={m.account.avatarUrl} size={36} />}
            title={
              <View style={[s.row, { gap: 8 }]}>
                <T s={15} w={700} numberOfLines={1} style={{ flexShrink: 1 }}>
                  {m.isMine ? t.nv.parta.you : personName(m.account)}
                </T>
                <T s={13} w={500} c={C.muted}>
                  {messageTime(m.createdAt)}
                </T>
              </View>
            }
            sub={
              <T s={15} w={500} c={C.text2} numberOfLines={1}>
                {m.body}
              </T>
            }
          />
        ))}
        {last.length ? null : (
          <T s={15} w={500} c={C.muted} style={{ paddingBottom: 12 }}>
            {t.nv.parta.talkEmpty}
          </T>
        )}
      </Press>
      <Button label={last.length ? t.nv.parta.talkOpen : t.nv.parta.talkFirst} kind="raised" height={44} onPress={open} style={{ marginTop: 4, marginBottom: 12 }} />
    </Card>
  );
}

/**
 * The newest unread message over the counter, right above its main button. Whoever pinged sits in a
 * pub with this screen open, not Parta. It floats, so an arriving message never moves − and + under a finger.
 */
export function CounterTalk({ bottom }: { bottom: number }) {
  const router = useNvRouter();
  const focused = useIsFocused();
  const plans = usePartaStore((st) => st.plans);
  const dashboard = usePartaStore((st) => st.dashboard);
  const pings = usePartaSignalStore((st) => st.talkPings);
  const seenPings = useRef(pings);
  useEffect(() => {
    if (!focused) return;
    // A push says there is something new; otherwise coming back to the counter asks at most once a minute.
    if (seenPings.current === pings && Date.now() - lastCounterRefresh < COUNTER_REFRESH_MS) return;
    seenPings.current = pings;
    lastCounterRefresh = Date.now();
    void usePartaStore.getState().refreshTalks();
  }, [focused, pings]);
  const activity = useMemo(() => {
    const live = dashboard ? [...(dashboard.myActiveActivity ? [dashboard.myActiveActivity] : []), ...dashboard.activeFriends] : [];
    const known = new Set((plans ?? []).map((p) => p.id));
    return newestUnreadTalk([...(plans ?? []), ...live.filter((row) => !known.has(row.id))]);
  }, [dashboard, plans]);
  const chat = activity?.chat;
  if (!activity || !chat) return null;
  const name = personName(chat.last.account);
  const mine = activity.id === dashboard?.myActiveActivity?.id || plans?.find((p) => p.id === activity.id)?.isMine;
  return (
    <Animated.View entering={fadeIn} exiting={fadeOut} style={{ position: 'absolute', left: SCREEN_X, right: SCREEN_X, bottom }}>
      <Press
        haptic
        testID="counter-talk"
        onPress={() => router.push(openTalk(activity.id))}
        accessibilityRole="button"
        accessibilityLabel={t.nv.parta.talkRowA11y(name, chat.last.body, chat.unread)}
        style={[s.row, { gap: 12, borderRadius: 20, paddingVertical: 10, paddingHorizontal: 14, backgroundColor: C.control, borderWidth: 1, borderColor: C.line }]}
      >
        <Person initial={personInitial(chat.last.account)} uri={chat.last.account.avatarUrl} size={36} />
        <View style={[s.fill, { gap: 2 }]}>
          <T s={13} w={600} c={C.text2} numberOfLines={1}>
            {mine ? t.nv.parta.counterTalkMine(name) : t.nv.parta.counterTalk(name, activity.name)}
          </T>
          <T s={16} w={700} numberOfLines={1}>
            {chat.last.body}
          </T>
        </View>
        <NewCount count={chat.unread} />
        <Icon name="chevron-right" size={16} color={C.muted} />
      </Press>
    </Animated.View>
  );
}

type Line =
  | { kind: 'message'; key: string; at: string; message: TalkMessage }
  | { kind: 'pending'; key: string; at: string; message: PendingMessage }
  | { kind: 'note'; key: string; at: string; text: string };

function Bubble({ message, onHold }: { message: TalkMessage; onHold: () => void }) {
  const mine = message.isMine;
  const name = mine ? t.nv.parta.you : personName(message.account);
  const hold = (
    <Press
      onLongPress={onHold}
      accessibilityLabel={`${name}, ${messageTime(message.createdAt)}: ${message.body}`}
      accessibilityHint={mine ? t.nv.parta.talkMineHint : t.nv.parta.talkTheirsHint}
      accessibilityActions={[{ name: 'longpress' }]}
      onAccessibilityAction={onHold}
      style={{
        backgroundColor: mine ? C.control : C.card,
        borderRadius: 20,
        ...(mine ? { borderBottomRightRadius: 6 } : { borderBottomLeftRadius: 6 }),
        paddingVertical: 10,
        paddingHorizontal: 14,
      }}
    >
      <T s={16} w={500} lh={1.3}>
        {message.body}
      </T>
    </Press>
  );
  if (mine) {
    return (
      <View style={{ alignSelf: 'flex-end', alignItems: 'flex-end', maxWidth: '80%', gap: 4 }}>
        {hold}
        <T s={12} w={500} c={C.muted} style={{ paddingRight: 4 }}>
          {messageTime(message.createdAt)}
        </T>
      </View>
    );
  }
  return (
    <View style={[s.row, { alignItems: 'flex-end', gap: 10, maxWidth: '88%' }]}>
      <Person initial={personInitial(message.account)} uri={message.account.avatarUrl} size={32} />
      <View style={{ flexShrink: 1, alignItems: 'flex-start', gap: 4 }}>
        <T s={12} w={700} c={C.muted} numberOfLines={1} style={{ paddingLeft: 4 }}>
          {`${name} ${messageTime(message.createdAt)}`}
        </T>
        {hold}
      </View>
    </View>
  );
}

function WaitingBubble({ message }: { message: PendingMessage }) {
  const status = message.sending ? t.nv.parta.talkSending : t.nv.parta.talkWaiting;
  return (
    <View accessible accessibilityLabel={`${message.body}. ${status}`} style={{ alignSelf: 'flex-end', alignItems: 'flex-end', maxWidth: '80%', gap: 4 }}>
      <View style={{ backgroundColor: C.control, borderRadius: 20, borderBottomRightRadius: 6, paddingVertical: 10, paddingHorizontal: 14 }}>
        <T s={16} w={500} lh={1.3} c={C.muted}>
          {message.body}
        </T>
      </View>
      <View style={[s.row, { gap: 5, paddingRight: 4 }]}>
        {message.sending ? null : <Icon name="cloud-off" size={13} color={C.muted} />}
        <T s={12} w={500} c={C.muted}>
          {status}
        </T>
      </View>
    </View>
  );
}

function Note({ text }: { text: string }) {
  return (
    <T s={13} w={600} c={C.muted} style={{ textAlign: 'center' }}>
      {text}
    </T>
  );
}

export function TalkScreen() {
  const router = useNvRouter();
  const insets = useSafeAreaInsets();
  const { id = '' } = useNvParams<{ id: string }>();
  const focused = useIsFocused();
  const entry = useTalkStore((st) => st.talks[id]);
  const draft = useTalkStore((st) => st.drafts[id] ?? '');
  const plan = usePartaStore((st) => st.plans?.find((p) => p.id === id) ?? null);
  const pings = usePartaSignalStore((st) => st.talkPings);
  const talk = entry?.talk ?? null;
  const pending = useMemo(() => entry?.pending ?? [], [entry?.pending]);
  const ended = !!entry?.gone || (!!talk && !talk.open);

  useEffect(() => {
    if (!focused || !id) return;
    const { setOpenTalk } = usePartaSignalStore.getState();
    setOpenTalk(id);
    let timer: ReturnType<typeof setInterval> | null = null;
    const start = () => {
      void loadTalk(id);
      timer ??= setInterval(() => void loadTalk(id), POLL_MS);
    };
    const stop = () => {
      if (timer) clearInterval(timer);
      timer = null;
    };
    if (AppState.currentState === 'active') start();
    const subscription = AppState.addEventListener('change', (state) => (state === 'active' ? start() : stop()));
    return () => {
      stop();
      subscription.remove();
      if (usePartaSignalStore.getState().openTalkId === id) setOpenTalk(null);
    };
  }, [focused, id]);
  useEffect(() => {
    if (focused && id && pings > 0) void reloadTalk(id);
  }, [focused, id, pings]);

  // The line stays where it was when I came, however much I read or others add since.
  const [firstNew, setFirstNew] = useState<string | null | undefined>(undefined);
  if (talk && firstNew === undefined) {
    const readAt = talk.readAt ? Date.parse(talk.readAt) : 0;
    const unread = talk.messages.find((m) => !m.isMine && Date.parse(m.createdAt) > readAt);
    setFirstNew(unread && unread !== talk.messages[0] ? unread.id : null);
  }

  const newest = talk?.messages.filter((m) => !m.isMine).at(-1);
  const seen = useRef<string | null>(null);
  useEffect(() => {
    if (!focused || !newest || seen.current === newest.id) return;
    seen.current = newest.id;
    if (talk?.readAt && Date.parse(newest.createdAt) <= Date.parse(talk.readAt)) return;
    void markTalkRead(id, newest.id);
  }, [focused, id, newest, talk?.readAt]);

  const lines = useMemo<Line[]>(() => {
    if (!talk) return [];
    const notes: Line[] = talk.going.map((g) => ({
      kind: 'note',
      key: `going-${g.account.id}`,
      at: g.at,
      text: g.isMine ? t.nv.parta.talkYouGo : t.nv.parta.talkGoes(personName(g.account)),
    }));
    const sent: Line[] = talk.messages.map((message) => ({ kind: 'message', key: message.id, at: message.createdAt, message }));
    const waiting: Line[] = pending.map((message) => ({ kind: 'pending', key: message.clientId, at: message.at, message }));
    return [...[...notes, ...sent].sort((a, b) => Date.parse(a.at) - Date.parse(b.at)), ...waiting];
  }, [pending, talk]);

  const scroll = useRef<ScrollViewInstance>(null);
  const nearEnd = useRef(true);
  const placed = useRef(false);
  const newLineY = useRef<number | null>(null);
  const onContentSize = useCallback(() => {
    if (!placed.current && newLineY.current !== null) {
      placed.current = true;
      nearEnd.current = false;
      scroll.current?.scrollTo({ y: Math.max(0, newLineY.current - 80), animated: false });
      return;
    }
    if (nearEnd.current) scroll.current?.scrollToEnd({ animated: placed.current });
    if (lines.length) placed.current = true;
  }, [lines.length]);

  const keyboard = useKeyboardLift();
  const base = Math.max(insets.bottom, 16);
  const lift = useAnimatedStyle(() => ({ paddingBottom: Math.max(base, keyboard.value + 12) }));

  const body = draft.trim();
  const send = () => {
    if (!body) return;
    useTalkStore.getState().setDraft(id, '');
    nearEnd.current = true;
    void sendMessage(id, body);
  };

  const place = plan ? planTitle(plan) : talk?.name ?? '';
  const host = talk && !talk.isMine ? t.nv.parta.talkHost(personName(talk.host)) : t.nv.parta.yourPing;
  // The ticket counts the host among those who go, but not on their own ticket.
  const going = talk ? talk.going.length + (talk.isMine ? 0 : 1) : 0;
  const sub = !talk ? '' : ended ? t.nv.parta.talkEndedShort : `${host}, ${going ? t.nv.parta.goingCount(going) : t.nv.parta.talkNobodyGoing}`;
  const canAnswer = !!talk && !ended && !talk.isMine && !talk.myResponse;

  return (
    <View style={{ flex: 1, backgroundColor: C.bg }}>
      <View style={[s.row, { gap: 12, paddingTop: insets.top + 8, paddingBottom: 12, paddingHorizontal: SCREEN_X, borderBottomWidth: 1, borderBottomColor: C.hairline }]}>
        <BackButton label={t.nv.profil.chrome.back} onPress={() => nvBack(router)} size={44} iconSize={20} />
        <View style={[s.fill, { gap: 1 }]} accessible accessibilityRole="header">
          <T s={17} w={700} numberOfLines={1}>
            {place || t.nv.parta.talk}
          </T>
          {sub ? (
            <T s={13} w={500} c={C.muted} numberOfLines={1}>
              {sub}
            </T>
          ) : null}
        </View>
        {talk && !ended ? <IconButton icon="ellipsis" size={44} iconSize={18} label={t.nv.parta.talkMoreA11y} onPress={() => askMute(id, talk.muted)} /> : null}
      </View>
      <Animated.View style={[{ flex: 1 }, lift]}>
        {!talk ? (
          <View style={{ flex: 1, padding: SCREEN_X, justifyContent: 'center' }}>
            {entry?.gone ? (
              <Note text={t.nv.parta.talkEnded} />
            ) : entry?.failed ? (
              <StatusCard text={t.nv.parta.talkFailed} action={t.nv.parta.retry} onAction={() => void loadTalk(id)} />
            ) : (
              <Spinner />
            )}
          </View>
        ) : (
          <ScrollView
            ref={scroll}
            keyboardShouldPersistTaps="handled"
            keyboardDismissMode="interactive"
            showsVerticalScrollIndicator={false}
            scrollEventThrottle={32}
            onScroll={({ nativeEvent: e }) => {
              nearEnd.current = e.contentSize.height - e.contentOffset.y - e.layoutMeasurement.height < NEAR_END;
            }}
            onLayout={() => {
              if (nearEnd.current) scroll.current?.scrollToEnd({ animated: false });
            }}
            onContentSizeChange={onContentSize}
            contentContainerStyle={{ flexGrow: 1, justifyContent: 'flex-end', gap: 14, paddingHorizontal: SCREEN_X, paddingVertical: 16 }}
          >
            <Note text={t.nv.parta.talkAudience} />
            {lines.map((line) => (
              <React.Fragment key={line.key}>
                {line.kind === 'message' && line.message.id === firstNew ? (
                  <View
                    onLayout={(e) => {
                      newLineY.current = e.nativeEvent.layout.y;
                    }}
                    style={[s.row, { gap: 10 }]}
                  >
                    <View style={{ flex: 1, height: 1, backgroundColor: C.yellowLine }} />
                    <T s={12} w={700} c={C.yellow}>
                      {t.nv.parta.talkNew}
                    </T>
                    <View style={{ flex: 1, height: 1, backgroundColor: C.yellowLine }} />
                  </View>
                ) : null}
                {line.kind === 'note' ? (
                  <Note text={line.text} />
                ) : line.kind === 'pending' ? (
                  <WaitingBubble message={line.message} />
                ) : (
                  <Bubble message={line.message} onHold={() => (line.message.isMine ? askDeleteMessage(id, line.message) : askReportMessage(line.message))} />
                )}
              </React.Fragment>
            ))}
            {talk.messages.length || pending.length || ended ? null : (
              <T s={15} w={500} c={C.muted} style={{ textAlign: 'center' }}>
                {t.nv.parta.talkEmpty}
              </T>
            )}
            {ended && talk.endedByHost ? <Note text={talk.isMine ? t.nv.parta.talkYouEnded : t.nv.parta.talkHostEnded(personName(talk.host))} /> : null}
          </ScrollView>
        )}
        {ended && talk ? (
          <View style={[s.center, { height: 52, borderTopWidth: 1, borderTopColor: C.hairline }]}>
            <T s={15} w={600} c={C.muted}>
              {t.nv.parta.talkEnded}
            </T>
          </View>
        ) : talk ? (
          <View style={{ paddingHorizontal: SCREEN_X, paddingTop: 12, gap: 12 }}>
            {canAnswer ? (
              <View style={[s.row, { gap: 10, borderRadius: 20, paddingVertical: 8, paddingLeft: 16, paddingRight: 8, backgroundColor: C.yellow }]}>
                <T s={16} w={700} c={C.black} numberOfLines={1} style={s.fill}>
                  {t.nv.parta.answerTitle}
                </T>
                <Button label={t.nv.parta.answer} kind="onYellow" height={44} onPress={() => router.push({ pathname: '/nv/odpoved', params: { id } })} />
              </View>
            ) : null}
            <View style={[s.row, { gap: 8, alignItems: 'flex-end' }]}>
              <Input
                testID="talk-input"
                value={draft}
                onChangeText={(text) => useTalkStore.getState().setDraft(id, text)}
                placeholder={t.nv.parta.talkPlaceholder}
                accessibilityLabel={t.nv.parta.talkPlaceholder}
                maxLength={TALK_MESSAGE_MAX}
                icon="message-circle"
                height={52}
                style={s.fill}
                returnKeyType="send"
                submitBehavior="submit"
                onSubmitEditing={send}
              />
              <IconButton
                testID="talk-send"
                icon="arrow-up"
                size={52}
                iconSize={20}
                label={t.nv.parta.talkSend}
                bg={body && !canAnswer ? C.yellow : body ? C.white : C.control}
                color={body ? C.black : C.muted}
                onPress={send}
              />
            </View>
          </View>
        ) : null}
      </Animated.View>
    </View>
  );
}
