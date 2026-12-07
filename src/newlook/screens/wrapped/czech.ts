const CONSONANT_FEMININE = new Set(['dagmar', 'ester', 'karin', 'miriam', 'ingrid', 'ruth', 'rút', 'carmen', 'nikol', 'kim', 'ivet', 'elizabet', 'mariam', 'sharon']);
const LETTERS = /^\p{Lu}\p{Ll}+$/u;

/**
 * Glues one-letter words (u, v, s, a…) to the word after them, as Czech
 * typesetting asks, so a line never ends with one.
 */
export function keepShortWords(text: string): string {
  return text.replace(/(^|\s)(\p{L})\s+/gu, '$1$2\u00A0');
}

/**
 * The first name in the instrumental case ("Honza" → "Honzou"), or null when the
 * form cannot be made reliably. Declines only plain capitalised first names whose
 * ending has one safe rule; vowel-dropping endings (Marek, Pavel) are left alone.
 */
export function czechInstrumental(name: string): string | null {
  const first = name.trim().split(/\s+/)[0] ?? '';
  if (first.length < 2 || !LETTERS.test(first)) return null;
  const lower = first.toLowerCase();
  if (lower.endsWith('ie')) return `${first.slice(0, -1)}í`;
  if (lower.endsWith('a')) return `${first.slice(0, -1)}ou`;
  if (lower.endsWith('í')) return `${first}m`;
  if (/(ek|el|ec|[aeiouyáéěíóúůý])$/.test(lower) || CONSONANT_FEMININE.has(lower)) return null;
  return `${first}em`;
}
