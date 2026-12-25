/**
 * "Zmapuj hospodu" amenity catalogue — the client-bundled, authoritative source
 * for RENDERING the community pub-fact taxonomy (labels, chips, glyphs, sections,
 * order). It ships in the app so the sheet works offline / with the backend
 * dormant. The backend serves the same set via GET /v1/pub-amenities/kinds as a
 * forward-compat overlay; the client only renders amenities it has a bundled def
 * + glyph for and passes unknown keys through untouched on any round-trip.
 *
 * `amenity_key` is a stable, group-prefixed, lowercase snake_case slug. The five
 * group prefixes are exactly `payment_`, `seating_`, `game_`, `atmosphere_`,
 * `practical_`. NEVER renamed, NEVER reused — it is the wire value, the store key
 * and the future map-filter key. New amenities are appended (additive); deprecated
 * ones are deactivated (is_active=false), never repurposed.
 *
 * Note the deliberate, locked asymmetry: the prefix is `game_` (singular) but the
 * group value is `games` (plural). The catalogue keys / groups / icons / order MUST
 * match the backend seed exactly.
 */

import { t } from '@/i18n';

/**
 * Stable, group-prefixed wire slug. NEVER rename — persisted, sent over the wire,
 * future map-filter key. Add only.
 *
 * The 12 active keys.
 */
export type AmenityKey =
  | 'payment_card'
  | 'seating_garden'
  | 'seating_barrier_free'
  | 'game_darts'
  | 'game_billiards'
  | 'game_foosball'
  | 'game_jukebox'
  | 'atmosphere_live_music'
  | 'atmosphere_sports_tv'
  | 'practical_wifi'
  | 'practical_parking'
  | 'practical_vape_friendly';

/** The five amenity groups, in sheet + GET /kinds display order. */
export type AmenityGroup = 'payment' | 'seating' | 'games' | 'atmosphere' | 'practical';

/** One amenity definition. Mirrors the canonical taxonomy table (spec §2). */
export interface AmenityDef {
  /** Stable wire slug; also the local store key + future map-filter key. */
  key: AmenityKey;
  /** Group value — note the locked asymmetry: prefix `game_` maps to group `games`. */
  group: AmenityGroup;
  /** Full localized label (e.g. "Platba kartou"). */
  label: string;
  /** Icon name, matching the backend seed. */
  icon: string;
  /** Planned map-filter facet (design signal only; the filter is future). */
  mapFilterable: boolean;
  /** Integer render rank (lower first). */
  order: number;
}

/**
 * The 12 ACTIVE amenities, ordered and grouped by section. The order values match
 * the backend seed (10, 30, ... 150). Section order: payment, seating, games,
 * atmosphere, practical.
 */
export const AMENITIES: readonly AmenityDef[] = [
  // — payment —
  { key: 'payment_card', group: 'payment', label: t.mapPub.amenities.payment_card.label, icon: 'CreditCardIcon', mapFilterable: true, order: 10 },
  // — seating —
  { key: 'seating_garden', group: 'seating', label: t.mapPub.amenities.seating_garden.label, icon: 'TreePineIcon', mapFilterable: true, order: 30 },
  { key: 'practical_vape_friendly', group: 'practical', label: t.mapPub.amenities.practical_vape_friendly.label, icon: 'WindIcon', mapFilterable: true, order: 35 },
  { key: 'seating_barrier_free', group: 'seating', label: t.mapPub.amenities.seating_barrier_free.label, icon: 'AccessibilityIcon', mapFilterable: true, order: 40 },
  // — games —
  { key: 'game_darts', group: 'games', label: t.mapPub.amenities.game_darts.label, icon: 'TargetIcon', mapFilterable: true, order: 60 },
  { key: 'game_billiards', group: 'games', label: t.mapPub.amenities.game_billiards.label, icon: 'CircleDotIcon', mapFilterable: true, order: 70 },
  { key: 'game_foosball', group: 'games', label: t.mapPub.amenities.game_foosball.label, icon: 'SoccerBallIcon', mapFilterable: true, order: 80 },
  { key: 'game_jukebox', group: 'games', label: t.mapPub.amenities.game_jukebox.label, icon: 'RadioIcon', mapFilterable: false, order: 90 },
  // — atmosphere —
  { key: 'atmosphere_live_music', group: 'atmosphere', label: t.mapPub.amenities.atmosphere_live_music.label, icon: 'MicIcon', mapFilterable: false, order: 100 },
  { key: 'atmosphere_sports_tv', group: 'atmosphere', label: t.mapPub.amenities.atmosphere_sports_tv.label, icon: 'TvIcon', mapFilterable: true, order: 110 },
  // — practical —
  { key: 'practical_wifi', group: 'practical', label: t.mapPub.amenities.practical_wifi.label, icon: 'WifiIcon', mapFilterable: true, order: 140 },
  { key: 'practical_parking', group: 'practical', label: t.mapPub.amenities.practical_parking.label, icon: 'SquareParkingIcon', mapFilterable: true, order: 150 },
];

/**
 * Bundled taxonomy version, sent as `taxonomy_version` metadata so votes record
 * which taxonomy they were captured against. It is NEVER a validation gate — the
 * backend must 2xx an unknown/future version.
 */
export const CURRENT_TAXONOMY_VERSION = 1;

/** All known active amenity keys, for the type guard below. */
const AMENITY_KEY_SET = new Set<string>(AMENITIES.map((a) => a.key));

/**
 * True when `v` is a known ACTIVE amenity key. Used to drop unknown keys from the
 * wire / persisted state (forward-compat: a newer backend key this build lacks),
 * and to narrow `string` to `AmenityKey`.
 */
export function isKnownAmenityKey(v: unknown): v is AmenityKey {
  return typeof v === 'string' && AMENITY_KEY_SET.has(v);
}
