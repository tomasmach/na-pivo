import React from 'react';
import { View } from 'react-native';

import { t } from '@/i18n';
import { useActiveTourRun } from '@/tours/activeRun';
import { runGlance } from '@/tours/glance';

import { Glass, useTabBarSpace } from '../../components/chrome';
import { Icon } from '../../components/Icon';
import { Ghost } from '../../components/StatusCard';
import { D, Press, T } from '../../components/ui';
import { NO_VALUE } from '../../format';
import { C, s } from '../../theme';
import { fmtCount } from './model';
import { useRankingRegion } from './RankingFilterSheets';

const SHADES = [C.yellow, '#F7F7F2B3', '#F7F7F273', '#F7F7F242', '#F7F7F229'];
export const KIND_SWITCH_SPACE = 60;
const RANK_ROW_HEIGHT = 77;
const GHOST_ROWS = [0, 1, 2, 3, 4, 5];

/** Loading stand-ins at the size of the ranking rows that replace them. */
export function RankGhosts() {
  return (
    <View>
      {GHOST_ROWS.map((i) => (
        <Ghost key={i} height={RANK_ROW_HEIGHT - 8} radius={16} style={{ marginVertical: 4 }} />
      ))}
    </View>
  );
}
const TOUR_STRIP_SPACE = 64;

/** Share of raters per star, 5★ first, as one bar. */
export function DistBar({ shares, width = 230 }: { shares: number[]; width?: number }) {
  const usable = width - 8;
  return (
    <View style={[s.row, { width, height: 6, gap: 2, borderRadius: 3, overflow: 'hidden' }]}>
      {shares.map((x, i) => (
        <View key={i} style={{ width: Math.max(2, x * usable), height: 6, backgroundColor: SHADES[i] }} />
      ))}
    </View>
  );
}

function Move({ move, early }: { move: number | null | undefined; early?: boolean }) {
  if (move === undefined) return null;
  if (early) {
    return (
      <T s={11} w={700} c={C.muted}>
        {t.nv.piva.rankNew}
      </T>
    );
  }
  if (!move) {
    return (
      <T s={11} w={700} c={C.muted}>
        {NO_VALUE}
      </T>
    );
  }
  const up = move > 0;
  return (
    <View style={[s.row, { gap: 1 }]}>
      <Icon name={up ? 'arrow-up' : 'arrow-down'} size={11} color={up ? C.yellow : C.muted} />
      <T s={11} w={700} c={up ? C.yellow : C.muted}>
        {String(Math.abs(move))}
      </T>
    </View>
  );
}

/**
 * One place in a ranking: position and its move since last week, name and a
 * line under it, then either the average with the star bar and how many rated,
 * or a count with its unit.
 */
export function RankRow({
  position,
  lead = true,
  move,
  early,
  title,
  known,
  sub,
  stars,
  score,
  raters,
  unit,
  selected,
  onPress,
}: {
  position: number;
  /** Whether the first place shows in yellow; the bottom of a ranking does not lead. */
  lead?: boolean;
  /** Places gained since last week; undefined hides the line. */
  move?: number | null;
  early?: boolean;
  title: string;
  /** Mine: I rated or drank it. */
  known?: boolean;
  sub: string;
  stars?: number[];
  score: string;
  raters?: number;
  unit?: string;
  /** Open beside the list on the iPhone Duo, like a selected row in a split view. */
  selected?: boolean;
  onPress: () => void;
}) {
  return (
    <Press
      onPress={onPress}
      accessibilityState={selected ? { selected: true } : undefined}
      style={[
        s.row,
        { paddingVertical: 12, gap: 12, borderBottomWidth: 1, borderBottomColor: C.hairline },
        selected && { backgroundColor: C.yellowSoft, marginHorizontal: -12, paddingHorizontal: 12, borderRadius: 16, borderBottomColor: 'transparent' },
      ]}
    >
      <View style={{ width: 34, alignItems: 'center', gap: 2 }}>
        <D s={34} c={position === 1 && lead ? C.yellow : C.muted} numberOfLines={1} adjustsFontSizeToFit minimumFontScale={0.6}>
          {String(position)}
        </D>
        <Move move={move} early={early} />
      </View>
      <View style={[s.fill, { gap: 6 }]}>
        <View style={[s.row, { gap: 6 }]}>
          <T s={16} w={700} numberOfLines={1} style={{ flexShrink: 1 }}>
            {title}
          </T>
          {known ? (
            <View accessible accessibilityLabel={t.nv.piva.youKnowIt}>
              <Icon name="circle-check" size={15} color={C.yellow} />
            </View>
          ) : null}
        </View>
        {sub ? (
          <T s={12} w={500} c={C.muted} numberOfLines={1}>
            {sub}
          </T>
        ) : null}
        {stars ? <DistBar shares={stars} /> : null}
      </View>
      <View style={{ alignItems: 'flex-end', gap: 1 }}>
        <D s={30}>{score}</D>
        {raters !== undefined ? (
          <View style={[s.row, { gap: 3 }]}>
            <Icon name="users" size={11} color={C.muted} />
            <T s={11} w={600} c={C.muted}>
              {fmtCount(raters)}
            </T>
          </View>
        ) : unit ? (
          <T s={11} w={600} c={C.muted}>
            {unit}
          </T>
        ) : null}
      </View>
    </Press>
  );
}

/** The star bar legend, and the switch between best first and worst first. */
export function RatingHead() {
  const p = t.nv.piva;
  const order = useRankingRegion((st) => st.order);
  return (
    <View style={[s.row, { gap: 6, marginTop: -4 }]}>
      <View style={[s.row, s.fill, { gap: 6 }]}>
        <T s={12} w={500} c={C.muted} numberOfLines={1} style={{ flexShrink: 1 }}>
          {p.legendLead}
        </T>
        <T s={12} w={700} c={C.text2}>
          {p.legendTop}
        </T>
        <View style={[s.row, { gap: 2 }]}>
          {SHADES.map((c) => (
            <View key={c} style={{ width: 8, height: 6, borderRadius: 1, backgroundColor: c }} />
          ))}
        </View>
        <T s={12} w={700} c={C.text2}>
          {p.legendBottom}
        </T>
      </View>
      <Press
        haptic
        onPress={() => useRankingRegion.getState().setOrder(order === 'best' ? 'bottom' : 'best')}
        accessibilityRole="button"
        accessibilityHint={p.sortA11y}
        style={[s.row, { height: 34, borderRadius: 17, paddingHorizontal: 12, gap: 6, backgroundColor: C.control }]}
      >
        <View style={order === 'bottom' ? { transform: [{ scaleY: -1 }] } : undefined}>
          <Icon name="arrow-down-wide-narrow" size={14} color={C.yellow} />
        </View>
        <T s={13} w={700}>
          {order === 'best' ? p.sortBest : p.sortWorst}
        </T>
      </Press>
    </View>
  );
}

export function LeadText({ children }: { children: string }) {
  return (
    <T s={12} w={500} c={C.muted} style={{ marginTop: -4 }}>
      {children}
    </T>
  );
}

export type RankingKind = 'beers' | 'pubs';

/** Beers or pubs, floating above the tab bar where the thumb reaches it. */
export function KindSwitch({ kind, onKind }: { kind: RankingKind; onKind: (kind: RankingKind) => void }) {
  const tabSpace = useTabBarSpace();
  const tourStrip = !!runGlance(useActiveTourRun())?.next;
  const p = t.nv.piva;
  return (
    <View pointerEvents="box-none" style={{ position: 'absolute', left: 0, right: 0, bottom: tabSpace - 4 + (tourStrip ? TOUR_STRIP_SPACE : 0), alignItems: 'center' }}>
      <Glass style={[s.row, { height: 52, borderRadius: 26, padding: 5, gap: 4 }]}>
        <View accessibilityRole="tablist" accessibilityLabel={p.kindsA11y} style={[s.row, { gap: 4 }]}>
          {(['beers', 'pubs'] as const).map((k) => {
            const on = k === kind;
            return (
              <Press
                key={k}
                haptic
                onPress={() => onKind(k)}
                accessibilityRole="tab"
                accessibilityState={{ selected: on }}
                style={[s.row, { height: 42, minWidth: 112, justifyContent: 'center', borderRadius: 21, paddingHorizontal: 18, gap: 8, backgroundColor: on ? C.yellow : 'transparent' }]}
              >
                <Icon name={k === 'beers' ? 'beer' : 'store'} size={18} color={on ? C.black : C.white} />
                <T s={15} w={700} c={on ? C.black : C.white}>
                  {p.kinds[k]}
                </T>
              </Press>
            );
          })}
        </View>
      </Glass>
    </View>
  );
}
