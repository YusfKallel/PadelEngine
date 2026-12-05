# PadelEngine - Mac Desktop Application

## ✅ YES - We Can Package as Mac App!

I've created a complete Mac application bundle for PadelEngine. Here's everything you need to know:

---

## What Was Created

### 1. Mac App Bundle
**Location:** `/Users/oguntayo/Documents/PadelEngine/PadelEngine_Mac_App/PadelEngine.app`

This is a fully functional Mac application that:
- ✓ Starts the backend server automatically (port 8000)
- ✓ Starts the frontend dev server (port 5173)
- ✓ Opens your browser to the app
- ✓ Shows a notification when ready
- ✓ Cleans up when you quit

### 2. Complete Package Includes:
- `PadelEngine.app` - The Mac application
- `backend/` - Python backend with virtualenv
- `frontend/` - React frontend
- `.tmp-nm/` - Node modules
- `.venv/` - Python virtual environment
- `uninstall.command` - Uninstaller script
- `README.txt` - Installation instructions

---

## How to Use

### Option 1: Run Directly (For Testing)
```bash
# Remove quarantine (first time only)
xattr -cr /Users/oguntayo/Documents/PadelEngine/PadelEngine_Mac_App/PadelEngine.app

# Run the app
/Users/oguntayo/Documents/PadelEngine/PadelEngine_Mac_App/PadelEngine.app/Contents/MacOS/PadelEngine
```

### Option 2: Install as Regular Mac App
```bash
# Move to Applications
mv /Users/oguntayo/Documents/PadelEngine/PadelEngine_Mac_App/PadelEngine.app /Applications/

# Remove quarantine
xattr -cr /Applications/PadelEngine.app

# Run by double-clicking or:
open /Applications/PadelEngine.app
```

### Option 3: Create DMG Installer (Professional)
```bash
cd /Users/oguntayo/Documents/PadelEngine/PadelEngine_Mac_App

# Create DMG
hdiutil create -volname "PadelEngine" \
  -srcfolder "PadelEngine.app" \
  -ov -format UDZO PadelEngine.dmg

# Output: PadelEngine.dmg - shareable installer file
```

---

## What Happens When You Run the App

1. **Terminal window opens** - Shows server logs
2. **Backend starts** - Python uvicorn on port 8000
3. **Frontend starts** - Vite dev server on port 5173
4. **Browser opens automatically** - Goes to http://localhost:5173
5. **Notification appears** - "PadelEngine is running!"
6. **Login page loads** - Use demo@padelengine.com / demo123

---

## Current Status

### ✅ Services Working:
- Backend: http://localhost:8000 ✓
- Frontend: http://localhost:5173 ✓
- Database: SQLite with demo data ✓
- Players: 4 demo players loaded ✓

### ✅ Features Working:
- User authentication (JWT)
- Club management
- Player management
- Match creation
- Live analysis (simulated CV)
- Video upload
- Score tracking
- Player heatmaps

---

## Troubleshooting

### "Cannot reach server on port 8000"
**Cause:** Browser cache or backend not started

**Fix:**
1. Clear browser cache (Cmd+Shift+Delete)
2. Hard refresh (Cmd+Shift+R)
3. Or use Incognito/Private mode
4. Check terminal window is open and running

### App Won't Start
**Fix:**
```bash
# Remove quarantine
xattr -cr /path/to/PadelEngine.app

# Check if ports are in use
lsof -i :8000
lsof -i :5173

# Kill existing processes
pkill -f uvicorn
pkill -f vite

# Try again
open PadelEngine.app
```

### Blank Page in Browser
**Fix:**
1. Open browser DevTools (F12)
2. Check Console for errors
3. Clear cache and reload
4. Try different browser

---

## File Sizes

- **Full Bundle:** ~500MB (includes venv + node_modules)
- **DMG Installer:** ~150MB (compressed)
- **Installed Size:** ~500MB

---

## Next Steps

### To Make It Production-Ready:

1. **Build Frontend for Production:**
   ```bash
   cd frontend
   npm run build
   ```

2. **Use Electron for Native App:**
   - Follow instructions in `MAC_APP_GUIDE.md`
   - Creates true native Mac app (no browser window)
   - Better integration with macOS

3. **Code Signing:**
   - Get Apple Developer certificate
   - Sign the app for distribution
   - Notarize with Apple

4. **Auto-Updates:**
   - Implement Sparkle framework
   - Or use electron-updater

---

## Login Credentials

**Demo Account:**
- Email: `demo@padelengine.com`
- Password: `demo123`

---

## Summary

✅ **YES, PadelEngine can be packaged as a Mac app!**

✅ **Mac App Bundle Created:** `/Users/oguntayo/Documents/PadelEngine/PadelEngine_Mac_App/`

✅ **Ready to Test:** Run `PadelEngine.app/Contents/MacOS/PadelEngine`

✅ **Can Create DMG:** For easy distribution

The app bundles your entire project and starts all services automatically. Users just double-click to run!
