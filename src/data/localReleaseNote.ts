/**
 * Release notes that ship inside the app instead of coming from the backend,
 * so they reach people who update even offline. The new look opens the bundled
 * note as its own screen, and "O appce" lists the same items.
 * releaseStore still owns who sees them: fresh installs record the baseline
 * silently, and an existing install sees each note only after its version
 * changes.
 */

import { t } from '@/i18n';

import type { ReleaseNote } from './releaseNotesClient';

export const BUNDLED_NOTE_VERSION = '2.5.3';

export function localReleaseNote(version: string): ReleaseNote | null {
  if (version !== BUNDLED_NOTE_VERSION) return null;
  const { title, items } = t.nv.profil.news;
  return { version, title, items: items.map((item) => ({ icon: '', text: `${item.title}: ${item.text}` })) };
}
