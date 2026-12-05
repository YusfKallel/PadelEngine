# PadelEngine for Windows

The Electron installer bundles the desktop UI, Python runtime and backend packages, PostgreSQL, and the local CV model files. It does not require Python or Docker to be installed on the computer where the app is used. User data and the local database are stored under the Windows user profile.

## Build the offline installer

On the Windows build computer, install Node.js 20+ and the Python Launcher. Then run `setup-windows.ps1`. The build downloads the pinned Python and PostgreSQL runtimes and Python packages, then creates `frontend/release/PadelEngine Setup 0.0.0.exe`.

## Install and run

Run `PadelEngine Setup 0.0.0.exe`, finish setup, and open PadelEngine from the Start menu. The app starts its local database and backend automatically. Registration and local video analysis work without Docker or a network connection. YouTube, RTMP, and other remote video sources still need network access.

The installer is large because it includes the inference libraries and model weights.
