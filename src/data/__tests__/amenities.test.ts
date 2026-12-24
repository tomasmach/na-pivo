import {
  AMENITIES,
  CURRENT_TAXONOMY_VERSION,
  isKnownAmenityKey,
  type AmenityKey,
} from '../amenities';

/** Source of truth cross-check — must match the backend seed (spec §2 table). */
const EXPECTED: { key: AmenityKey; group: string; icon: string; order: number }[] = [
  { key: 'payment_card', group: 'payment', icon: 'CreditCardIcon', order: 10 },
  { key: 'seating_garden', group: 'seating', icon: 'TreePineIcon', order: 30 },
  { key: 'practical_vape_friendly', group: 'practical', icon: 'WindIcon', order: 35 },
  { key: 'seating_barrier_free', group: 'seating', icon: 'AccessibilityIcon', order: 40 },
  { key: 'game_darts', group: 'games', icon: 'TargetIcon', order: 60 },
  { key: 'game_billiards', group: 'games', icon: 'CircleDotIcon', order: 70 },
  { key: 'game_foosball', group: 'games', icon: 'SoccerBallIcon', order: 80 },
  { key: 'game_jukebox', group: 'games', icon: 'RadioIcon', order: 90 },
  { key: 'atmosphere_live_music', group: 'atmosphere', icon: 'MicIcon', order: 100 },
  { key: 'atmosphere_sports_tv', group: 'atmosphere', icon: 'TvIcon', order: 110 },
  { key: 'practical_wifi', group: 'practical', icon: 'WifiIcon', order: 140 },
  { key: 'practical_parking', group: 'practical', icon: 'SquareParkingIcon', order: 150 },
];

describe('amenity catalogue integrity', () => {
  it('matches the canonical key/group/icon/order table from the spec', () => {
    expect(AMENITIES.map((a) => ({ key: a.key, group: a.group, icon: a.icon, order: a.order }))).toEqual(
      EXPECTED,
    );
  });

  it('uses the locked group asymmetry (game_ prefix → games group)', () => {
    for (const a of AMENITIES) {
      const prefix = a.key.split('_')[0];
      const expectedGroup = prefix === 'game' ? 'games' : prefix;
      expect(a.group).toBe(expectedGroup);
    }
  });

  it('has a non-empty cs label for every active amenity', () => {
    for (const a of AMENITIES) {
      expect(a.label.length).toBeGreaterThan(0);
    }
  });

  it('pins the taxonomy version to 1', () => {
    expect(CURRENT_TAXONOMY_VERSION).toBe(1);
  });
});

describe('isKnownAmenityKey', () => {
  it('accepts every active key', () => {
    for (const a of AMENITIES) {
      expect(isKnownAmenityKey(a.key)).toBe(true);
    }
  });

  it('rejects unknown / reserved keys and non-strings', () => {
    expect(isKnownAmenityKey('totally_made_up')).toBe(false);
    expect(isKnownAmenityKey('practical_tank_beer')).toBe(false);
    expect(isKnownAmenityKey(42)).toBe(false);
    expect(isKnownAmenityKey(undefined)).toBe(false);
  });
});
