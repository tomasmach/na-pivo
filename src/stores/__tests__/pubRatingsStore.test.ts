import AsyncStorage from '@react-native-async-storage/async-storage';

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);

import {
  usePubRatingsStore,
  selectPubRating,
  migratePubRatings,
} from '../pubRatingsStore';

/** Local non-reactive read for assertions (mirrors the store snapshot). */
const getPubRating = (pubKey: string) => usePubRatingsStore.getState().ratings[pubKey];

const PUB = 'aaaaaaaa';
const OTHER = 'bbbbbbbb';

beforeEach(() => {
  (AsyncStorage as unknown as { __INTERNAL_MOCK_STORAGE__: Record<string, unknown> }).__INTERNAL_MOCK_STORAGE__ = {};
  usePubRatingsStore.setState({ ratings: {} });
});

describe('setRating — verdict', () => {
  it('stores a like verdict', () => {
    usePubRatingsStore.getState().setRating(PUB, { verdict: 'like' });
    const rating = getPubRating(PUB);
    expect(rating?.verdict).toBe('like');
    expect(rating?.updatedAt).toBeTruthy();
  });

  it('changes the verdict in place', () => {
    usePubRatingsStore.getState().setRating(PUB, { verdict: 'like' });
    usePubRatingsStore.getState().setRating(PUB, { verdict: 'dislike' });
    expect(getPubRating(PUB)?.verdict).toBe('dislike');
  });

  it('clears the rating entirely when the verdict is cleared and no note remains', () => {
    usePubRatingsStore.getState().setRating(PUB, { verdict: 'like' });
    usePubRatingsStore.getState().setRating(PUB, { verdict: undefined });
    expect(getPubRating(PUB)).toBeUndefined();
  });
});

describe('setRating — tag', () => {
  it('stores a quick tag without a verdict', () => {
    usePubRatingsStore.getState().setRating(PUB, { tag: 'Sem se vrátit' });
    const rating = getPubRating(PUB);
    expect(rating?.tag).toBe('Sem se vrátit');
    expect(rating?.verdict).toBeUndefined();
  });

  it('keeps the verdict when only the tag changes', () => {
    usePubRatingsStore.getState().setRating(PUB, { verdict: 'like' });
    usePubRatingsStore.getState().setRating(PUB, { tag: 'Dobrý tankový' });
    const rating = getPubRating(PUB);
    expect(rating?.verdict).toBe('like');
    expect(rating?.tag).toBe('Dobrý tankový');
  });

  it('removes only the tag but keeps the rating when a verdict remains', () => {
    usePubRatingsStore.getState().setRating(PUB, { verdict: 'like', tag: 'Nic moc' });
    usePubRatingsStore.getState().setRating(PUB, { tag: undefined });
    const rating = getPubRating(PUB);
    expect(rating?.verdict).toBe('like');
    expect(rating?.tag).toBeUndefined();
  });

  it('drops the entry when the last tag is removed and there is no verdict', () => {
    usePubRatingsStore.getState().setRating(PUB, { tag: 'Nic moc' });
    usePubRatingsStore.getState().setRating(PUB, { tag: undefined });
    expect(getPubRating(PUB)).toBeUndefined();
  });
});

describe('setRating — free-text note', () => {
  it('stores a free-text note alongside a verdict and tag', () => {
    usePubRatingsStore
      .getState()
      .setRating(PUB, { verdict: 'like', tag: 'Sem se vrátit', note: 'Skvělý výčep' });
    const rating = getPubRating(PUB);
    expect(rating?.verdict).toBe('like');
    expect(rating?.tag).toBe('Sem se vrátit');
    expect(rating?.note).toBe('Skvělý výčep');
  });

  it('trims surrounding whitespace from the note', () => {
    usePubRatingsStore.getState().setRating(PUB, { note: '  draho ale dobrý  ' });
    expect(getPubRating(PUB)?.note).toBe('draho ale dobrý');
  });

  it('clears a blank note and drops the entry when nothing else remains', () => {
    usePubRatingsStore.getState().setRating(PUB, { note: 'něco' });
    usePubRatingsStore.getState().setRating(PUB, { note: '   ' });
    expect(getPubRating(PUB)).toBeUndefined();
  });

  it('keeps the rating when the note is blanked but a verdict remains', () => {
    usePubRatingsStore.getState().setRating(PUB, { verdict: 'dislike', note: 'fuj' });
    usePubRatingsStore.getState().setRating(PUB, { note: '' });
    const rating = getPubRating(PUB);
    expect(rating?.verdict).toBe('dislike');
    expect(rating?.note).toBeUndefined();
  });
});

describe('migratePubRatings', () => {
  it('moves a legacy preset note into the tag field', () => {
    const migrated = migratePubRatings(
      { ratings: { [PUB]: { verdict: 'like', note: 'Sem se vrátit', updatedAt: 't' } } },
      0,
    );
    expect(migrated.ratings[PUB]).toEqual({
      verdict: 'like',
      tag: 'Sem se vrátit',
      updatedAt: 't',
    });
  });

  it('keeps a non-preset legacy note as a free-text note', () => {
    const migrated = migratePubRatings(
      { ratings: { [PUB]: { note: 'vlastní text', updatedAt: 't' } } },
      0,
    );
    expect(migrated.ratings[PUB]).toEqual({ note: 'vlastní text', updatedAt: 't' });
  });

  it('drops legacy entries that carry no signal', () => {
    const migrated = migratePubRatings(
      { ratings: { [PUB]: { updatedAt: 't' }, [OTHER]: { verdict: 'dislike', updatedAt: 't' } } },
      0,
    );
    expect(migrated.ratings[PUB]).toBeUndefined();
    expect(migrated.ratings[OTHER]?.verdict).toBe('dislike');
  });

  it('keeps a v1 rating as it was', () => {
    const v1 = { ratings: { [PUB]: { verdict: 'like', tag: 'Nic moc', note: 'n', updatedAt: 't' } } };
    expect(migratePubRatings(v1, 1).ratings).toEqual(v1.ratings);
  });

  it('drops what a released app kept of a stars-only rating, so the next pull restores it', () => {
    const migrated = migratePubRatings({ ratings: { [PUB]: { updatedAt: 't' } } }, 1);
    expect(migrated.ratings).toEqual({});
  });

  it('cleans malformed stars and tags from storage', () => {
    const migrated = migratePubRatings(
      { ratings: { [PUB]: { stars: 9, tags: 'noisy', note: 'n', updatedAt: 't' }, [OTHER]: { stars: 4, tags: ['noisy', 'bogus'], updatedAt: 't' } } },
      1,
    );
    expect(migrated.ratings[PUB]).toEqual({ note: 'n', updatedAt: 't' });
    expect(migrated.ratings[OTHER]).toEqual({ stars: 4, tags: ['noisy'], updatedAt: 't' });
  });

  it('tolerates missing or malformed input', () => {
    expect(migratePubRatings(undefined, 0).ratings).toEqual({});
    expect(migratePubRatings({ ratings: { [PUB]: null } }, 0).ratings).toEqual({});
  });
});

describe('clearRating + isolation', () => {
  it('removes a rating', () => {
    usePubRatingsStore.getState().setRating(PUB, { verdict: 'like' });
    usePubRatingsStore.getState().clearRating(PUB);
    expect(getPubRating(PUB)).toBeUndefined();
  });

  it('does not touch other pubs', () => {
    usePubRatingsStore.getState().setRating(PUB, { verdict: 'like' });
    usePubRatingsStore.getState().setRating(OTHER, { verdict: 'dislike' });
    usePubRatingsStore.getState().clearRating(PUB);
    expect(getPubRating(PUB)).toBeUndefined();
    expect(getPubRating(OTHER)?.verdict).toBe('dislike');
  });
});

describe('hydrateRatings — last-write-wins merge', () => {
  it('adds a server rating the local store does not have', () => {
    usePubRatingsStore.getState().hydrateRatings([
      { pubKey: PUB, rating: { verdict: 'like', updatedAt: '2026-06-14T10:00:00.000Z' } },
    ]);
    expect(getPubRating(PUB)?.verdict).toBe('like');
  });

  it('overwrites a local rating only when the server copy is strictly newer', () => {
    usePubRatingsStore.getState().setRating(PUB, { verdict: 'like' });
    // Force a known-old local timestamp.
    usePubRatingsStore.setState({
      ratings: { [PUB]: { verdict: 'like', updatedAt: '2026-06-14T10:00:00.000Z' } },
    });
    usePubRatingsStore.getState().hydrateRatings([
      { pubKey: PUB, rating: { verdict: 'dislike', updatedAt: '2026-06-14T12:00:00.000Z' } },
    ]);
    expect(getPubRating(PUB)?.verdict).toBe('dislike');
  });

  it('keeps the local rating when it is newer than the server copy', () => {
    usePubRatingsStore.setState({
      ratings: { [PUB]: { verdict: 'like', updatedAt: '2026-06-14T12:00:00.000Z' } },
    });
    usePubRatingsStore.getState().hydrateRatings([
      { pubKey: PUB, rating: { verdict: 'dislike', updatedAt: '2026-06-14T10:00:00.000Z' } },
    ]);
    expect(getPubRating(PUB)?.verdict).toBe('like');
  });

  it('takes the server copy on a tie in time, since the server accepted that write last', () => {
    const stamp = '2026-06-14T12:00:00.000Z';
    usePubRatingsStore.setState({ ratings: { [PUB]: { verdict: 'like', updatedAt: stamp } } });
    usePubRatingsStore.getState().hydrateRatings([
      { pubKey: PUB, rating: { verdict: 'dislike', updatedAt: stamp } },
    ]);
    expect(getPubRating(PUB)?.verdict).toBe('dislike');
  });

  it('does not rewrite the store for an identical copy', () => {
    const stamp = '2026-06-14T12:00:00.000Z';
    usePubRatingsStore.setState({ ratings: { [PUB]: { stars: 4, tags: ['noisy'], updatedAt: stamp } } });
    const before = usePubRatingsStore.getState().ratings;
    usePubRatingsStore.getState().hydrateRatings([{ pubKey: PUB, rating: { stars: 4, tags: ['noisy'], updatedAt: stamp } }]);
    expect(usePubRatingsStore.getState().ratings).toBe(before);
  });

  it('leaves local-only ratings untouched', () => {
    usePubRatingsStore.getState().setRating(OTHER, { verdict: 'dislike' });
    usePubRatingsStore.getState().hydrateRatings([
      { pubKey: PUB, rating: { verdict: 'like', updatedAt: '2026-06-14T10:00:00.000Z' } },
    ]);
    expect(getPubRating(OTHER)?.verdict).toBe('dislike');
    expect(getPubRating(PUB)?.verdict).toBe('like');
  });
});

describe('selectPubRating', () => {
  it('reads a rating from a state snapshot', () => {
    usePubRatingsStore.getState().setRating(PUB, { verdict: 'like' });
    const value = selectPubRating(PUB)(usePubRatingsStore.getState());
    expect(value?.verdict).toBe('like');
    expect(selectPubRating(OTHER)(usePubRatingsStore.getState())).toBeUndefined();
  });
});

describe('pubRatingsStorageSettled', () => {
  it('settles when stored ratings cannot be read, so a pull is not stuck', async () => {
    await jest.isolateModulesAsync(async () => {
      const storage = require('@react-native-async-storage/async-storage');
      jest.spyOn(storage, 'getItem').mockRejectedValueOnce(new Error('broken storage'));
      const { pubRatingsStorageSettled } = require('@/stores/pubRatingsStore');
      await expect(pubRatingsStorageSettled()).resolves.toBeUndefined();
    });
  });
});
