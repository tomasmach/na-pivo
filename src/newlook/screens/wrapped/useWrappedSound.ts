import { useEffect, useRef, useState } from 'react';
import { createAudioPlayer, setAudioModeAsync, type AudioPlayer } from 'expo-audio';

import { loadSfx, setSfxMuted } from './sfx';

const MUSIC = require('../../../../assets/sounds/wrapped/kmoch-kdyz-si-nas-dedecek.m4a');
const VOLUME = 0.55;
const FADE_IN_MS = 1500;
const FADE_OUT_MS = 350;

/** Muting holds for the rest of the app session, so the next open stays quiet too. */
let mutedThisSession = false;

function ramp(player: AudioPlayer, timer: { current: ReturnType<typeof setInterval> | null }, to: number, duration: number, then?: () => void) {
  if (timer.current) clearInterval(timer.current);
  const from = player.volume;
  const started = Date.now();
  timer.current = setInterval(() => {
    const k = Math.min(1, (Date.now() - started) / duration);
    player.volume = from + (to - from) * k;
    if (k < 1) return;
    if (timer.current) clearInterval(timer.current);
    timer.current = null;
    then?.();
  }, 30);
}

/**
 * The stories' sound: Kmoch's polka like a jukebox in the corner of the pub,
 * plus the effects the cards play. The music fades in once `start` is true and
 * loops; everything keeps quiet when the phone is on silent or the person mutes
 * it, and stops when the stories close.
 */
export function useWrappedSound(start: boolean): { muted: boolean; toggle: () => void } {
  const [muted, setMuted] = useState(mutedThisSession);
  const player = useRef<AudioPlayer | null>(null);
  const fade = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    void setAudioModeAsync({ playsInSilentMode: false });
    const music = createAudioPlayer(MUSIC);
    music.loop = true;
    music.volume = 0;
    player.current = music;
    const unloadSfx = loadSfx();
    return () => {
      unloadSfx();
      if (fade.current) clearInterval(fade.current);
      fade.current = null;
      player.current = null;
      music.remove();
      void setAudioModeAsync({ playsInSilentMode: true });
    };
  }, []);

  useEffect(() => {
    setSfxMuted(muted);
  }, [muted]);

  useEffect(() => {
    const music = player.current;
    if (!music || !start) return;
    if (muted) {
      ramp(music, fade, 0, FADE_OUT_MS, () => music.pause());
      return;
    }
    music.play();
    ramp(music, fade, VOLUME, FADE_IN_MS);
  }, [start, muted]);

  const toggle = () => {
    mutedThisSession = !muted;
    setMuted(!muted);
  };

  return { muted, toggle };
}
