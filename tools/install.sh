#!/bin/sh
# Link this repo's FusionTouch add-in into Fusion's AddIns folder.
set -eu
REPO="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$HOME/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/FusionTouch"
mkdir -p "$(dirname "$DEST")"
ln -sfn "$REPO/FusionTouch" "$DEST"
echo "Linked: $DEST -> $REPO/FusionTouch"
echo "In Fusion: Utilities > Add-Ins > Scripts and Add-Ins > Add-Ins tab > FusionTouch > Run"
