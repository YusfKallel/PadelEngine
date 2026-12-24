const { app, BrowserWindow, powerSaveBlocker } = require('electron');
const { spawn, execFile } = require('node:child_process');
const { promisify } = require('node:util');
const http = require('node:http');
const net = require('node:net');
const fs = require('node:fs');
const path = require('node:path');

const WEB_PORT = 4173;
const API_PORT = 8000;
const DB_PORT = 54432;
const BACKEND_TIMEOUT_S = 300; // the first start loads the AI libraries from a cold disk

let window;
let backend;
let postgres;
let webServer;
let closing = false;
let ready = false;
let restarts = 0;
let logDir;
let logStream;
const runFile = promisify(execFile);
const mime = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon', '.woff2': 'font/woff2' };
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// ─── Log ─────────────────────────────────────────────────────────────────────
// Everything the database and the backend print goes to logs/padelengine.log.
// It also keeps their output pipes drained: a full pipe freezes the backend.
function openLog() {
  for (const dir of [path.join(path.dirname(process.execPath), 'logs'), path.join(app.getPath('userData'), 'logs')]) {
    try {
      fs.mkdirSync(dir, { recursive: true });
      const file = path.join(dir, 'padelengine.log');
      if (fs.existsSync(file)) fs.copyFileSync(file, path.join(dir, 'padelengine.previous.log'));
      fs.writeFileSync(file, '');
      logStream = fs.createWriteStream(file, { flags: 'a' });
      logStream.on('error', () => {});
      logDir = dir;
      return;
    } catch { /* not writable: try the next place */ }
  }
}

function log(source, text) {
  for (const line of String(text).split(/\r?\n/)) {
    if (line.trim()) logStream?.write(`${new Date().toISOString()} [${source}] ${line}\n`);
  }
}

function capture(child, source) {
  let tail = '';
  const take = (chunk) => { log(source, chunk); tail = (tail + chunk).slice(-3000); };
  child.stdout?.on('data', take);
  child.stderr?.on('data', take);
  return () => tail.trim();
}

// ─── Loading and error screen ────────────────────────────────────────────────
function startScreen() {
  const html = `<!doctype html><meta charset="utf-8"><title>PadelEngine</title><style>
    body{margin:0;height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:20px;background:#0d0d0d;color:#f4f4f4;font:16px "Segoe UI",sans-serif}
    img{width:112px;height:112px}#s{color:#c6c6c6}#d{display:none;max-width:820px;max-height:38vh;overflow:auto;white-space:pre-wrap;background:#1c1c1c;padding:16px;font:12px Consolas,monospace;user-select:text}
    .bar{width:220px;height:3px;background:#393939;overflow:hidden}.bar i{display:block;width:40%;height:100%;background:#0f62fe;animation:m 1.4s infinite ease-in-out}
    @keyframes m{from{transform:translateX(-100%)}to{transform:translateX(250%)}}</style>
    <img src="http://127.0.0.1:${WEB_PORT}/padelengine.png" alt=""><strong>PadelEngine</strong>
    <div class="bar" id="b"><i></i></div><div id="s">Starting…</div><div id="d"></div>`;
  return `data:text/html;charset=utf-8,${encodeURIComponent(html)}`;
}

async function status(text, detail) {
  log('app', detail ? `${text}\n${detail}` : text);
  if (!window || window.isDestroyed()) return;
  await window.webContents.executeJavaScript(`(()=>{const q=(i)=>document.getElementById(i);if(!q('s'))return;q('s').textContent=${JSON.stringify(text)};
    const d=${JSON.stringify(detail || '')};if(d){q('b').style.display='none';q('d').style.display='block';q('d').textContent=d}})()`).catch(() => {});
}

// ─── Interface ───────────────────────────────────────────────────────────────
function startFrontend() {
  const root = path.join(app.getAppPath(), 'dist');
  webServer = http.createServer((req, res) => {
    let pathname = '/';
    try { pathname = decodeURIComponent(new URL(req.url, 'http://localhost').pathname); } catch { /* bad address: serve the app */ }
    let file = path.resolve(root, `.${pathname === '/' ? '/index.html' : pathname}`);
    if (!file.startsWith(root) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) file = path.join(root, 'index.html');
    res.setHeader('Content-Type', mime[path.extname(file)] || 'application/octet-stream');
    fs.createReadStream(file).pipe(res);
  });
  return new Promise((resolve, reject) => {
    webServer.once('error', (error) => reject(error.code === 'EADDRINUSE'
      ? new Error(`Another program is already using port ${WEB_PORT}. Close any other PadelEngine window, also in the icons next to the clock, and start again.`)
      : error));
    webServer.listen(WEB_PORT, '127.0.0.1', resolve);
  });
}

// ─── Database ────────────────────────────────────────────────────────────────
function backendEnvironment() {
  const backendDir = app.isPackaged ? path.join(process.resourcesPath, 'backend') : path.resolve(__dirname, '../../backend');
  const python = app.isPackaged
    ? path.join(process.resourcesPath, 'python', 'python.exe')
    : process.env.PADEL_PYTHON || 'python';
  const dataDir = app.getPath('userData');
  return {
    backendDir,
    python,
    env: {
      ...process.env,
      PATH: app.isPackaged
        ? `${path.join(process.resourcesPath, 'python', 'Scripts')};${process.env.PATH}`
        : process.env.PATH,
      APP_ENV: 'development',
      DATABASE_URL: `postgresql://padelengine@127.0.0.1:${DB_PORT}/padelengine`,
      REDIS_URL: 'memory://desktop',
      DESKTOP_MODE: '1',
      CORS_ORIGINS: '["http://127.0.0.1:4173","http://localhost:4173"]',
      LOCAL_STORAGE_DIR: path.join(dataDir, 'media'),
      USE_GPU: 'false',
      CV_MODEL_DIR: path.join(process.resourcesPath, 'weights'),
    },
  };
}

async function startPostgres() {
  const runtime = app.isPackaged ? path.join(process.resourcesPath, 'postgresql') : path.join(__dirname, 'runtime', 'postgresql');
  const bin = path.join(runtime, 'pgsql', 'bin');
  const data = path.join(app.getPath('userData'), 'postgres-data');
  const postgresExe = path.join(bin, 'postgres.exe');
  if (!fs.existsSync(postgresExe)) throw new Error('The bundled local database is missing from this build.');
  if (!fs.existsSync(path.join(data, 'PG_VERSION'))) {
    await fs.promises.mkdir(path.dirname(data), { recursive: true });
    await runFile(path.join(bin, 'initdb.exe'), ['-D', data, '-U', 'padelengine', '-A', 'trust', '-E', 'UTF8'], { windowsHide: true });
  }
  postgres = spawn(postgresExe, ['-D', data, '-h', '127.0.0.1', '-p', String(DB_PORT)], {
    cwd: runtime,
    env: { ...process.env, PATH: `${bin};${process.env.PATH}` },
    windowsHide: true,
  });
  postgres.on('error', (error) => log('database', error.message));
  const tail = capture(postgres, 'database');
  for (let attempt = 0; attempt < 90 && !closing; attempt += 1) {
    try {
      await runFile(path.join(bin, 'pg_isready.exe'), ['-h', '127.0.0.1', '-p', String(DB_PORT), '-U', 'padelengine'], { windowsHide: true });
      return;
    } catch { await sleep(1000); }
  }
  throw new Error(`The bundled local database did not start.\n\n${tail()}`);
}

// ─── Backend and AI ──────────────────────────────────────────────────────────
function runProcess(executable, args, options, source) {
  return new Promise((resolve, reject) => {
    const child = spawn(executable, args, { ...options, windowsHide: true });
    const tail = capture(child, source);
    child.once('error', reject);
    child.once('close', (code) => code === 0 ? resolve() : reject(new Error(tail() || `${executable} exited with code ${code}`)));
  });
}

function portInUse(port) {
  return new Promise((resolve) => {
    const socket = net.connect({ port, host: '127.0.0.1' });
    socket.once('connect', () => { socket.destroy(); resolve(true); });
    socket.once('error', () => resolve(false));
  });
}

// A backend left over from a crash of this app keeps port 8000 and runs old code.
async function clearLeftoverBackend() {
  if (!await portInUse(API_PORT)) return;
  const pidFile = path.join(app.getPath('userData'), 'backend.pid');
  try {
    const pid = Number(fs.readFileSync(pidFile, 'utf8'));
    const { stdout } = await runFile('tasklist', ['/FI', `PID eq ${pid}`, '/FO', 'CSV', '/NH'], { windowsHide: true });
    if (pid && /python\.exe/i.test(stdout)) await runFile('taskkill', ['/PID', String(pid), '/T', '/F'], { windowsHide: true });
    await sleep(1000);
  } catch { /* no leftover of ours */ }
  if (await portInUse(API_PORT)) {
    throw new Error(`Another program is already using port ${API_PORT}. If PadelEngine is running in Docker Desktop, stop it there, then start this app again.`);
  }
}

async function updateDatabase() {
  const { backendDir, python, env } = backendEnvironment();
  const push = ['-m', 'prisma', 'db', 'push', '--schema', path.join(backendDir, 'prisma', 'schema.prisma')];
  try {
    await runProcess(python, push, { cwd: backendDir, env }, 'database-setup');
  } catch (error) {
    // The tables can be updated even when the client code can't be regenerated.
    log('database-setup', `Retrying without generating the client: ${error.message}`);
    await runProcess(python, [...push, '--skip-generate'], { cwd: backendDir, env }, 'database-setup');
  }
}

async function startBackend() {
  const { backendDir, python, env } = backendEnvironment();
  const child = spawn(python, ['-X', 'utf8', '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(API_PORT)], {
    cwd: backendDir,
    env,
    windowsHide: true,
  });
  backend = child;
  const tail = capture(child, 'backend');
  let ended;
  child.once('error', (error) => { ended = error.message; });
  child.once('close', (code) => {
    ended = ended || `The backend stopped with code ${code}.`;
    log('app', ended);
    if (ready && !closing && restarts < 3) {
      restarts += 1;
      log('app', `Restarting the backend (${restarts} of 3)`);
      startBackend().catch((error) => log('app', error.message));
    }
  });
  if (child.pid) fs.writeFileSync(path.join(app.getPath('userData'), 'backend.pid'), String(child.pid));
  for (let second = 0; second < BACKEND_TIMEOUT_S && !closing; second += 1) {
    if (ended) throw new Error(`${ended}\n\n${tail()}`);
    try {
      const response = await fetch(`http://127.0.0.1:${API_PORT}/health`);
      if (response.ok) return;
    } catch { /* not up yet */ }
    if (second === 20 && !ready) status('Loading the AI… the first start can take a few minutes');
    await sleep(1000);
  }
  if (!closing) throw new Error(`The backend did not become ready in ${BACKEND_TIMEOUT_S} seconds.\n\n${tail()}`);
}

// The match coach uses Ollama when it is installed. The app works without it.
function startOllama() {
  const exe = path.join(process.env.LOCALAPPDATA || '', 'Programs', 'Ollama', 'ollama.exe');
  if (!fs.existsSync(exe)) return;
  http.get('http://127.0.0.1:11434/api/tags', (res) => res.resume()).on('error', () => {
    const child = spawn(exe, ['serve'], { detached: true, stdio: 'ignore', windowsHide: true });
    child.on('error', () => {});
    child.unref();
  });
}

// ─── App ─────────────────────────────────────────────────────────────────────
async function start() {
  openLog();
  window = new BrowserWindow({ width: 1440, height: 920, minWidth: 1000, minHeight: 700, title: 'PadelEngine', backgroundColor: '#0d0d0d', autoHideMenuBar: true, webPreferences: { backgroundThrottling: false } });
  powerSaveBlocker.start('prevent-app-suspension'); // the PC must not fall asleep during a match
  let failedWeb;
  try { await startFrontend(); } catch (error) { failedWeb = error; }
  await window.loadURL(startScreen()).catch(() => {});
  try {
    if (failedWeb) throw failedWeb;
    startOllama();
    await clearLeftoverBackend();
    await status('Starting the database…');
    await startPostgres();
    await status('Preparing your data…');
    await updateDatabase();
    await status('Loading the AI…');
    await startBackend();
    if (closing || window.isDestroyed()) return;
    ready = true;
    log('app', 'Ready');
    await window.loadURL(`http://127.0.0.1:${WEB_PORT}`);
  } catch (error) {
    if (!closing) await status('PadelEngine could not start', `${error.message}\n\nFull log: ${logDir ? path.join(logDir, 'padelengine.log') : 'not available'}`);
  }
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (!window || window.isDestroyed()) return;
    if (window.isMinimized()) window.restore();
    window.focus();
  });
  app.whenReady().then(start);
}

app.on('window-all-closed', () => app.quit());

app.on('before-quit', (event) => {
  if (closing) return;
  closing = true;
  if (backend && backend.exitCode === null) {
    // /T also ends what the backend started: the database client and video tools.
    if (process.platform === 'win32') spawn('taskkill', ['/PID', String(backend.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' }).on('error', () => backend.kill());
    else backend.kill();
  }
  if (webServer) webServer.close();
  if (!postgres || postgres.exitCode !== null) return;
  event.preventDefault();
  const runtime = app.isPackaged ? path.join(process.resourcesPath, 'postgresql') : path.join(__dirname, 'runtime', 'postgresql');
  const data = path.join(app.getPath('userData'), 'postgres-data');
  runFile(path.join(runtime, 'pgsql', 'bin', 'pg_ctl.exe'), ['-D', data, '-m', 'fast', '-w', 'stop'], { windowsHide: true, timeout: 20000 })
    .catch(() => { postgres.kill(); })
    .finally(() => app.quit());
});
