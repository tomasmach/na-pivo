#!/usr/bin/env node
// Local ASGI + Metro, with iOS builds only when the installed native client changes.
const { spawn, spawnSync, execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const { setTimeout: delay } = require('node:timers/promises');

const root = fs.realpathSync(path.join(__dirname, '..'));
const backend = path.join(root, 'backend');
const args = process.argv.slice(2);
const metroOnly = args.includes('--metro');
const forceBuild = args.includes('--rebuild');
const reuseOnly = args.includes('--reuse-only');
const children = new Set();
let stateFile;
let buildLock;
let portReservation;
let derivedData;
let stopping = false;

function output(command, argv, cwd = root) {
  return execFileSync(command, argv, { cwd, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim();
}
function readJson(file) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch { return null; }
}
function writeJson(file, value) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify(value), { mode: 0o600 });
}
function port(value, fallback) {
  const number = Number(value || fallback);
  if (!Number.isInteger(number) || number < 1024 || number > 65535) throw new Error('Use a port from 1024 to 65535.');
  return number;
}
function listeners(number) {
  try { return output('lsof', ['-nP', `-iTCP:${number}`, '-sTCP:LISTEN', '-t']).split('\n'); } catch { return []; }
}
function ownsListener(number, group, cwd) {
  const pids = listeners(number);
  return pids.length > 0 && pids.every(pid => {
    try {
      return Number(output('ps', ['-o', 'pgid=', '-p', pid])) === group &&
        output('lsof', ['-a', '-p', pid, '-d', 'cwd', '-Fn']).split('\n').includes(`n${cwd}`);
    } catch { return false; }
  });
}
function start(command, argv, cwd = root, env = process.env) {
  if (stopping) throw new Error('The runner is stopping.');
  const child = spawn(command, argv, { cwd, env, detached: true, stdio: ['ignore', 'inherit', 'inherit'] });
  children.add(child);
  child.on('exit', () => children.delete(child));
  child.on('error', error => { console.error(error.message); stop(1); });
  return child;
}
function run(command, argv, cwd = root, env = process.env) {
  return new Promise((resolve, reject) => {
    const child = start(command, argv, cwd, env);
    child.once('error', reject);
    child.once('exit', code => code === 0 ? resolve() : reject(new Error(`${command} failed (${code}).`)));
  });
}
async function responds(url, expected) {
  try {
    const result = await fetch(url, { signal: AbortSignal.timeout(2000) });
    return result.ok && (!expected || (await result.text()).includes(expected));
  } catch { return false; }
}
async function ready(child, url, expected) {
  const deadline = Date.now() + 30_000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null || child.signalCode) throw new Error(`Process exited before ${url} answered.`);
    if (await responds(url, expected)) return;
    await delay(500);
  }
  throw new Error(`${url} did not answer within 30 seconds.`);
}
async function stop(code = 0) {
  if (stopping) return;
  stopping = true;
  // Each child has its own session. Never kill by port or shut down a simulator.
  const owned = [...children];
  for (const child of owned) {
    try { process.kill(-child.pid, 'SIGTERM'); } catch { /* Already exited. */ }
  }
  await Promise.race([
    Promise.all(owned.map(child => child.exitCode !== null || child.signalCode ? null :
      new Promise(resolve => child.once('exit', resolve)))),
    delay(5000),
  ]);
  for (const child of owned) {
    // The wrapper can exit before a reloader descendant. The group still belongs
    // to this invocation even after its leader exits.
    try { process.kill(-child.pid, 'SIGKILL'); } catch { /* Group already exited. */ }
  }
  if (stateFile && readJson(stateFile)?.ownerPid === process.pid) fs.rmSync(stateFile, { force: true });
  if (buildLock) fs.rmSync(buildLock, { force: true });
  if (portReservation) fs.rmSync(portReservation, { force: true });
  if (derivedData) fs.rmSync(derivedData, { recursive: true, force: true, maxRetries: 5 });
  process.exit(code);
}
process.on('SIGINT', () => stop(130));
process.on('SIGTERM', () => stop());
process.on('SIGHUP', () => stop());

function copyMainCheckoutEnvLocal() {
  const target = path.join(root, '.env.local');
  if (fs.existsSync(target)) return;
  const mainCheckout = fs.realpathSync(path.dirname(output('git', ['rev-parse', '--path-format=absolute', '--git-common-dir'])));
  const source = path.join(mainCheckout, '.env.local');
  if (mainCheckout === root || !fs.existsSync(source)) return;
  const mapsKeys = fs.readFileSync(source, 'utf8').split('\n').filter(line => /^EXPO_PUBLIC_GOOGLE_MAPS_(IOS|ANDROID)_API_KEY=/.test(line));
  if (!mapsKeys.length) return;
  fs.writeFileSync(target, `${mapsKeys.join('\n')}\n`, { flag: 'wx', mode: 0o600 });
  console.log(`==> Copied the Google Maps keys from ${mainCheckout}/.env.local`);
}
function showSimulatorWindow() {
  let developer = '';
  try { developer = output('xcode-select', ['-p']); } catch { /* Fall back to opening Simulator by name. */ }
  // Xcode 27 ships the simulator window as DeviceHub.
  const apps = developer ? [path.join(developer, 'Applications/Simulator.app'), path.join(developer, '../Applications/DeviceHub.app')]
    .filter(app => fs.existsSync(app)) : [];
  for (const app of apps.length ? apps : ['Simulator']) {
    const opened = spawnSync('open', apps.length ? [app] : ['-a', app], { stdio: 'ignore', timeout: 15_000 });
    if (opened.status === 0) return;
  }
  console.warn('==> Could not open the simulator window; the app still starts on the booted simulator.');
}
function isAlive(pid) {
  try { process.kill(pid, 0); return true; } catch (error) { return error.code !== 'ESRCH'; }
}
function sharedDirectory(name) {
  const directory = path.join(output('git', ['rev-parse', '--path-format=absolute', '--git-common-dir']), name);
  fs.mkdirSync(directory, { recursive: true });
  return directory;
}
function runningSession() {
  const directory = path.join(root, '.expo');
  if (!fs.existsSync(directory)) return undefined;
  return fs.readdirSync(directory).filter(file => /^dev-local-\d+\.json$/.test(file))
    .map(file => ({ backendPort: 8012, metroPort: Number(file.match(/\d+/)[0]), ...readJson(path.join(directory, file)) }))
    .find(session => session.ownerPid && isAlive(session.ownerPid));
}
function reservePorts() {
  const reservations = sharedDirectory('napivo-dev-ports');
  for (let offset = 0; offset < 50; offset++) {
    const backendPort = 8012 + offset;
    const metroPort = 8081 + offset;
    if (listeners(backendPort).length || listeners(metroPort).length) continue;
    const file = path.join(reservations, String(metroPort));
    try {
      fs.writeFileSync(file, String(process.pid), { flag: 'wx', mode: 0o600 });
    } catch (error) {
      if (error.code !== 'EEXIST') throw error;
      let owner = 0;
      try { owner = Number(fs.readFileSync(file, 'utf8')); } catch { /* Released between the two calls. */ }
      if (!owner || isAlive(owner)) continue;
      fs.writeFileSync(file, String(process.pid));
    }
    portReservation = file;
    return { backendPort, metroPort };
  }
  throw new Error('No free pair of backend and Metro ports. Stop a dev session or set EXPO_PUBLIC_BACKEND_PORT and EXPO_METRO_PORT.');
}
function choosePorts() {
  const backendPort = process.env.EXPO_PUBLIC_BACKEND_PORT;
  const metroPort = process.env.EXPO_METRO_PORT;
  if (backendPort || metroPort) return { backendPort: port(backendPort, 8012), metroPort: port(metroPort, 8081) };
  return runningSession() || reservePorts();
}
async function withBuildLock(file, work) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  for (let announced = false; ; await delay(2000)) {
    try {
      fs.writeFileSync(file, String(process.pid), { flag: 'wx', mode: 0o600 });
      break;
    } catch (error) {
      if (error.code !== 'EEXIST') throw error;
    }
    let owner = 0;
    try { owner = Number(fs.readFileSync(file, 'utf8')); } catch { /* Released between the two calls. */ }
    if (owner && !isAlive(owner)) fs.rmSync(file, { force: true });
    else if (!announced) {
      announced = true;
      console.log(`==> Another run is building the iOS client (${owner}); waiting for it`);
    }
  }
  buildLock = file;
  try { return await work(); } finally {
    fs.rmSync(file, { force: true });
    buildLock = undefined;
  }
}
async function waitForQuietMachine() {
  const limit = os.cpus().length * 2;
  const deadline = Date.now() + 10 * 60_000;
  if (os.loadavg()[0] < limit) return;
  console.log(`==> The machine is overloaded (load ${Math.round(os.loadavg()[0])}); starting the simulator once it drops below ${limit}, in 10 minutes at the latest`);
  while (os.loadavg()[0] >= limit && Date.now() < deadline) await delay(5000);
}
async function nativeFingerprint() {
  const { createFingerprintAsync, SourceSkips } = require('expo/fingerprint');
  const { packages } = readJson(path.join(root, 'package-lock.json'));
  const nativeTooling = Object.entries(packages)
    .filter(([name]) => /(^|\/)node_modules\/(@expo\/|@react-native|expo|react-native|hermes)/.test(name))
    .map(([name, { version }]) => `${name}@${version}`);
  const patches = fs.readdirSync(path.join(root, 'scripts')).filter(file => file.startsWith('patch-'));
  const { hash } = await createFingerprintAsync(root, {
    platforms: ['ios'], silent: true,
    sourceSkips: SourceSkips.PackageJsonScriptsAll | SourceSkips.GitIgnore | SourceSkips.EasJson | SourceSkips.Easignore,
    extraSources: [
      { type: 'dir', filePath: 'locales', reasons: ['Native permission texts'] },
      { type: 'contents', id: 'nativeTooling', contents: nativeTooling.join('\n'), reasons: ['Locked native tooling'] },
      ...patches.map(file => ({ type: 'file', filePath: `scripts/${file}`, reasons: ['Local native patches'] })),
    ],
  });
  return hash;
}
async function requireFingerprint(hash) {
  if (await nativeFingerprint() !== hash) throw new Error('Native inputs changed while the iOS client was waiting or building; nothing was saved. Run the command again.');
}
async function buildIosClient(savedClient, hash) {
  await requireFingerprint(hash);
  const env = { ...process.env, npm_lifecycle_event: 'ios:local', RCT_NO_LAUNCH_PACKAGER: 'true' };
  const ios = path.join(root, 'ios');
  await run(process.execPath, [require.resolve('expo/bin/cli'), 'prebuild', '--clean', '--platform', 'ios', '--no-install'], root, env);
  await run('pod', ['install'], ios, env);
  const workspace = fs.readdirSync(ios).find(file => file.endsWith('.xcworkspace'));
  derivedData = fs.mkdtempSync(path.join(fs.realpathSync(os.tmpdir()), 'napivo-ios-'));
  try {
    await run('xcodebuild', ['-quiet', '-workspace', workspace, '-scheme', path.parse(workspace).name,
      '-configuration', 'Debug', '-destination', 'generic/platform=iOS Simulator', '-derivedDataPath', derivedData,
      '-jobs', process.env.NA_PIVO_BUILD_JOBS || '4', `ARCHS=${process.arch === 'arm64' ? 'arm64' : 'x86_64'}`,
      'COMPILER_INDEX_STORE_ENABLE=NO', 'build'], ios, env);
    const products = path.join(derivedData, 'Build/Products/Debug-iphonesimulator');
    const apps = fs.readdirSync(products).filter(file => file.endsWith('.app'));
    if (apps.length !== 1) throw new Error(`Expected one simulator app in ${products}.`);
    await requireFingerprint(hash);
    const directory = path.dirname(savedClient);
    const unfinished = `${savedClient}.unfinished`;
    fs.mkdirSync(directory, { recursive: true });
    fs.rmSync(unfinished, { recursive: true, force: true });
    fs.cpSync(path.join(products, apps[0]), unfinished, { recursive: true, verbatimSymlinks: true, mode: fs.constants.COPYFILE_FICLONE });
    fs.rmSync(savedClient, { recursive: true, force: true });
    fs.renameSync(unfinished, savedClient);
    const byAge = fs.readdirSync(directory).map(file => path.join(directory, file))
      .sort((a, b) => fs.statSync(b).ctimeMs - fs.statSync(a).ctimeMs);
    for (const old of byAge.slice(3)) fs.rmSync(old, { recursive: true, force: true });
  } finally {
    fs.rmSync(derivedData, { recursive: true, force: true });
    derivedData = undefined;
  }
}
async function iosClient() {
  const devices = JSON.parse(output('xcrun', ['simctl', 'list', 'devices', 'available', '--json']));
  const available = Object.entries(devices.devices).filter(([runtime]) => runtime.includes('.iOS-')).flatMap(([, items]) => items).filter(device => device.isAvailable);
  const phones = available.filter(device => (device.deviceTypeIdentifier || device.name).includes('iPhone'));
  const requested = process.env.EXPO_IOS_DEVICE;
  const booted = phones.filter(device => device.state === 'Booted');
  if (!requested && booted.length > 1) throw new Error('Multiple iPhones are booted. Set EXPO_IOS_DEVICE to the intended UDID.');
  const device = requested ? available.find(item => item.udid === requested || item.name === requested) : booted[0] || phones[0];
  if (!device) throw new Error('No matching iPhone simulator. Create one in Xcode or set EXPO_IOS_DEVICE.');
  console.log(`==> Checking native client (${device.name})`);
  const hash = await nativeFingerprint();
  const bundle = require('expo/config').getConfig(root).exp.ios.bundleIdentifier;
  const clients = sharedDirectory('napivo-dev-clients');
  const stamp = path.join(clients, `${device.udid}.json`);
  const savedClient = path.join(clients, 'apps', `${hash}.app`);
  function installedIdentity() {
    try {
      const app = output('xcrun', ['simctl', 'get_app_container', device.udid, bundle, 'app']);
      // The signed code directory covers native libraries/resources, including
      // Debug dylibs whose launcher executable may stay unchanged across builds.
      const signed = require('node:child_process').spawnSync('codesign', ['-d', '--verbose=4', app], { encoding: 'utf8' });
      const codeHash = `${signed.stdout || ''}\n${signed.stderr || ''}`.match(/^CDHash=(.+)$/m)?.[1];
      if (signed.status !== 0 || !codeHash) return null;
      return `${app}:${codeHash}`;
    } catch { return null; }
  }
  const previous = readJson(stamp);
  const isSaved = () => !forceBuild && fs.existsSync(savedClient);
  const saveClient = () => isSaved() ? undefined : withBuildLock(path.join(clients, 'build.lock'), async () => {
    if (isSaved()) return;
    console.log('==> Native inputs changed or no matching client is saved; building iOS locally');
    await buildIosClient(savedClient, hash);
  });
  // A booted simulator only competes with the build for CPU and memory.
  if (forceBuild || previous?.hash !== hash) await saveClient();
  if (!output('xcrun', ['simctl', 'list', 'devices', 'booted']).includes(device.udid)) await waitForQuietMachine();
  await run('xcrun', ['simctl', 'bootstatus', device.udid, '-b']);
  const identity = installedIdentity();
  if (forceBuild || !identity || previous?.hash !== hash || previous?.identity !== identity) {
    if (!fs.existsSync(savedClient)) await saveClient();
    console.log('==> Installing the iOS client built from these native inputs');
    await run('xcrun', ['simctl', 'install', device.udid, savedClient]);
    const built = installedIdentity();
    if (!built) throw new Error('The iOS build did not install the expected app.');
    writeJson(stamp, { hash, identity: built });
  } else {
    console.log('==> Compatible iOS client found; skipping prebuild, CocoaPods and Xcode build');
  }
  return { udid: device.udid, bundle };
}

async function main() {
  if (args.includes('--help')) {
    console.log('npm run dev [-- --metro | --rebuild]\n  --metro    Start local ASGI and Metro; use an already compatible native client.\n  --rebuild  Rebuild the local iOS simulator client.\niOS builds use NA_PIVO_BUILD_JOBS parallel jobs (4) and are shared by every simulator and worktree of this clone.\nPorts: the first free pair from 8012 and 8081, or EXPO_PUBLIC_BACKEND_PORT and EXPO_METRO_PORT.\niOS device: EXPO_IOS_DEVICE (UDID or name).');
    return;
  }
  if (args.some(arg => !['--metro', '--rebuild', '--reuse-only'].includes(arg)) || (metroOnly && forceBuild)) throw new Error('Invalid options. Use npm run dev -- --help.');
  if (!metroOnly && process.platform !== 'darwin') throw new Error('iOS requires macOS. Use npm run dev -- --metro for the local backend and Metro.');
  process.chdir(root);
  process.env.NODE_ENV ||= 'development';
  copyMainCheckoutEnvLocal();
  const expoRequire = require('node:module').createRequire(require.resolve('expo/package.json'));
  expoRequire('@expo/env').load(root);
  const { backendPort, metroPort } = choosePorts();
  if (backendPort === metroPort) throw new Error('Backend and Metro need different ports.');
  process.env.EXPO_PUBLIC_BACKEND_MODE = 'local';
  process.env.EXPO_PUBLIC_BACKEND_URL = 'local';
  process.env.EXPO_PUBLIC_BACKEND_PORT = String(backendPort);
  process.env.NA_PIVO_SKIP_IOS_WIDGETS ??= '1';
  process.env.LANG ||= 'en_US.UTF-8';
  process.env.LC_ALL ||= process.env.LANG;
  // Local verification must never migrate a DB selected by production credentials.
  const backendEnv = { ...process.env, DATABASE_URL: `sqlite:///${backend}/db.sqlite3`, DEBUG: 'True',
    PUBLIC_API_ORIGIN: `http://localhost:${backendPort}` };
  const signature = crypto.createHash('sha256').update(JSON.stringify({
    root, backendPort, metroPort,
    env: Object.entries(process.env).filter(([key]) => key.startsWith('EXPO_PUBLIC_')).sort(),
    files: ['package-lock.json', 'backend/.env', 'backend/pyproject.toml', 'backend/uv.lock',
      ...fs.readdirSync(path.join(backend, 'pubs/migrations')).filter(file => file.endsWith('.py')).sort().map(file => `backend/pubs/migrations/${file}`),
    ].map(file => fs.existsSync(path.join(root, file)) ? crypto.createHash('sha256').update(fs.readFileSync(path.join(root, file))).digest('hex') : null),
  })).digest('hex');
  stateFile = path.join(root, '.expo', `dev-local-${metroPort}.json`);
  const previous = readJson(stateFile);
  const health = `http://127.0.0.1:${backendPort}/v1/health`;
  const metroStatus = `http://127.0.0.1:${metroPort}/status`;
  const reuse = previous?.signature === signature &&
    ownsListener(backendPort, previous.backendPid, backend) &&
    ownsListener(metroPort, previous.metroPid, root) &&
    await responds(health) && await responds(metroStatus, 'packager-status:running');
  if (reuseOnly && !reuse) throw new Error('The running session does not match these ports, settings or migrations. Stop it with npm run dev:stop from this checkout before restarting.');
  if (!reuse && (listeners(backendPort).length || listeners(metroPort).length)) {
    throw new Error('A requested port belongs to another or unverified dev session. Reuse its checkout or choose free EXPO_PUBLIC_BACKEND_PORT and EXPO_METRO_PORT values. No process was stopped.');
  }
  if (reuse) {
    console.log(`==> Reusing this checkout's backend and Metro on ${backendPort}/${metroPort}`);
  } else {
    if (previous?.ownerPid) {
      try { process.kill(previous.ownerPid, 0); throw new Error('This checkout is already starting. Wait for its ready message.'); }
      catch (error) { if (error.code !== 'ESRCH') throw error; }
    }
    fs.mkdirSync(path.dirname(stateFile), { recursive: true });
    if (previous) fs.rmSync(stateFile);
    fs.writeFileSync(stateFile, JSON.stringify({ ownerPid: process.pid, backendPort, metroPort }), { flag: 'wx', mode: 0o600 });
    console.log(`==> Local API: http://127.0.0.1:${backendPort}; database: ${backend}/db.sqlite3`);
    await run('uv', ['run', 'python', 'manage.py', 'migrate'], backend, backendEnv);
    const server = start('uv', ['run', '--extra', 'prod', 'uvicorn', 'config.asgi:application',
      '--host', '0.0.0.0', '--port', String(backendPort), '--reload', '--reload-dir', backend,
      '--timeout-graceful-shutdown', '3'], backend, backendEnv);
    await ready(server, health);
    const metro = start(process.execPath, [require.resolve('expo/bin/cli'), 'start', '--dev-client', '--lan', '--port', String(metroPort)], root,
      { ...process.env, CI: '0' });
    await ready(metro, metroStatus, 'packager-status:running');
    writeJson(stateFile, { ownerPid: process.pid, backendPort, metroPort, signature, backendPid: server.pid, metroPid: metro.pid });
    for (const child of [server, metro]) child.on('exit', () => { if (!stopping) { console.error('A local dev process exited.'); stop(1); } });
  }
  if (!metroOnly) {
    const device = await iosClient();
    showSimulatorWindow();
    // Expo dev-launcher accepts --initialUrl on simulators. Restart just this app
    // so a client opened by another checkout cannot keep its previous Metro URL.
    await run('xcrun', ['simctl', 'launch', '--terminate-running-process', device.udid,
      device.bundle, '--initialUrl', `http://127.0.0.1:${metroPort}`]);
  }
  console.log(`==> Ready: ${root} (API ${backendPort}, Metro ${metroPort})`);
  if (metroOnly) console.log('==> Native client compatibility and the native screen have not been verified by --metro.');
  if (reuse) return;
  console.log('==> Ctrl+C stops only the processes started here. The simulator stays open.');
}

main().catch(error => { console.error(error.message); stop(1); });
