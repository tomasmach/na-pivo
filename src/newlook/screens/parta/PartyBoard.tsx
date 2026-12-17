import React, { useCallback, useEffect, useRef, useState } from 'react';
import { View } from 'react-native';
import Animated from 'react-native-reanimated';

import {
  fetchPartyBoard,
  type PartyBoard,
  type PartyBoardCategory,
  type PartyBoardEntry,
  type PartyBoardPeriod,
} from '@/data/partyLeaderboardClient';
import { t } from '@/i18n';
import { useAccountStore } from '@/stores/accountStore';

import { BackHeader, Screen } from '../../components/chrome';
import { Icon } from '../../components/Icon';
import { Button, Chip, D, Person, Press, ProgressRing, Segmented, T } from '../../components/ui';
import { NO_VALUE } from '../../format';
import { fadeIn } from '../../motion';
import { C, s } from '../../theme';
import { useNvRouter } from '../../duo/details';
import { personInitial, personName } from './partaModel';
import { daysLeft, leaderLine, movement } from './partyBoardModel';
import { usePartaStore } from './partaStore';

type Tab = 'piva' | 'hospody' | 'maper';
const CATEGORY: Record<Tab, PartyBoardCategory> = { piva: 'beers', hospody: 'pubs', maper: 'mapper' };
const AVATAR = 46;

/** The board for one account, fresh on its first showing; a board fetched for an account that has since left is never shown. */
function usePartyBoard(category: PartyBoardCategory, period: PartyBoardPeriod) {
  const accountId = useAccountStore((st) => st.profile?.id ?? null);
  const shown = useRef(new Set<string>());
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ key: string; board: PartyBoard | null } | null>(null);
  const key = `${accountId}:${category}:${period}:${attempt}`;

  useEffect(() => {
    let alive = true;
    const board = `${accountId}:${category}:${period}`;
    void fetchPartyBoard(category, period, { force: attempt > 0 || !shown.current.has(board) }).then((next) => {
      if (!alive) return;
      shown.current.add(board);
      setResult({ key, board: next });
    });
    return () => {
      alive = false;
    };
  }, [accountId, attempt, category, key, period]);

  const current = result?.key === key ? result : null;
  return {
    board: current?.board ?? null,
    failed: !!current && !current.board,
    reload: useCallback(() => setAttempt((n) => n + 1), []),
  };
}

/** The Parta tab's way in: my place this week and who leads. */
export function PartyBoardCard() {
  const router = useNvRouter();
  const accountId = useAccountStore((st) => st.profile?.id ?? null);
  const dashboard = usePartaStore((st) => st.dashboard);
  const [state, setState] = useState<{ accountId: string | null; board: PartyBoard } | null>(null);

  useEffect(() => {
    let alive = true;
    void fetchPartyBoard('beers', 'week').then((board) => {
      if (alive && board) setState({ accountId, board });
    });
    return () => {
      alive = false;
    };
  }, [accountId, dashboard]);

  const board = state?.accountId === accountId ? state.board : null;
  if (!board) return null;
  const myRank = board.entries.find((e) => e.isMe)?.rank;
  const rank = myRank ? `${myRank}.` : NO_VALUE;
  return (
    <Animated.View entering={fadeIn}>
      <Press
        onPress={() => router.push('/nv/zebricek-party')}
        accessibilityRole="button"
        accessibilityLabel={t.nv.parta.partyBoardOpenA11y(rank)}
        style={[s.row, { gap: 16, minHeight: 76, paddingVertical: 12, paddingLeft: 22, paddingRight: 16, borderRadius: 24, backgroundColor: C.yellowWash, borderWidth: 1, borderColor: C.yellowEdge }]}
      >
        <D s={44} lh={1} c={C.yellow} style={{ minWidth: 34 }}>
          {rank}
        </D>
        <View style={[s.fill, { gap: 2 }]}>
          <T s={17} w={700}>
            {t.nv.parta.partyBoard}
          </T>
          <T s={13} w={500} c={C.muted}>
            {leaderLine(board)}
          </T>
        </View>
        <Icon name="chevron-right" size={18} color={C.muted} />
      </Press>
    </Animated.View>
  );
}

function MoveLine({ entry, compares }: { entry: PartyBoardEntry; compares: boolean }) {
  const move = movement(entry, compares);
  if (!move) return null;
  if (move.kind === 'same') {
    return (
      <T s={12} w={700} c={C.muted} accessibilityLabel={t.nv.parta.noMove}>
        {NO_VALUE}
      </T>
    );
  }
  const up = move.kind === 'up';
  return (
    <View
      accessible
      accessibilityLabel={up ? t.nv.parta.movedUp(move.by) : t.nv.parta.movedDown(move.by)}
      style={[s.row, { gap: 1 }]}
    >
      <Icon name={up ? 'arrow-up' : 'arrow-down'} size={11} color={up ? C.yellow : C.muted} />
      <T s={12} w={700} c={up ? C.yellow : C.muted}>
        {String(move.by)}
      </T>
    </View>
  );
}

function subLine(entry: PartyBoardEntry, tab: Tab): string {
  if (!entry.counted) return t.nv.parta.keepsNumbers;
  if (!entry.score) return tab === 'piva' ? t.nv.parta.noBeersYet : tab === 'hospody' ? t.nv.parta.noPubsYet : t.nv.parta.noXpYet;
  if (tab === 'maper') return entry.mapperTitle && entry.mapperLevel ? t.nv.parta.mapperLine(entry.mapperTitle, entry.mapperLevel) : t.nv.parta.noXpYet;
  const evenings = t.nv.parta.evenings(entry.evenings ?? 0);
  return `${evenings} · ${tab === 'piva' ? t.nv.parta.pubsCount(entry.pubs ?? 0) : t.nv.parta.beersCount(entry.beers ?? 0)}`;
}

function unit(tab: Tab, n: number): string {
  return tab === 'piva' ? t.nv.parta.unitBeers(n) : tab === 'hospody' ? t.nv.parta.unitPubs(n) : t.nv.parta.unitXp;
}

function BoardRow({ entry, tab, top, compares, last }: { entry: PartyBoardEntry; tab: Tab; top: number; compares: boolean; last: boolean }) {
  const router = useNvRouter();
  const score = entry.score ?? 0;
  const name = entry.isMe ? t.nv.parta.you : personName(entry.account);
  const rank = entry.rank ? String(entry.rank) : NO_VALUE;
  const body = (
    <View
      style={[
        s.row,
        { gap: 14, minHeight: 82, paddingVertical: 12, paddingHorizontal: 14 },
        entry.isMe
          ? { backgroundColor: C.yellowSoft, borderRadius: 20, borderWidth: 1, borderColor: C.yellowEdge }
          : !last && { borderBottomWidth: 1, borderBottomColor: C.hairline },
      ]}
    >
      <View style={{ width: 30, alignItems: 'center', gap: 2 }} accessible accessibilityLabel={entry.rank ? t.nv.parta.rankA11y(rank) : undefined}>
        <D s={34} lh={1} c={entry.rank === 1 ? C.yellow : entry.isMe ? C.white : C.muted}>
          {rank}
        </D>
        <MoveLine entry={entry} compares={compares} />
      </View>
      <View style={[{ width: AVATAR, height: AVATAR }, s.center]}>
        <ProgressRing size={AVATAR} stroke={3} progress={top > 0 ? score / top : 0} />
        <Person initial={personInitial(entry.account)} uri={entry.account.avatarUrl} size={AVATAR - 10} ring={false} />
      </View>
      <View style={[s.fill, { gap: 2 }]}>
        <T s={16} w={700} numberOfLines={1}>
          {name}
        </T>
        <T s={13} w={500} c={C.muted} numberOfLines={1}>
          {subLine(entry, tab)}
        </T>
      </View>
      {entry.counted ? (
        <View style={{ alignItems: 'flex-end' }}>
          <D s={30} lh={1} allowFontScaling={false}>
            {String(score)}
          </D>
          <T s={12} w={500} c={C.muted}>
            {unit(tab, score)}
          </T>
        </View>
      ) : (
        <Icon name="eye-off" size={18} color={C.muted} />
      )}
    </View>
  );
  if (entry.isMe) return body;
  return (
    <Press onPress={() => router.push({ pathname: '/nv/kamos/[id]', params: { id: entry.account.id } })} accessibilityRole="button">
      {body}
    </Press>
  );
}

function GhostRows() {
  return (
    <View style={{ opacity: 0.6 }}>
      {[0, 1, 2, 3].map((i) => (
        <View key={i} style={[s.row, { gap: 14, minHeight: 82, paddingHorizontal: 14, borderBottomWidth: i < 3 ? 1 : 0, borderBottomColor: C.hairline }]}>
          <View style={{ width: 30, height: 34, borderRadius: 8, backgroundColor: C.control }} />
          <View style={{ width: AVATAR, height: AVATAR, borderRadius: AVATAR / 2, backgroundColor: C.control }} />
          <View style={[s.fill, { gap: 8 }]}>
            <View style={{ width: 96, height: 14, borderRadius: 7, backgroundColor: C.control }} />
            <View style={{ width: 140, height: 12, borderRadius: 6, backgroundColor: C.control }} />
          </View>
          <View style={{ width: 30, height: 30, borderRadius: 8, backgroundColor: C.control }} />
        </View>
      ))}
    </View>
  );
}

export function PartyBoardScreen() {
  const router = useNvRouter();
  const [tab, setTab] = useState<Tab>('piva');
  const [period, setPeriod] = useState<PartyBoardPeriod>('week');
  const effectivePeriod = tab === 'maper' ? 'all' : period;
  const { board, failed, reload } = usePartyBoard(CATEGORY[tab], effectivePeriod);
  const left = tab === 'maper' ? null : daysLeft(board?.periodEnd ?? null);
  const top = Math.max(0, ...(board?.entries ?? []).map((e) => e.score ?? 0));
  const periods: { key: PartyBoardPeriod; label: string }[] = [
    { key: 'week', label: t.nv.parta.periodWeekShort },
    { key: 'year', label: t.nv.parta.periodYear },
    { key: 'all', label: t.nv.parta.periodTotal },
  ];

  return (
    <Screen header={<BackHeader />} gap={16}>
      <D s={44} accessibilityRole="header">
        {t.nv.parta.partyBoard}
      </D>
      <Segmented
        height={44}
        options={[
          { key: 'piva', label: t.nv.parta.tabBeers },
          { key: 'hospody', label: t.nv.parta.tabPubs },
          { key: 'maper', label: t.nv.parta.tabMapper },
        ]}
        value={tab}
        onChange={setTab}
      />
      {tab === 'maper' ? null : (
        <View style={[s.row, { gap: 8 }]}>
          {periods.map((p) => (
            <Chip key={p.key} label={p.label} active={period === p.key} plain height={40} onPress={() => setPeriod(p.key)} />
          ))}
          {left !== null && board?.period === period ? (
            <T s={13} w={500} c={C.muted} style={{ marginLeft: 'auto' }}>
              {t.nv.parta.daysLeft(left)}
            </T>
          ) : null}
        </View>
      )}
      {board ? (
        <Animated.View entering={fadeIn} style={{ gap: 24 }}>
          <View>
            {board.entries.map((entry, i, arr) => (
              <BoardRow
                key={entry.account.id}
                entry={entry}
                tab={tab}
                top={top}
                compares={board.comparesPrevious}
                last={i === arr.length - 1 || arr[i + 1]?.isMe}
              />
            ))}
          </View>
          {board.entries.length <= 2 ? (
            <View style={{ alignItems: 'center', gap: 10, paddingTop: 20, borderTopWidth: 1, borderTopColor: C.hairline }}>
              <D s={34} style={{ textAlign: 'center' }}>
                {board.entries.length === 2 ? t.nv.parta.duoTitle : t.nv.parta.soloTitle}
              </D>
              <T s={15} w={500} c={C.muted} lh={1.4} style={{ textAlign: 'center' }}>
                {t.nv.parta.moreFriendsBody}
              </T>
              <Button label={t.nv.parta.inviteFriend} icon="user-plus" style={{ marginTop: 6, paddingHorizontal: 26 }} onPress={() => router.push('/nv/sprava-party')} />
            </View>
          ) : null}
        </Animated.View>
      ) : failed ? (
        <View style={{ paddingVertical: 40, gap: 12, alignItems: 'center' }}>
          <T s={15} c={C.muted}>
            {t.nv.parta.boardFailed}
          </T>
          <Button label={t.nv.parta.retry} kind="raised" height={42} onPress={reload} />
        </View>
      ) : (
        <GhostRows />
      )}
    </Screen>
  );
}
