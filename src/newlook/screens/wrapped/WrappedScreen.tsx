import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Pressable, View, type GestureResponderEvent, type ViewInstance } from 'react-native';
import { useIsFocused, useNavigation, useRouter } from 'expo-router';
import Animated, { cancelAnimation, Easing, ReduceMotion, runOnJS, runOnUI, useAnimatedStyle, useSharedValue, withTiming, type SharedValue } from 'react-native-reanimated';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { t as tr } from '@/i18n';
import { useHidePubNames } from '@/newlook/hiddenPubNames';
import { nvBack } from '@/newlook/navigation';

import { Button, IconButton } from '../../components/ui';
import { fadeIn, fadeInTiming, fadeOutTiming } from '../../motion';
import { SURFACE } from './cards/shared';
import { CardView, SurfaceFill } from './Frame';
import { wrappedCards, type WrappedData } from './model';
import { mono, useWrappedFonts, W, WText } from './parts';
import { useTimeline } from './timeline';
import { useWrapped } from './useWrapped';

/** How long a card stays before the next one comes on its own. */
const CARD_MS = 7000;
const HOLD_MS = 220;
/** The first card waits until the screen has faded in, so its entrance is seen whole. */
const SCREEN_FADE_MS = 350;

function Segment({ i, index, progress, color }: { i: number; index: number; progress: SharedValue<number>; color: string }) {
  const fill = useAnimatedStyle(() => ({ transform: [{ scaleX: i < index ? 1 : i > index ? 0 : progress.value }] }));
  return (
    <View style={{ flex: 1, height: 3, borderRadius: 1.5, backgroundColor: `${color}40`, overflow: 'hidden' }}>
      <Animated.View style={[{ flex: 1, backgroundColor: color, transformOrigin: 'left' }, fill]} />
    </View>
  );
}

function Card({ data, kind, index, count, secret, paused }: { data: WrappedData; kind: ReturnType<typeof wrappedCards>[number]; index: number; count: number; secret: boolean; paused: boolean }) {
  const t = useTimeline(false, paused);
  return <CardView kind={kind} data={data} t={t} story={false} index={index} count={count} secret={secret} />;
}

function Stories({ initial, openedAt }: { initial: WrappedData; openedAt: number }) {
  const router = useRouter();
  const navigation = useNavigation();
  const insets = useSafeAreaInsets();
  const focused = useIsFocused();
  const secret = useHidePubNames();
  const [data] = useState(initial);
  const cards = useMemo(() => wrappedCards(data), [data]);
  const [index, setIndex] = useState(0);
  const [replay, setReplay] = useState(0);
  const [holding, setHolding] = useState(false);
  const progress = useSharedValue(0);
  const chrome = useSharedValue(1);
  const root = useRef<ViewInstance>(null);
  const frame = useRef({ x: 0, width: 0 });
  const kind = cards[index];
  const surface = SURFACE[kind];
  const fg = surface === 'yellow' ? W.ink : W.paper;
  const last = index === cards.length - 1;

  useEffect(() => {
    navigation.setOptions({ statusBarStyle: surface === 'yellow' ? 'dark' : 'light' });
  }, [navigation, surface]);

  const next = useCallback(() => setIndex((i) => Math.min(cards.length - 1, i + 1)), [cards.length]);

  const fresh = useRef(true);
  useEffect(() => {
    fresh.current = true;
  }, [index, replay]);

  const [entered, setEntered] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setEntered(true), Math.max(0, openedAt + SCREEN_FADE_MS - Date.now()));
    return () => clearTimeout(timer);
  }, [openedAt]);

  const paused = holding || !focused || !entered;
  useEffect(() => {
    const fromZero = fresh.current;
    if (paused) {
      cancelAnimation(progress);
      if (fromZero) progress.value = 0;
      return;
    }
    fresh.current = false;
    runOnUI((restart: boolean, advance: boolean) => {
      'worklet';
      if (restart) progress.value = 0;
      progress.value = withTiming(1, { duration: CARD_MS * (1 - progress.value), easing: Easing.linear, reduceMotion: ReduceMotion.Never }, (finished) => {
        if (finished && advance) runOnJS(next)();
      });
    })(fromZero, !last);
    return () => cancelAnimation(progress);
  }, [paused, index, replay, last, next, progress]);

  useEffect(() => {
    chrome.value = withTiming(holding ? 0 : 1, holding ? fadeOutTiming() : fadeInTiming());
  }, [holding, chrome]);

  const onTap = (e: GestureResponderEvent) => {
    if (e.nativeEvent.pageX - frame.current.x < frame.current.width * 0.3) {
      if (index === 0) setReplay((n) => n + 1);
      else setIndex(index - 1);
    } else if (!last) {
      setIndex(index + 1);
    }
  };

  const chromeStyle = useAnimatedStyle(() => ({ opacity: chrome.value }));

  return (
    <View ref={root} style={{ flex: 1 }} onLayout={() => root.current?.measureInWindow((x, _y, w) => (frame.current = { x, width: w }))}>
      <SurfaceFill surface={surface} />
      <Animated.View style={[{ paddingTop: insets.top + 8, paddingHorizontal: 16 }, chromeStyle]}>
        <View style={{ flexDirection: 'row', gap: 4 }}>
          {cards.map((c, i) => (
            <Segment key={c} i={i} index={index} progress={progress} color={fg} />
          ))}
        </View>
        <View style={{ flexDirection: 'row', alignItems: 'center', marginTop: 8, paddingLeft: 4 }}>
          <WText style={{ flex: 1, fontFamily: 'SofiaSans-SemiBold', fontSize: 15, color: fg }}>{tr.nv.wrapped.storiesTitle}</WText>
          {kind !== 'type' ? (
            <IconButton
              icon="share"
              label={tr.nv.wrapped.share}
              color={fg}
              bg="transparent"
              size={40}
              testID="wrapped-share-card"
              onPress={() => router.push({ pathname: '/nv/wrapped-sdilet', params: { card: kind } })}
            />
          ) : null}
          <IconButton icon="x" label={tr.nv.wrapped.close} color={fg} bg="transparent" size={40} testID="wrapped-close" onPress={() => nvBack(router)} />
        </View>
      </Animated.View>
      <Pressable
        style={{ flex: 1 }}
        onPress={onTap}
        onLongPress={() => setHolding(true)}
        onPressOut={() => setHolding(false)}
        delayLongPress={HOLD_MS}
        accessibilityRole="button"
        accessibilityHint={tr.nv.wrapped.storiesTitle}
        testID="wrapped-stories"
      >
        <Animated.View key={`${kind}-${replay}`} entering={fadeIn} style={{ flex: 1, paddingHorizontal: 20, paddingTop: 22, paddingBottom: insets.bottom + 34 }}>
          <Card data={data} kind={kind} index={index + 1} count={cards.length} secret={secret} paused={holding || !entered} />
        </Animated.View>
      </Pressable>
    </View>
  );
}

function Message({ text, onRetry }: { text: string; onRetry?: () => void }) {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  return (
    <View style={{ flex: 1, backgroundColor: W.ink, paddingTop: insets.top + 8, paddingHorizontal: 20, paddingBottom: insets.bottom + 34 }}>
      <View style={{ alignItems: 'flex-end' }}>
        <IconButton icon="x" label={tr.nv.wrapped.close} color={W.paper} bg="transparent" size={40} onPress={() => nvBack(router)} />
      </View>
      <View style={{ flex: 1, justifyContent: 'center', gap: 24 }}>
        <WText style={mono(15, W.paper, 1.2)}>{text}</WText>
        {onRetry ? <Button label={tr.nv.wrapped.retry} onPress={onRetry} /> : null}
      </View>
    </View>
  );
}

export function WrappedScreen() {
  const [openedAt] = useState(() => Date.now());
  const fonts = useWrappedFonts();
  const { state, retry } = useWrapped();
  if (!fonts || state.status === 'loading') return <Message text={tr.nv.wrapped.loading} />;
  if (state.status !== 'ok') return <Message text={tr.nv.wrapped.offline} onRetry={retry} />;
  if (state.data.beers === 0) return <Message text={tr.nv.wrapped.empty} />;
  return <Stories initial={state.data} openedAt={openedAt} />;
}
