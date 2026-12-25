import { geohash8 } from '@/data/geohash';
import type { FriendPubActivity } from '@/data/friendsClient';
import type { Pub } from '@/data/pubs';
import type { WireVisit } from '@/data/visitsClient';
import type { TallySession } from '@/stores/tallyStore';
import { buildLivePubs, buildVisitedCities, buildVisitedPubs, pubOpeningVerdictAt, withVisitedMarks } from '../mapModel';

const PRAGUE = { lat: 50.0876, lng: 14.4214 };
const BRNO = { lat: 49.1951, lng: 16.6068 };

function visit(over: Partial<WireVisit> = {}): WireVisit {
  return {
    client_id: 'visit-1',
    cache_key: geohash8(PRAGUE.lat, PRAGUE.lng),
    name: 'U Zlatého tygra',
    ...PRAGUE,
    city: 'Praha',
    external_id: null,
    started_at: '2026-06-10T18:00:00.000Z',
    ended_at: '2026-06-10T21:00:00.000Z',
    updated_at: '2026-06-10T21:00:00.000Z',
    ...over,
  };
}

function session(over: Partial<TallySession> = {}): TallySession {
  return {
    clientId: 'local-1',
    pubKey: geohash8(BRNO.lat, BRNO.lng),
    pubName: 'U Třech čertů',
    pubCity: 'Brno',
    startedAt: '2026-07-01T18:00:00.000Z',
    drinks: [{ id: 'beer-1', beerName: 'Ležák', priceCzk: 58, at: '2026-07-01T19:00:00.000Z' }],
    ...over,
  };
}

function activity(over: Partial<FriendPubActivity> = {}): FriendPubActivity {
  const now = Date.now();
  return {
    id: 'activity-1',
    account: {
      id: 'friend-1',
      nickname: 'pepa',
      displayName: 'Pepa',
      avatarUrl: null,
      isPublic: true,
    },
    cacheKey: geohash8(PRAGUE.lat, PRAGUE.lng),
    name: 'Lokál',
    city: 'Praha',
    externalId: '',
    message: '',
    startedAt: new Date(now - 60_000).toISOString(),
    expiresAt: new Date(now + 60_000).toISOString(),
    active: true,
    createdAt: new Date(now - 60_000).toISOString(),
    updatedAt: new Date(now - 60_000).toISOString(),
    responses: { going: 0, maybe: 0, cant: 0, goingProfiles: [] },
    myResponse: null,
    kind: 'live',
    scheduledFor: null,
    reactions: { cheers: 0 },
    myReaction: null,
    ...over,
  };
}

describe('pivní mapový model', () => {
  it('považuje otevíračku za známou jen po úspěšném dohledání', () => {
    const verdict = pubOpeningVerdictAt(new Date());
    const closed = { id: 'closed', name: 'Zavřeno', ...PRAGUE, isOpenNow: false };
    expect(verdict(closed)).toBeNull();
    expect(verdict({ ...closed, hoursStatus: 'ok' })).toBe(false);
  });

  it('večer počítá otevřeno z hodin uložených ráno, jinak věří uloženému stavu', () => {
    const offset = jest.spyOn(Date.prototype, 'getTimezoneOffset').mockReturnValue(-60);
    const evening = new Date(2026, 11, 23, 19);
    const savedAtTen = (openingHours: string, isOpenNow: boolean): Pub => ({
      id: openingHours,
      name: 'U Tygra',
      ...PRAGUE,
      openingHours,
      isOpenNow,
      hoursStatus: 'ok',
    });
    const opensAtFour = savedAtTen('Mo-Su 16:00-23:00', false);
    const closesAtTwo = savedAtTen('Mo-Su 08:00-14:00', true);
    const verdict = pubOpeningVerdictAt(evening);
    expect(verdict(opensAtFour)).toBe(true);
    expect(verdict(closesAtTwo)).toBe(false);
    expect(verdict(savedAtTen('Mo-Su 08:00-14:00; PH off', true))).toBe(true);
    expect(verdict({ ...opensAtFour, isOpenNow: null })).toBeNull();

    offset.mockReturnValue(300);
    const abroad = pubOpeningVerdictAt(evening);
    expect(abroad(opensAtFour)).toBe(false);
    expect(abroad(closesAtTwo)).toBe(true);
    offset.mockRestore();
  });

  it('sloučí serverové a lokální návštěvy bez zdvojení stejného client id', () => {
    const remote = visit({ client_id: 'same' });
    const local = session({
      clientId: 'same',
      pubKey: remote.cache_key,
      pubName: remote.name,
      pubCity: remote.city ?? undefined,
    });
    const result = buildVisitedPubs([remote], [local], []);
    expect(result).toHaveLength(1);
    expect(result[0].visitCount).toBe(1);
  });

  it('zachová lokální nesynchronizovanou návštěvu a město', () => {
    const result = buildVisitedPubs([], [session()], []);
    expect(result[0]).toEqual(
      expect.objectContaining({ name: 'U Třech čertů', city: 'Brno', visitCount: 1 }),
    );
  });

  it('upřednostní novější lokální visit a počítá skutečně nejpozdější drink', () => {
    const key = geohash8(BRNO.lat, BRNO.lng);
    const result = buildVisitedPubs(
      [
        visit({
          client_id: 'same',
          cache_key: key,
          lat: BRNO.lat,
          lng: BRNO.lng,
          name: 'Starý název',
          city: null,
          updated_at: '2026-07-01T18:30:00.000Z',
        }),
      ],
      [
        session({
          clientId: 'same',
          drinks: [
            { id: 'late', beerName: 'Ležák', priceCzk: 58, at: '2026-07-01T21:00:00.000Z' },
            { id: 'backdate', beerName: 'Ležák', priceCzk: 58, at: '2026-07-01T17:00:00.000Z' },
          ],
        }),
      ],
      [],
    );
    expect(result[0]).toEqual(
      expect.objectContaining({
        name: 'U Třech čertů',
        city: 'Brno',
        lastVisitedAt: '2026-07-01T21:00:00.000Z',
      }),
    );
  });

  it('agreguje pivní stopu města přes více hospod a večerů', () => {
    const visited = buildVisitedPubs(
      [
        visit({ client_id: 'p1' }),
        visit({ client_id: 'p2', started_at: '2026-06-11T18:00:00.000Z' }),
        visit({
          client_id: 'b1',
          cache_key: geohash8(BRNO.lat, BRNO.lng),
          name: 'U Třech čertů',
          lat: BRNO.lat,
          lng: BRNO.lng,
          city: 'Brno',
        }),
      ],
      [],
      [],
    );
    const cities = buildVisitedCities(visited);
    expect(cities.find((city) => city.name === 'Praha')).toEqual(
      expect.objectContaining({ visitCount: 2, pubCount: 1 }),
    );
    expect(cities.find((city) => city.name === 'Brno')).toEqual(
      expect.objectContaining({ visitCount: 1, pubCount: 1 }),
    );
  });

  it('přidá odškrtnuté hospody bez večerů a nepřebije ty z deníčku', () => {
    const updatedAt = '2026-09-01T10:00:00.000Z';
    const pragueKey = geohash8(PRAGUE.lat, PRAGUE.lng);
    const brnoKey = geohash8(BRNO.lat, BRNO.lng);
    const visited = withVisitedMarks(
      buildVisitedPubs([visit()], [], []),
      {
        [pragueKey]: { name: 'U Zlatého tygra', ...PRAGUE, city: 'Praha', updatedAt },
        [brnoKey]: { name: 'U Třech čertů', ...BRNO, city: 'Brno', updatedAt },
      },
      [],
    );
    expect(visited.map(({ name, visitCount, lastVisitedAt }) => [name, visitCount, lastVisitedAt])).toEqual([
      ['U Zlatého tygra', 1, '2026-06-10T21:00:00.000Z'],
      ['U Třech čertů', 0, null],
    ]);
    expect(buildVisitedCities(visited).map(({ name, pubCount }) => [name, pubCount])).toEqual([
      ['Praha', 1],
      ['Brno', 1],
    ]);
  });

  it('hospodu bez města ukáže v Mých stopách pod jejím jménem', () => {
    const key = geohash8(BRNO.lat, BRNO.lng);
    const visited = withVisitedMarks([], { [key]: { name: 'Na Samotě', ...BRNO, updatedAt: '2026-09-01T10:00:00.000Z' } }, []);
    expect(buildVisitedCities(visited)).toEqual([expect.objectContaining({ name: 'Na Samotě', pubCount: 1 })]);
  });

  it('live pin ukáže jen aktivní, neexpirované ohlášení a seskupí partu v hospodě', () => {
    const now = Date.now();
    const result = buildLivePubs(
      [
        activity({ id: 'a' }),
        activity({ id: 'b', account: { ...activity().account, id: 'friend-2' } }),
        activity({ id: 'expired', expiresAt: new Date(now - 1).toISOString() }),
        activity({ id: 'plan', kind: 'plan' }),
      ],
      now,
    );
    expect(result).toHaveLength(1);
    expect(result[0].activities).toHaveLength(2);
  });
});
