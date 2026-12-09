import React, { useState } from 'react';
import { Image, StyleSheet, View } from 'react-native';

import { t as tr } from '@/i18n';

import { BeerCard } from './cards/BeerCard';
import { CompareCard } from './cards/CompareCard';
import { CrewCard } from './cards/CrewCard';
import { EveningsCard } from './cards/EveningsCard';
import { NightCard } from './cards/NightCard';
import { PubCard } from './cards/PubCard';
import { SURFACE, type CardProps } from './cards/shared';
import { TotalCard } from './cards/TotalCard';
import { TypeCard } from './cards/TypeCard';
import { Label, STORY_H, STORY_W } from './Label';
import type { WrappedCardKind, WrappedData } from './model';
import { display, body, type Surface, W, WText } from './parts';

const BOARD = require('../../../../assets/images/wrapped/tabule.jpg');

export function SurfaceFill({ surface }: { surface: Surface }) {
  if (surface === 'board') {
    return (
      <View style={[StyleSheet.absoluteFill, { backgroundColor: '#272A29' }]}>
        <Image source={BOARD} resizeMode="cover" style={StyleSheet.absoluteFill} />
        <View style={[StyleSheet.absoluteFill, { backgroundColor: '#00000040' }]} />
      </View>
    );
  }
  return <View style={[StyleSheet.absoluteFill, { backgroundColor: surface === 'yellow' ? W.yellow : W.ink }]} />;
}

/** Names the type label repeats, exactly as cards 3 and 4 showed them. */
export function labelNames(data: WrappedData, secret: boolean): { pub: string | null; beer: string | null } {
  return { pub: data.pub ? (secret ? tr.nv.wrapped.pub.secret : data.pub.name) : null, beer: data.beer?.name ?? null };
}

export function CardView({ kind, ...props }: CardProps & { kind: WrappedCardKind }) {
  switch (kind) {
    case 'total':
      return <TotalCard {...props} />;
    case 'evenings':
      return <EveningsCard {...props} />;
    case 'pub':
      return <PubCard {...props} />;
    case 'beer':
      return <BeerCard {...props} />;
    case 'compare':
      return <CompareCard {...props} />;
    case 'crew':
      return <CrewCard {...props} />;
    case 'night':
      return <NightCard {...props} />;
    case 'type':
      return <TypeCard {...props} {...labelNames(props.data, props.secret)} />;
  }
}

/** The card is laid out at a phone-like size and scaled down whole into the story's safe area. */
const CARD_W = 340;
const CARD_H = 560;

function FittedCard({ children }: { children: React.ReactNode }) {
  const [box, setBox] = useState({ w: 0, h: 0 });
  const k = Math.min(box.w / CARD_W, box.h / CARD_H);
  return (
    <View style={{ flex: 1, marginHorizontal: 20, marginVertical: 16, alignItems: 'center', justifyContent: 'center' }} onLayout={(e) => setBox({ w: e.nativeEvent.layout.width, h: e.nativeEvent.layout.height })}>
      {k > 0 ? (
        <View style={{ width: CARD_W * k, height: CARD_H * k }}>
          <View style={{ position: 'absolute', left: 0, top: 0, width: CARD_W, height: CARD_H, transform: [{ scale: k }], transformOrigin: 'top left' }}>{children}</View>
        </View>
      ) : null}
    </View>
  );
}

/**
 * One card as a 9:16 story image: the finished card with the year and the app's
 * name, kept clear of the strips Instagram covers at the top and bottom.
 */
export function StoryFrame({ kind, ...props }: Omit<CardProps, 'story'> & { kind: WrappedCardKind }) {
  if (kind === 'type') return <Label data={props.data} t={props.t} index={props.index} count={props.count} {...labelNames(props.data, props.secret)} />;
  const surface = SURFACE[kind];
  const fg = surface === 'yellow' ? W.ink : W.paper;
  return (
    <View style={{ width: STORY_W, height: STORY_H, overflow: 'hidden' }}>
      <SurfaceFill surface={surface} />
      <View style={{ zIndex: 1, flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', paddingHorizontal: 20, paddingTop: 84 }}>
        <WText style={body(12, fg, 2)}>{tr.nv.wrapped.type.year}</WText>
        <WText style={display(15, fg, 1.2)}>{tr.nv.wrapped.type.brand}</WText>
      </View>
      <FittedCard>
        <CardView kind={kind} {...props} story />
      </FittedCard>
      <View style={{ paddingHorizontal: 20, paddingBottom: 84, alignItems: 'flex-end' }}>
        <WText style={body(12, fg, 1.5)}>{tr.nv.wrapped.type.web}</WText>
      </View>
    </View>
  );
}
