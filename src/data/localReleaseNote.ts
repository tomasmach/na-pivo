/**
 * Release notes that ship inside the app instead of coming from the backend,
 * so they reach people who update even offline. 2.5.0 carries the author's
 * letter about the redesign, which the new look opens as its own screen.
 * releaseStore still owns who sees them: fresh installs record the baseline
 * silently, and an existing install sees each note only after its version
 * changes.
 */

import type { ReleaseNote } from './releaseNotesClient';

export const REDESIGN_LETTER_VERSION = '2.5.0';

export function localReleaseNote(version: string): ReleaseNote | null {
  if (version === REDESIGN_LETTER_VERSION) {
    return { version, title: '', items: [], pager: true };
  }
  return null;
}
