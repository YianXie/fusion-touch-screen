#!/bin/sh
# Link this repo's FusionTouch add-in into Fusion's AddIns folder.
set -eu
REPO="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$HOME/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/FusionTouch"
if [ -e "$DEST" ] && [ ! -L "$DEST" ]; then
    echo "Refusing to install: $DEST already exists and is not a symlink." >&2
    echo "It may be an older copy of the add-in. Move or delete it, then run this again." >&2
    exit 1
fi
mkdir -p "$(dirname "$DEST")"
ln -sfn "$REPO/FusionTouch" "$DEST"
echo "Linked: $DEST -> $REPO/FusionTouch"
echo "In Fusion: Utilities > Add-Ins > Scripts and Add-Ins > Add-Ins tab > FusionTouch > Run"
