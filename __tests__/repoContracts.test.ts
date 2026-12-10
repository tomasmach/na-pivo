import fs from 'node:fs';
import path from 'node:path';

const ROOT = path.join(__dirname, '..');
const read = (file: string) => fs.readFileSync(path.join(ROOT, file), 'utf8');

function routeFiles(dir: string): string[] {
  return fs.readdirSync(path.join(ROOT, dir), { withFileTypes: true }).flatMap((entry) => {
    const file = path.join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === '__tests__' ? [] : routeFiles(file);
    return /\.tsx?$/.test(entry.name) ? [file] : [];
  });
}

describe('repo contracts', () => {
  it('ships the same app version from package.json and app.config.ts', () => {
    const configVersion = /^\s*version: '([^']+)'/m.exec(read('app.config.ts'))?.[1];
    expect(configVersion).toBe(JSON.parse(read('package.json')).version);
  });

  it('explains in a header comment why an E2E test is blocked or legacy-ui', () => {
    const unexplained = fs.readdirSync(path.join(ROOT, 'e2e/tests'), { recursive: true, encoding: 'utf8' })
      .filter((file) => file.endsWith('.yaml'))
      .map((file) => path.join('e2e/tests', file))
      .filter((file) => {
        const header = read(file).split(/^---$/m)[0];
        return /^tags:.*\b(blocked|legacy-ui)\b/m.test(header) && !/^#/m.test(header);
      });
    expect(unexplained).toEqual([]);
  });

  it('keeps routes in app/ as thin wrappers around screens in src/', () => {
    const fat = routeFiles('app')
      .filter((file) => !/(^|\/)(_layout|\+native-intent)\.tsx$/.test(file))
      .filter((file) => read(file).trimEnd().split('\n').length > 10);
    expect(fat).toEqual([]);
  });
});
