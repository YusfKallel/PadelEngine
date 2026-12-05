const { contextBridge } = require('electron');

contextBridge.exposeInMainWorld('padelDesktop', {
  platform: process.platform,
  isDesktopApp: true,
  appName: 'PadelEngine',
});

