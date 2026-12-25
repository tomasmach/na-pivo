import { haversineMeters } from '../distance';

describe('haversineMeters', () => {
  it('Prague city center → Karlštejn is approximately 23 km (within 1 km)', () => {
    // Prague: 50.0755, 14.4378
    // Karlštejn: 49.9394, 14.1871
    const dist = haversineMeters(
      { lat: 50.0755, lng: 14.4378 },
      { lat: 49.9394, lng: 14.1871 },
    );
    const km = dist / 1000;
    expect(km).toBeGreaterThan(22);
    expect(km).toBeLessThan(25);
  });

  it('same point → 0', () => {
    expect(haversineMeters({ lat: 50, lng: 14 }, { lat: 50, lng: 14 })).toBeCloseTo(0, 0);
  });
});
