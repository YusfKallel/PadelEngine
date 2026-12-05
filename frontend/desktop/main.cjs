const { app, BrowserWindow, dialog } = require('electron');
const { spawn } = require('node:child_process');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');

let backend;
let postgres;
let webServer;
let closing = false;
const runFile = promisify(execFile);
const mime = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon', '.woff2': 'font/woff2' };

function startFrontend() {
  const root = path.join(app.getAppPath(), 'dist');
  webServer = http.createServer((req, res) => {
    const pathname = decodeURIComponent(new URL(req.url, 'http://localhost').pathname);
    let file = path.resolve(root, `.${pathname === '/' ? '/index.html' : pathname}`);
    if (!file.startsWith(root) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) file = path.join(root, 'index.html');
    res.setHeader('Content-Type', mime[path.extname(file)] || 'application/octet-stream');
    fs.createReadStream(file).pipe(res);
  });
  return new Promise((resolve, reject) => {
    webServer.once('error', reject);
    webServer.listen(4173, '127.0.0.1', resolve);
  });
}

function runProcess(executable, args, options) {
  return new Promise((resolve, reject) => {
    const child = spawn(executable, args, { ...options, windowsHide: true });
    let stderr = '';
    child.stderr?.on('data', (chunk) => { stderr += chunk.toString(); });
    child.once('error', reject);
    child.once('exit', (code) => code === 0 ? resolve() : reject(new Error(stderr || `${executable} exited with code ${code}`)));
  });
}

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
      DATABASE_URL: 'postgresql://padelengine@127.0.0.1:54432/padelengine',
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
  const initdb = path.join(bin, 'initdb.exe');
  const postgresExe = path.join(bin, 'postgres.exe');
  const pgIsReady = path.join(bin, 'pg_isready.exe');
  if (!fs.existsSync(postgresExe)) throw new Error('The bundled local database is missing from this build.');
  if (!fs.existsSync(path.join(data, 'PG_VERSION'))) {
    await fs.promises.mkdir(path.dirname(data), { recursive: true });
    await runFile(initdb, ['-D', data, '-U', 'padelengine', '-A', 'trust', '-E', 'UTF8'], { windowsHide: true });
  }
  postgres = spawn(postgresExe, ['-D', data, '-h', '127.0.0.1', '-p', '54432'], {
    cwd: runtime,
    env: { ...process.env, PATH: `${bin};${process.env.PATH}` },
    windowsHide: true,
  });
  for (let attempt = 0; attempt < 45; attempt += 1) {
    try {
      await runFile(pgIsReady, ['-h', '127.0.0.1', '-p', '54432', '-U', 'padelengine'], { windowsHide: true });
      return;
    } catch { await new Promise((resolve) => setTimeout(resolve, 1000)); }
  }
  throw new Error('The bundled local database did not start.');
}

async function startBackend() {
  const { backendDir, python, env } = backendEnvironment();
  await runProcess(python, ['-m', 'prisma', 'db', 'push', '--schema', path.join(backendDir, 'prisma', 'schema.prisma')], { cwd: backendDir, env });
  backend = spawn(python, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000'], {
    cwd: backendDir,
    env,
    windowsHide: true,
  });
  backend.on('error', (error) => dialog.showErrorBox('PadelEngine backend could not start', error.message));
}

async function waitForBackend() {
  for (let attempt = 0; attempt < 45; attempt += 1) {
    try {
      const response = await fetch('http://127.0.0.1:8000/health');
      if (response.ok) return;
    } catch {}
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  throw new Error('The backend did not become ready. Check that Docker Desktop is running and the database services are available.');
}

app.whenReady().then(async () => {
  try {
    await startFrontend();
    await startPostgres();
    await startBackend();
    await waitForBackend();
    const window = new BrowserWindow({ width: 1440, height: 920, minWidth: 1000, minHeight: 700, title: 'PadelEngine' });
    window.loadURL('http://127.0.0.1:4173');
  } catch (error) {
    dialog.showErrorBox('PadelEngine could not start', error.message);
    app.quit();
  }
});

app.on('before-quit', (event) => {
  if (postgres && !closing) {
    event.preventDefault();
    closing = true;
    const runtime = app.isPackaged ? path.join(process.resourcesPath, 'postgresql') : path.join(__dirname, 'runtime', 'postgresql');
    const data = path.join(app.getPath('userData'), 'postgres-data');
    runFile(path.join(runtime, 'pgsql', 'bin', 'pg_ctl.exe'), ['-D', data, '-m', 'fast', '-w', 'stop'], { windowsHide: true })
      .catch(() => {})
      .finally(() => app.quit());
    return;
  }
  if (backend && !backend.killed) backend.kill();
  if (postgres && !postgres.killed) postgres.kill();
  if (webServer) webServer.close();
});
