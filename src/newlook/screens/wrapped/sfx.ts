import { createAudioPlayer, type AudioPlayer } from 'expo-audio';

const SOURCES = {
  pour: require('../../../../assets/sounds/wrapped/cepovani.m4a'),
  pen: require('../../../../assets/sounds/wrapped/fixa.m4a'),
  thud: require('../../../../assets/sounds/wrapped/bouchnuti.m4a'),
  coaster: require('../../../../assets/sounds/wrapped/tacek.m4a'),
  chain: require('../../../../assets/sounds/wrapped/retez.m4a'),
  chalk: require('../../../../assets/sounds/wrapped/krida.m4a'),
  clink: require('../../../../assets/sounds/wrapped/tuknuti.m4a'),
  printer: require('../../../../assets/sounds/wrapped/tiskarna.m4a'),
  tear: require('../../../../assets/sounds/wrapped/trhnuti.m4a'),
  slap: require('../../../../assets/sounds/wrapped/placnuti.m4a'),
} as const;

export type Sfx = keyof typeof SOURCES;

/** How loud each effect sits over the music. */
const VOLUME: Record<Sfx, number> = {
  pour: 0.45,
  pen: 0.55,
  thud: 0.9,
  coaster: 0.5,
  chain: 0.8,
  chalk: 0.6,
  clink: 1,
  printer: 0.45,
  tear: 0.85,
  slap: 0.9,
};

/** Effects that follow each other closely take turns on a few players, so one never cuts the last. */
const VOICES: Partial<Record<Sfx, number>> = { coaster: 3, thud: 2 };

let bank: Map<Sfx, AudioPlayer[]> | null = null;
let muted = false;
const turn = new Map<Sfx, number>();

/** Loads every effect for the open stories; the returned function releases them. */
export function loadSfx(): () => void {
  const loaded = new Map<Sfx, AudioPlayer[]>();
  for (const name of Object.keys(SOURCES) as Sfx[]) {
    loaded.set(
      name,
      Array.from({ length: VOICES[name] ?? 1 }, () => {
        const player = createAudioPlayer(SOURCES[name]);
        player.volume = VOLUME[name];
        return player;
      }),
    );
  }
  bank = loaded;
  return () => {
    if (bank === loaded) bank = null;
    for (const players of loaded.values()) for (const player of players) player.remove();
  };
}

export function setSfxMuted(value: boolean): void {
  muted = value;
  if (value) for (const players of bank?.values() ?? []) for (const player of players) player.pause();
}

export function playSfx(name: Sfx): void {
  const players = bank?.get(name);
  if (!players || muted) return;
  const i = (turn.get(name) ?? 0) % players.length;
  turn.set(name, i + 1);
  void players[i].seekTo(0);
  players[i].play();
}

export function stopSfx(name: Sfx): void {
  for (const player of bank?.get(name) ?? []) player.pause();
}
