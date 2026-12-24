import { buildNavigationUrl } from '../maps';

describe('buildNavigationUrl', () => {
  it('passes only a destination to Google Maps', () => {
    const url = buildNavigationUrl({ lat: 50.08, lng: 14.42 }, 'google');
    expect(url).toBe('https://www.google.com/maps/dir/?api=1&destination=50.08%2C14.42&travelmode=walking');
    expect(url).not.toContain('origin');
  });

  it('uses longitude-latitude order for Mapy.com routing', () => {
    const url = buildNavigationUrl({ lat: 50.08, lng: 14.42 }, 'mapy');
    expect(url).toContain('https://mapy.com/fnc/v1/route?');
    expect(url).toContain('end=14.42%2C50.08');
    expect(url).toContain('routeType=foot_fast');
    expect(url).not.toContain('start=');
  });
});
