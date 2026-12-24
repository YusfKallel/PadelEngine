const { app, BrowserWindow, Tray, Menu, shell, nativeImage } = require('electron');
const path = require('path');
const fs = require('fs');
const http = require('http');
const { spawn } = require('child_process');

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
  '.mp4': 'video/mp4',
};

const ICON_PATH = path.join(__dirname, 'assets', 'padelengine.png');

let mainWindow = null;
let tray = null;
let staticServer = null;
let isQuitting = false;

// This build is only the interface: it has no database, backend or AI. When it
// sits inside the project folder, open the complete app there instead.
const completeApp = path.resolve(path.dirname(process.execPath), '..', '..', '..', 'PadelEngine.exe');
const hasCompleteApp = app.isPackaged
  && fs.existsSync(completeApp)
  && fs.existsSync(path.join(path.dirname(completeApp), 'resources', 'python', 'python.exe'));
if (hasCompleteApp) {
  spawn(completeApp, [], { cwd: path.dirname(completeApp), detached: true, stdio: 'ignore' }).unref();
}

// Ensure single instance like a Microsoft Store app
const gotLock = !hasCompleteApp && app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.show();
      mainWindow.focus();
    }
  });
}

function ensureOllamaRunning() {
  const localAppData = process.env.LOCALAPPDATA || '';
  const ollamaExe = path.join(localAppData, 'Programs', 'Ollama', 'ollama.exe');
  if (!fs.existsSync(ollamaExe)) return;

  http.get('http://127.0.0.1:11434/api/tags', (res) => {
    res.resume();
  }).on('error', () => {
    try {
      const child = spawn(ollamaExe, ['serve'], {
        detached: true,
        stdio: 'ignore',
        windowsHide: true,
      });
      child.unref();
    } catch {
      // Non-fatal if Ollama cannot auto-start
    }
  });
}

function startStaticRendererServer(rendererDir) {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const cleanUrl = (req.url || '/').split('?')[0];
      let filePath = path.join(rendererDir, cleanUrl === '/' ? 'index.html' : cleanUrl);

      if (!filePath.startsWith(rendererDir)) {
        res.writeHead(403);
        res.end('Forbidden');
        return;
      }

      if (!fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
        filePath = path.join(rendererDir, 'index.html');
      }

      const ext = path.extname(filePath).toLowerCase();
      res.writeHead(200, { 'Content-Type': MIME_TYPES[ext] || 'application/octet-stream' });
      fs.createReadStream(filePath).pipe(res);
    });

    server.listen(4173, '127.0.0.1', () => {
      staticServer = server;
      resolve('http://localhost:4173');
    });

    server.on('error', () => {
      resolve('http://localhost:4173');
    });
  });
}

async function resolveStartUrl() {
  if (process.env.PADEL_DEV_URL) {
    return process.env.PADEL_DEV_URL;
  }

  const packagedRenderer = path.join(__dirname, 'renderer');
  const localDistRenderer = path.join(__dirname, '..', 'frontend', 'dist');

  if (fs.existsSync(path.join(packagedRenderer, 'index.html'))) {
    return startStaticRendererServer(packagedRenderer);
  }
  if (fs.existsSync(path.join(localDistRenderer, 'index.html'))) {
    return startStaticRendererServer(localDistRenderer);
  }
  return 'http://localhost:5173';
}

function createTray() {
  const icon = nativeImage.createFromPath(ICON_PATH).resize({ width: 16, height: 16 });
  tray = new Tray(icon);
  tray.setToolTip('PadelEngine');
  tray.setContextMenu(Menu.buildFromTemplate([
    {
      label: 'Open PadelEngine',
      click: () => {
        if (mainWindow) {
          mainWindow.show();
          mainWindow.focus();
        }
      },
    },
    { type: 'separator' },
    {
      label: 'Quit PadelEngine',
      click: () => {
        isQuitting = true;
        app.quit();
      },
    },
  ]));
  tray.on('double-click', () => {
    if (mainWindow) {
      mainWindow.show();
      mainWindow.focus();
    }
  });
}

async function createWindow() {
  ensureOllamaRunning();
  const startUrl = await resolveStartUrl();

  Menu.setApplicationMenu(null);

  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1024,
    minHeight: 700,
    title: 'PadelEngine',
    icon: ICON_PATH,
    backgroundColor: '#0d0d0d',
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.loadURL(startUrl);

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: 'deny' };
  });

  mainWindow.on('closed', () => {
    mainWindow = null;
  });
}

app.whenReady().then(() => {
  if (!gotLock) return undefined;
  app.setAppUserModelId('com.padelengine.desktop');
  createTray();
  return createWindow();
});

app.on('before-quit', () => {
  isQuitting = true;
});

app.on('window-all-closed', () => {
  if (staticServer) {
    staticServer.close();
    staticServer = null;
  }
  if (process.platform !== 'darwin' || isQuitting) {
    app.quit();
  }
});

app.on('activate', () => {
  if (mainWindow === null) {
    createWindow();
  }
});
