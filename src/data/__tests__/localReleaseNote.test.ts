import { localReleaseNote } from '../localReleaseNote';

describe('bundled release notes', () => {
  it('bundles the 2.5.0 redesign letter', () => {
    expect(localReleaseNote('2.5.0')).toMatchObject({ version: '2.5.0', pager: true });
  });

  it('leaves other versions to the backend', () => {
    expect(localReleaseNote('2.2.2')).toBeNull();
  });
});
