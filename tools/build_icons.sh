#!/bin/sh
# Régénère src/icons.h : icônes procédurales (generic/plus) + icônes image
# (tchap, whatsapp, rocket, signal, rainbow, phone) depuis src/icon/.
#
# Les sources sont dans src/icon/ (PNG). Ce script est le SEUL moyen de
# régénérer les icônes : les versions procédurales des services n'existent
# plus dans gen_icons.py. Relancer ce script est idempotent.
#
#   sh tools/build_icons.sh
#
set -e
cd "$(dirname "$0")/.."

# 1) base procédurale (cloche générique + croix) — préserve les blocs image
python3 tools/gen_icons.py src/icons.h

# 2) icônes issues des images src/icon/
python3 tools/img2icon.py src/icon/tchap.png    --name tchap
python3 tools/img2icon.py src/icon/whatsapp.png --name whatsapp
python3 tools/img2icon.py src/icon/rocket.png   --name rocket
python3 tools/img2icon.py src/icon/signal.png   --name signal --no-bg
python3 tools/img2icon.py src/icon/rainbow.png  --name rainbow
python3 tools/img2icon.py src/icon/phone.png    --name phone

echo
echo "✔ src/icons.h régénéré : 6 icônes image (src/icon/) + generic/plus"
