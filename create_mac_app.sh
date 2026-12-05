#!/bin/bash
# PadelEngine - Create Mac Application Bundle

set -e

echo "╔══════════════════════════════════════════════════════════╗"
echo "║     PadelEngine - Creating Mac Application Bundle        ║"
echo "╚══════════════════════════════════════════════════════════╝"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_NAME="PadelEngine"
BUILD_DIR="$SCRIPT_DIR/PadelEngine_Mac_App"
APP_DIR="$BUILD_DIR/PadelEngine.app"

# Clean previous build
rm -rf "$BUILD_DIR"

# Create app bundle structure
echo "Creating app bundle in $BUILD_DIR..."
mkdir -p "$APP_DIR/Contents/MacOS"
mkdir -p "$APP_DIR/Contents/Resources"

# Create Info.plist
cat > "$APP_DIR/Contents/Info.plist" << 'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key>
    <string>PadelEngine</string>
    <key>CFBundleIdentifier</key>
    <string>com.padelengine.app</string>
    <key>CFBundleName</key>
    <string>PadelEngine</string>
    <key>CFBundleDisplayName</key>
    <string>PadelEngine</string>
    <key>CFBundleVersion</key>
    <string>1.0.0</string>
    <key>CFBundleShortVersionString</key>
    <string>1.0.0</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleIconFile</key>
    <string>icon</string>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>LSMinimumSystemVersion</key>
    <string>10.15</string>
    <key>NSAppTransportSecurity</key>
    <dict>
        <key>NSAllowsArbitraryLoads</key>
        <true/>
    </dict>
</dict>
</plist>
PLIST

# Create launcher script
cat > "$APP_DIR/Contents/MacOS/PadelEngine" << 'LAUNCHER'
#!/bin/bash

# PadelEngine Launcher Script
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# App structure: PadelEngine.app/Contents/MacOS
# Project is in same directory as .app: PadelEngine_Mac_App/PadelEngine.app
APP_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
BACKEND_DIR="$APP_ROOT/backend"
VENV_DIR="$APP_ROOT/.venv"
VITE_DIR="$APP_ROOT/.tmp-nm"

echo "Starting PadelEngine..."
echo "Project root: $APP_ROOT"

# Kill any existing instances
pkill -f "uvicorn.*8000" 2>/dev/null || true
pkill -f "vite.*5173" 2>/dev/null || true

# Start backend
echo "Starting backend server on port 8000..."
cd "$BACKEND_DIR"
DATABASE_URL="file:./data/padelengine.db" \
  "$VENV_DIR/bin/uvicorn" app.main:app \
  --host 127.0.0.1 \
  --port 8000 \
  --log-level error \
  2>&1 &
BACKEND_PID=$!

# Wait for backend
echo "Waiting for backend to start..."
for i in {1..15}; do
  if curl -sf http://localhost:8000/health > /dev/null 2>&1; then
    echo "✓ Backend ready"
    break
  fi
  sleep 1
done

# Start frontend
echo "Starting frontend on port 5173..."
cd "$VITE_DIR"
"./node_modules/.bin/vite" --port 5173 2>&1 &
FRONTEND_PID=$!

# Wait for frontend
sleep 4

# Open in default browser
echo "Opening PadelEngine in browser..."
open http://localhost:5173

# Show notification
osascript -e 'display notification "PadelEngine is running!\n\nBackend: http://localhost:8000\nFrontend: http://localhost:5173" with title "PadelEngine"'

# Keep running
cleanup() {
  echo "Stopping PadelEngine..."
  kill $BACKEND_PID $FRONTEND_PID 2>/dev/null || true
  pkill -f "uvicorn.*8000" 2>/dev/null || true
  pkill -f "vite.*5173" 2>/dev/null || true
  exit 0
}

trap cleanup SIGINT SIGTERM EXIT

# Keep script running
wait
LAUNCHER

chmod +x "$APP_DIR/Contents/MacOS/PadelEngine"

# Copy project files
echo "Copying project files..."
cp -r "$SCRIPT_DIR/backend" "$BUILD_DIR/"
cp -r "$SCRIPT_DIR/.venv" "$BUILD_DIR/"
cp -r "$SCRIPT_DIR/.tmp-nm" "$BUILD_DIR/"
cp -r "$SCRIPT_DIR/frontend" "$BUILD_DIR/"

# Create uninstaller
cat > "$BUILD_DIR/uninstall.command" << 'UNINSTALL'
#!/bin/bash
echo "Uninstalling PadelEngine..."
pkill -f "uvicorn.*8000" 2>/dev/null || true
pkill -f "vite.*5173" 2>/dev/null || true
rm -rf ~/Applications/PadelEngine.app
echo "PadelEngine has been uninstalled."
UNINSTALL

chmod +x "$BUILD_DIR/uninstall.command"

# Create README
cat > "$BUILD_DIR/README.txt" << 'README'
╔══════════════════════════════════════════════════════════╗
║            PadelEngine for Mac - Installation            ║
╠══════════════════════════════════════════════════════════╣
║                                                          ║
║  INSTALLATION:                                           ║
║  1. Move PadelEngine.app to your Applications folder    ║
║     or ~/Applications                                   ║
║                                                          ║
║  2. First run - remove quarantine attribute:            ║
║     xattr -cr /path/to/PadelEngine.app                  ║
║                                                          ║
║  3. Double-click PadelEngine.app to start               ║
║                                                          ║
║  WHAT IT DOES:                                           ║
║  • Starts backend server (port 8000)                    ║
║  • Starts frontend dev server (port 5173)               ║
║  • Opens your default browser to the app                ║
║  • Shows notification when ready                        ║
║                                                          ║
║  TO STOP:                                                ║
║  • Quit the terminal window that opens                  ║
║  • Or press Ctrl+C in the terminal                      ║
║                                                          ║
║  LOGIN CREDENTIALS:                                      ║
║  Email: demo@padelengine.com                            ║
║  Password: demo123                                      ║
║                                                          ║
╚══════════════════════════════════════════════════════════╝
README

echo ""
echo "╔══════════════════════════════════════════════════════════╗"
echo "║  ✓ PadelEngine Mac App created successfully!            ║"
echo "╠══════════════════════════════════════════════════════════╣"
echo "║  LOCATION: $BUILD_DIR"
echo "╠══════════════════════════════════════════════════════════╣"
echo "║  NEXT STEPS:                                             ║"
echo "║                                                          ║"
echo "║  1. Test the app:                                        ║"
echo "║     $APP_DIR/Contents/MacOS/PadelEngine                 ║"
echo "║                                                          ║"
echo "║  2. Create DMG installer:                                ║"
echo "║     cd $BUILD_DIR                                       ║"
echo "║     hdiutil create -volname \"PadelEngine\" \\                ║"
echo "║       -srcfolder \"PadelEngine.app\" \\                       ║"
echo "║       -ov -format UDZO PadelEngine.dmg                  ║"
echo "║                                                          ║"
echo "║  3. Install: Move PadelEngine.app to Applications       ║"
echo "║                                                          ║"
echo "║  4. First run may require:                               ║"
echo "║     xattr -cr PadelEngine.app                           ║"
echo "╚══════════════════════════════════════════════════════════╝"
