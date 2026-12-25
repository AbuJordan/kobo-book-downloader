#!/usr/bin/env bash
set -euo pipefail

VENV_PATH="${1:-$HOME/.kobodl-venv}"

if [ ! -x "$VENV_PATH/bin/python" ]; then
  echo "Creating virtual environment at $VENV_PATH..."
  python3 -m venv "$VENV_PATH"
fi

"$VENV_PATH/bin/python" -m pip install --upgrade pip
"$VENV_PATH/bin/python" -m pip install -e ".[gui]" pyinstaller

echo "Building KoboDownloader.app..."
"$VENV_PATH/bin/python" -m PyInstaller --noconfirm kobodl-gui-macos.spec

echo "Creating dist/KoboDownloader-macos.zip..."
(cd dist && ditto -c -k --sequesterRsrc --keepParent KoboDownloader.app KoboDownloader-macos.zip)

echo ""
echo "Build complete! Output: dist/KoboDownloader-macos.zip"
