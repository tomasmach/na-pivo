import { localReleaseNote } from '../localReleaseNote';

describe('bundled release notes', () => {
  it('bundles the 2.5.3 news', () => {
    const note = localReleaseNote('2.5.3');
    expect(note?.version).toBe('2.5.3');
    expect(note?.items.length).toBeGreaterThan(0);
  });

  it('leaves other versions to the backend', () => {
    expect(localReleaseNote('2.2.2')).toBeNull();
  });
});
