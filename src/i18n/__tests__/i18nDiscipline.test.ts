/**
 * Source-level guard: UI code reads copy through `t` from '@/i18n' and formats
 * dates and numbers with `intlLocale`, so English keeps working as screens
 * change. Tests and the i18n folder itself are exempt.
 */
import fs from 'node:fs';
import path from 'node:path';
import ts from 'typescript';

const COPY_PROPS = new Set(['placeholder', 'title', 'label', 'accessibilityLabel', 'accessibilityHint', 'subtitle', 'body', 'message']);

const ROOT = path.join(__dirname, '..', '..', '..');
const SCAN_DIRS = ['app', 'src'];
const SKIP = [/__tests__/, /__mocks__/, /__diag__/, /\/src\/i18n\//, /\.d\.ts$/];

/** Files that must keep a fixed Czech collation on purpose (identity keys). */
const FIXED_LOCALE_ALLOWLIST = new Set([
  'src/data/pubIdentity.ts',
  'src/stores/partyGroupsStore.ts',
  'src/map/mapModel.ts',
  'src/friends/AddFriendTools.tsx',
]);

function walk(dir: string, out: string[] = []): string[] {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) walk(full, out);
    else if (/\.(ts|tsx)$/.test(entry.name)) out.push(full);
  }
  return out;
}

const files = SCAN_DIRS.flatMap((d) => walk(path.join(ROOT, d)))
  .map((f) => path.relative(ROOT, f))
  .filter((f) => !SKIP.some((re) => re.test(`/${f}`)));

describe('i18n discipline', () => {
  it('never imports the Czech strings object directly', () => {
    const offenders = files.filter((f) =>
      /from ['"]@\/i18n\/(cs|en|plural|enHelpers)['"]/.test(fs.readFileSync(path.join(ROOT, f), 'utf8')),
    );
    expect(offenders).toEqual([]);
  });

  it('never hardcodes the cs-CZ Intl locale', () => {
    const offenders = files.filter(
      (f) => !FIXED_LOCALE_ALLOWLIST.has(f) && /['"]cs-CZ['"]/.test(fs.readFileSync(path.join(ROOT, f), 'utf8')),
    );
    expect(offenders).toEqual([]);
  });

  it('never hardcodes copy in JSX', () => {
    const offenders: string[] = [];
    for (const file of files.filter((f) => f.endsWith('.tsx'))) {
      const source = ts.createSourceFile(file, fs.readFileSync(path.join(ROOT, file), 'utf8'), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
      const literal = (node: ts.Node | undefined) => {
        const value = node && ts.isJsxExpression(node) ? node.expression : node;
        return value && (ts.isStringLiteral(value) || ts.isNoSubstitutionTemplateLiteral(value)) ? value.text : '';
      };
      const visit = (node: ts.Node) => {
        const text = ts.isJsxText(node)
          ? node.text
          : ts.isJsxExpression(node) && (ts.isJsxElement(node.parent) || ts.isJsxFragment(node.parent))
            ? literal(node)
            : ts.isJsxAttribute(node) && COPY_PROPS.has(node.name.getText())
              ? literal(node.initializer)
              : '';
        if (/\p{L}/u.test(text) && !/^\s*[IVXLCDM]+\s*$/.test(text)) offenders.push(`${file}:${source.getLineAndCharacterOfPosition(node.getStart()).line + 1} ${text.trim()}`);
        ts.forEachChild(node, visit);
      };
      visit(source);
    }
    expect(offenders).toEqual([]);
  });
});
