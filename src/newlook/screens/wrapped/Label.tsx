import React from 'react';
import { Image, View } from 'react-native';
import type { SharedValue } from 'react-native-reanimated';

import { t as tr } from '@/i18n';

import { topShare } from './cards/shared';
import type { WrappedData, WrappedTypeId } from './model';
import { archivo, fitSize, Halftone, mono, W, WText } from './parts';

/** The story image is 1080 × 1920, drawn at 360 × 640 points and captured at 3×. */
export const STORY_W = 360;
export const STORY_H = 640;

const DRAWINGS: Record<WrappedTypeId, number> = {
  'na-jedno': require('../../../../assets/images/wrapped/typ-na-jedno.png'),
  partak: require('../../../../assets/images/wrapped/typ-partak.png'),
  objevitel: require('../../../../assets/images/wrapped/typ-objevitel.png'),
  ochutnavac: require('../../../../assets/images/wrapped/typ-ochutnavac.png'),
  stamgast: require('../../../../assets/images/wrapped/typ-stamgast.png'),
  klasik: require('../../../../assets/images/wrapped/typ-klasik.png'),
  pohodar: require('../../../../assets/images/wrapped/typ-pohodar.png'),
};

const INNER_W = STORY_W - 2 * 13 - 2 * 3 - 2 * 17;
/** Type names are round, wide capitals (O, D, Ř), so they are sized wider than the average capital. */
const NAME_EM = 0.84;

function TableRow({ label, value }: { label: string; value: string }) {
  return (
    <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', height: 29, borderTopWidth: 1.5, borderColor: W.ink, gap: 12 }}>
      <WText style={mono(12.5, W.ink, 2)}>{label}</WText>
      <WText numberOfLines={1} style={[mono(12.5, W.ink, 2), { flexShrink: 1, textAlign: 'right' }]}>
        {value.toUpperCase()}
      </WText>
    </View>
  );
}

/**
 * The collectible beer label of card 7, at story size. `pub` and `beer` are the
 * names cards 3 and 4 showed, null when those cards did not play.
 */
export function Label({ data, t, index, count, pub, beer }: { data: WrappedData; t: SharedValue<number>; index: number; count: number; pub: string | null; beer: string | null }) {
  const name = tr.nv.wrapped.type.names[data.type];
  const nameSize = fitSize(INNER_W, name.length, NAME_EM, 60, 30);
  return (
    <View style={{ width: STORY_W, height: STORY_H, backgroundColor: W.yellow, padding: 13 }}>
      <View style={{ flex: 1, borderWidth: 3, borderColor: W.ink, paddingHorizontal: 17, paddingTop: 22, paddingBottom: 16 }}>
        <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
          <WText style={mono(12.5, W.ink, 2)}>{tr.nv.wrapped.type.year}</WText>
          <WText style={mono(12.5, W.ink, 2)}>{tr.nv.wrapped.type.number(index, count)}</WText>
        </View>
        <WText style={[mono(12.5, W.ink, 2), { marginTop: 14 }]}>{tr.nv.wrapped.type.label}</WText>
        <WText numberOfLines={1} adjustsFontSizeToFit minimumFontScale={0.7} style={[archivo(nameSize, W.ink, 1.08), { marginTop: 4 }]}>
          {name}
        </WText>
        <WText style={[archivo(21, W.ink, 1.2), { marginTop: 6 }]}>{tr.nv.wrapped.type.mottos[data.type]}</WText>
        <View style={{ flex: 1, marginTop: 8, justifyContent: 'flex-end' }}>
          <View style={{ position: 'absolute', left: 0, right: 0, bottom: 0 }}>
            <Halftone t={t} start={0} width={INNER_W} height={48} color={W.ink} />
          </View>
          <Image source={DRAWINGS[data.type]} resizeMode="contain" style={{ flex: 1, width: '100%', maxHeight: 210, marginBottom: 18 }} />
        </View>
        <View style={{ marginTop: 14 }}>
          <TableRow label={tr.nv.wrapped.type.beers} value={String(data.beers)} />
          <TableRow label={tr.nv.wrapped.type.evenings} value={String(data.eveningCount)} />
          {pub ? <TableRow label={tr.nv.wrapped.type.pub} value={pub} /> : null}
          {beer ? <TableRow label={tr.nv.wrapped.type.beer} value={beer} /> : null}
          {data.compare?.beers ? <TableRow label={tr.nv.wrapped.compare.rank} value={tr.nv.wrapped.compare.top(topShare(data.compare.beers.topPercent))} /> : null}
        </View>
        <View style={{ height: 3, backgroundColor: W.ink, marginTop: 12 }} />
        <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginTop: 10 }}>
          <WText style={archivo(22, W.ink, 1.1)}>{tr.nv.wrapped.type.brand}</WText>
          <WText style={mono(13, W.ink, 1.5)}>{tr.nv.wrapped.type.web}</WText>
        </View>
      </View>
    </View>
  );
}
