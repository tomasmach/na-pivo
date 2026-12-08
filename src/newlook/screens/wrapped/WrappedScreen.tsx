import React, { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Pressable, StyleSheet, View, type GestureResponderEvent, type ViewInstance } from 'react-native';
import { useIsFocused, useNavigation, useRouter } from 'expo-router';
import Animated, { cancelAnimation, Easing, ReduceMotion, runOnJS, runOnUI, useAnimatedStyle, useReducedMotion, useSharedValue, withTiming, type DerivedValue, type SharedValue } from 'react-native-reanimated';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { t as tr } from '@/i18n';
import { useHidePubNames } from '@/newlook/hiddenPubNames';
import { nvBack } from '@/newlook/navigation';
import { useAccountStore } from '@/stores/accountStore';

import { Button, IconButton } from '../../components/ui';
import { fadeInTiming, fadeOutTiming } from '../../motion';
import { SURFACE } from './cards/shared';
import { CardView, SurfaceFill } from './Frame';
import { wrappedCards, type WrappedCardKind, type WrappedData } from './model';
import { mono, type Surface, useWrappedFonts, W, WText } from './parts';
import { type Entry, PourLayer } from './Pour';
import { ease, ENTRANCE_MS, mix, seg, useTimeline } from './timeline';
import { showWrapped, useWrapped } from './useWrapped';
import { useWrappedSound } from './useWrappedSound';
import { markWrappedSeen } from './wrappedSeen';

/** How long a card stays before the next one comes on its own. */
const CARD_MS = 7000;
const HOLD_MS = 220;
/** The first card waits until the screen has faded in, so its entrance is seen whole. */
const SCREEN_FADE_MS = 350;

/** How the card's own segment is filled: by the running progress, or fixed while the card is only under a new one. */
type Current = 'live' | 'full' | 'empty';

function LiveFill({ progress, color }: { progress: SharedValue<number>; color: string }) {
  const fill = useAnimatedStyle(() => ({ transform: [{ scaleX: progress.value }] }));
  return <Animated.View style={[{ flex: 1, backgroundColor: color, transformOrigin: 'left' }, fill]} />;
}

function Segment({ i, index, current, progress, color }: { i: number; index: number; current: Current; progress: SharedValue<number>; color: string }) {
  const live = i === index && current === 'live';
  const full = i < index || (i === index && current === 'full');
  return (
    <View style={{ flex: 1, height: 3, borderRadius: 1.5, backgroundColor: `${color}40`, overflow: 'hidden' }}>
      {live ? <LiveFill progress={progress} color={color} /> : full ? <View style={{ flex: 1, backgroundColor: color }} /> : null}
    </View>
  );
}

const CAMERA_MS = 1100;
/** The same object every frame once the camera has settled, so Reanimated stops sending it. */
const CAMERA_REST = { transform: [{ scale: 1 }] };

/** Memoised, so the screen's own state (pour, bar, status bar) never re-renders a playing card. */
const Card = memo(function Card({
  data,
  kind,
  index,
  count,
  secret,
  paused,
  cover,
}: {
  data: WrappedData;
  kind: WrappedCardKind;
  index: number;
  count: number;
  secret: boolean;
  paused: boolean;
  cover: DerivedValue<number>;
}) {
  const t = useTimeline(false, paused, cover);
  const camera = useAnimatedStyle(() => (t.value >= CAMERA_MS ? CAMERA_REST : { transform: [{ scale: mix(1.05, 1, seg(t.value, 0, CAMERA_MS, ease.out)) }] }));
  return (
    <Animated.View style={[{ flex: 1 }, camera]}>
      <CardView kind={kind} data={data} t={t} story={false} index={index} count={count} secret={secret} />
    </Animated.View>
  );
});

type Layer = { key: number; index: number; entry: Entry };

/** Each card carries its own bar, so the bar changes colour exactly where the new card has risen. */
function Chrome({
  cards,
  index,
  current,
  progress,
  opacity,
  music,
  onLayout,
}: {
  cards: WrappedCardKind[];
  index: number;
  current: Current;
  progress: SharedValue<number>;
  opacity: SharedValue<number>;
  music: { muted: boolean; toggle: () => void };
  onLayout: (height: number) => void;
}) {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const kind = cards[index];
  const fg = SURFACE[kind] === 'yellow' ? W.ink : W.paper;
  const style = useAnimatedStyle(() => ({ opacity: opacity.value }));
  return (
    <Animated.View
      onStartShouldSetResponder={() => true}
      onLayout={(e) => onLayout(e.nativeEvent.layout.height)}
      style={[{ position: 'absolute', left: 0, right: 0, top: 0, zIndex: 10, elevation: 10, paddingTop: insets.top + 8, paddingHorizontal: 16 }, style]}
    >
      <View style={{ flexDirection: 'row', gap: 4 }}>
        {cards.map((c, i) => (
          <Segment key={c} i={i} index={index} current={current} progress={progress} color={fg} />
        ))}
      </View>
      <View style={{ flexDirection: 'row', alignItems: 'center', marginTop: 8, paddingLeft: 4 }}>
        <WText style={{ flex: 1, fontFamily: 'SofiaSans-SemiBold', fontSize: 15, color: fg }}>{tr.nv.wrapped.storiesTitle}</WText>
        <IconButton
          icon={music.muted ? 'volume-x' : 'volume-2'}
          label={music.muted ? tr.nv.wrapped.soundOn : tr.nv.wrapped.soundOff}
          color={fg}
          bg="transparent"
          size={40}
          testID="wrapped-sound"
          onPress={music.toggle}
        />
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
  );
}

function Stories({ initial, openedAt }: { initial: WrappedData; openedAt: number }) {
  const navigation = useNavigation();
  const insets = useSafeAreaInsets();
  const focused = useIsFocused();
  const secret = useHidePubNames();
  const reduced = useReducedMotion();
  const accountId = useAccountStore((st) => st.session?.accountId ?? null);
  const [{ owner, data }] = useState(() => ({ owner: accountId, data: initial }));
  const cards = useMemo(() => wrappedCards(data), [data]);
  const [stack, setStack] = useState<Layer[]>(() => [{ key: 0, index: 0, entry: reduced ? 'none' : 'pour' }]);
  const [settled, setSettled] = useState(-1);
  const [covered, setCovered] = useState(-1);
  const [pending, setPending] = useState<Layer | null>(null);
  const [holding, setHolding] = useState(false);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [chromeH, setChromeH] = useState(insets.top + 59);
  const progress = useSharedValue(0);
  const chrome = useSharedValue(1);
  const root = useRef<ViewInstance>(null);
  const frame = useRef({ x: 0, width: 0 });
  const nextKey = useRef(1);
  const top = stack[stack.length - 1];
  const index = top.index;
  const poured = settled === top.key;
  const shown = covered >= top.key ? top : stack.length > 1 ? stack[stack.length - 2] : null;
  const surface: Surface = shown ? SURFACE[cards[shown.index]] : 'ink';
  const last = index === cards.length - 1;

  useEffect(() => {
    navigation.setOptions({ statusBarStyle: surface === 'yellow' ? 'dark' : 'light' });
  }, [navigation, surface]);

  useEffect(() => showWrapped(owner, data), [owner, data]);

  useEffect(() => {
    if (focused && covered >= 0) markWrappedSeen();
  }, [focused, covered]);

  const go = useCallback(
    (to: number, entry: Entry) => {
      if (entry === 'pour' && pending?.index === to) {
        setStack((s) => [...s, pending]);
        setPending(null);
        return;
      }
      const key = nextKey.current++;
      setStack((s) => [...s, { key, index: to, entry: reduced && entry === 'pour' ? 'fade' : entry }]);
    },
    [reduced, pending],
  );

  useEffect(() => {
    if (!poured || reduced || index + 1 >= cards.length || pending?.index === index + 1) return;
    const timer = setTimeout(() => setPending({ key: nextKey.current++, index: index + 1, entry: 'pour' }), ENTRANCE_MS);
    return () => clearTimeout(timer);
  }, [poured, reduced, index, cards.length, pending]);

  const cover = useCallback((key: number) => setCovered((k) => Math.max(k, key)), []);

  const settle = useCallback((key: number) => {
    setSettled((k) => Math.max(k, key));
    setStack((s) => {
      const at = s.findIndex((l) => l.key === key);
      return at > 0 ? s.slice(at) : s;
    });
  }, []);

  const next = useCallback(() => go(Math.min(cards.length - 1, index + 1), 'pour'), [go, cards.length, index]);

  const fresh = useRef(true);
  useEffect(() => {
    fresh.current = true;
  }, [top.key]);

  const [entered, setEntered] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setEntered(true), Math.max(0, openedAt + SCREEN_FADE_MS - Date.now()));
    return () => clearTimeout(timer);
  }, [openedAt]);

  const music = useWrappedSound(entered);
  const paused = holding || !focused || !entered || !poured;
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
  }, [paused, top.key, last, next, progress]);

  useEffect(() => {
    chrome.value = withTiming(holding ? 0 : 1, holding ? fadeOutTiming() : fadeInTiming());
  }, [holding, chrome]);

  const onTap = (e: GestureResponderEvent) => {
    if (e.nativeEvent.pageX - frame.current.x < frame.current.width * 0.3) go(Math.max(0, index - 1), 'fade');
    else if (!last) go(index + 1, 'pour');
  };

  return (
    <View
      ref={root}
      style={{ flex: 1, backgroundColor: W.ink }}
      onLayout={(e) => {
        setSize({ w: e.nativeEvent.layout.width, h: e.nativeEvent.layout.height });
        root.current?.measureInWindow((x, _y, w) => (frame.current = { x, width: w }));
      }}
    >
      <Pressable
        style={StyleSheet.absoluteFill}
        onPress={onTap}
        onLongPress={() => setHolding(true)}
        onPressOut={() => setHolding(false)}
        delayLongPress={HOLD_MS}
        accessible={false}
        testID="wrapped-stories"
      >
        {size.h > 0
          ? (pending ? [...stack, pending] : stack).map((layer) => (
              <PourLayer
                key={layer.key}
                id={layer.key}
                entry={layer.entry}
                start={entered && layer !== pending}
                width={size.w}
                height={size.h}
                interactive={layer.key === top.key}
                onCovered={cover}
                onDone={settle}
              >
                {(cover) => (
                  <>
                    <SurfaceFill surface={SURFACE[cards[layer.index]]} />
                    <View
                      accessible={cards[layer.index] !== 'type'}
                      accessibilityRole="button"
                      accessibilityHint={tr.nv.wrapped.storiesTitle}
                      accessibilityActions={[{ name: 'activate' }]}
                      onAccessibilityAction={() => {
                        if (!last) go(index + 1, 'pour');
                      }}
                      style={{ flex: 1, paddingHorizontal: 20, paddingTop: chromeH + 22, paddingBottom: insets.bottom + 34 }}
                    >
                      <Card data={data} kind={cards[layer.index]} index={layer.index + 1} count={cards.length} secret={secret} paused={holding || !entered} cover={cover} />
                    </View>
                    <Chrome
                      cards={cards}
                      index={layer.index}
                      current={layer.key === top.key ? 'live' : layer.index < index ? 'full' : 'empty'}
                      progress={progress}
                      opacity={chrome}
                      music={music}
                      onLayout={setChromeH}
                    />
                  </>
                )}
              </PourLayer>
            ))
          : null}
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
