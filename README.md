# MiniDisplay — Longan Nano + notifications

Écran mini 160x80 (ST7735S) branché sur une **Sipeed Longan Nano**
(GD32VF103CBT6) qui affiche en direct les **messages non lus** :
services **Ferdium** (Tchap, openRainbow, WhatsApp, Rocket),
**Signal**, et le reste des notifications GNOME (icône cloche),
avec une grande icône 32x32 par slot.

Fond noir : une colonne de 32 px par slot, l'icône n'est affichée
**que quand il y a des non-lus** (compteur 16x32 en dessous).

```
┌─────────┬─────────┬─────────┬─────────┬─────────┐
│  [Tchap]│ [Rainbow]│ [WhatsApp]│ [Rocket]│  [ + ]  │
│    2    │    ·    │    1    │    ·    │    5    │
└─────────┴─────────┴─────────┴─────────┴─────────┘
   (· = aucune notification → colonne noire)
```

Le **slot 5** est un slot spécial, son icône selon le contenu
(priorité croix > Signal > cloche) :
- `+` (croix blanche) s'il reste d'autres services Ferdium non suivis
  (Gmail, Slack, …) ;
- icône **Signal** (bleu + bulle blanche) s'il y a des non-lus Signal ;
- **cloche** (jaune) pour toutes les autres apps non filtrées ;
- compteur = somme des trois (plafonné à 99).

## Fonctionnement

```
notifs GNOME (Ferdium/Signal/autres) ─┐
fenêtre focus (AT-SPI) ───────────────┴► host/ferdium_display.py ──USB CDC──► carte ──► LCD
                                           (Python/D-Bus/AT-SPI)       /dev/ttyACM0
```

- **Compteurs** : chaque notification GNOME incrémente le compteur
  correspondant (Ferdium → son service, Signal → slot Signal,
  autres apps → slot cloche) — sauf si tu lis déjà ce service
  (voir « Non-lus » ci-dessous).
- **Filtre** : les notifications dont le nom d'app ou le titre contient
  un mot-clé de `host/filtres.txt` sont ignorées (mises à jour,
  firmwares, …) — fichier éditable, une règle par ligne.
- **Non-lus = « arrivé alors que tu ne lisais pas »** : une notification
  d'un service ne compte que si tu n'es pas en train de lire ce service.
  Quand la fenêtre Ferdium est **au premier plan** et affiche l'onglet du
  service, les notifs de ce service sont **ignorées** (tu les lis) et son
  compteur est remis à 0 ; dès que tu quittes la fenêtre, le comptage
  reprend. Idem en focalisant la fenêtre de l'app concernée (Signal, ou
  une app avec des non-lus génériques).
- **LED verte** : 3 clignotements (200 ms) à l'arrivée d'une notif,
  reste allumée tant qu'il y a des non-lus, éteinte sinon.
- **LED rouge** (RGB PC13) : toujours éteinte (réservée).

> Les compteurs repartent de zéro au démarrage du script hôte ou de la
> carte (pas de persistance) : affichage « temps réel ».

## Protocole série (115200 8N1, /dev/ttyACM0)

Lignes terminées par `\n`, venant de l'hôte vers la carte :

| Commande          | Effet                                        |
|-------------------|----------------------------------------------|
| `N <service> <n>` | compteur du service Ferdium (0..99)          |
| `S <n>`           | compteur Signal (0..99)                      |
| `G <n>`           | compteur générique (autres apps)             |
| `P <n>`           | compteur des autres services Ferdium         |
| `A <service>`     | service actif : zéro (`Signal` accepté)      |
| `C`               | remet tous les compteurs à zéro              |

Services Ferdium reconnus (insensible à la casse) : `Tchap`,
`openRainbow`, `WhatsApp`, `Rocket`. Tout autre service Ferdium
(« Notification from Gmail » par exemple) compte dans `P`.

Pour tester à la main :
```sh
echo "N Tchap 5" > /dev/ttyACM0
echo "S 2" > /dev/ttyACM0
echo "G 3" > /dev/ttyACM0
echo "P 1" > /dev/ttyACM0
echo "A Tchap" > /dev/ttyACM0
echo "C" > /dev/ttyACM0
```

## Firmware

Projet PlatformIO (platform `gd32v`, board `sipeed-longan-nano`,
framework `gd32vf103-sdk`). Le projet est **autonome** : les libs
`lcd`, `usbcdc`, `systick` (`lib/`) et les headers (`include/`) sont
copiés dans le repo.

> **Crédit** : ces libs et `src/system_gd32vf103.c` sont empruntés au
> projet **LnLcdProc** (USB CDC ACM + driver ST7735S pour la même
> puce) ; seul le firmware applicatif (`src/main.c`, `src/icons.h`) et
> l'hôte sont spécifiques à ce projet.

```sh
export PATH=$HOME/.platformio/penv/bin:$PATH
pio run                 # build → .pio/build/sipeed-longan-nano/firmware.bin
```

Points critiques (ne pas « nettoyer ») :
- `src/system_gd32vf103.c` : version **96 MHz** (copie du repo LnLcdProc).
  Le framework propose 108 MHz mais `usb_rcu_config()` ne gère que
  48/72/96 MHz → à 108 MHz la carte ne répond pas au SETUP USB.
- `src/gd32vf103_it.c` : les ISR (USB, TIMER2, wake-up) sont
  indispensables, sinon 1er interrupt USB → trap → mort.
- `src/icons.h` est **généré** : `python3 tools/gen_icons.py src/icons.h`
  (icônes 32x32, 1 octet/pixel + palette 256 couleurs RGB565 par icône,
  index 0 = fond d'écran). Les icônes issues d'images (blocs marqués
  `>>> icon_X`) sont **préservées** par `gen_icons.py` : on peut relancer
  les deux outils dans n'importe quel ordre sans rien perdre.

### Flash (mode DFU)

1. Carte branchée en USB, **maintenir BOOT**, presser **RESET**,
   relâcher BOOT. Le device bascule de `28e9:018a` (CDC) à
   `28e9:0189` (DFU).
2. `pio run -t upload`
3. Presser **RESET** pour démarrer le nouveau firmware.

L'usbcdc garde les descripteurs VID/PID `28e9:018a` → les règles udev
existantes (`/etc/udev/rules.d/9*-longan-nano*.rules`) continuent de
s'appliquer.

## Hôte

```sh
python3 host/ferdium_display.py
```

Dépendances : `python3-dbus`, `python3-gi` (Atspi, GLib), `pyserial`.

Le script :
- intercepte les appels D-Bus `org.freedesktop.Notifications.Notify`
  (via un `dbus-monitor` enfant) et ne retient que ceux destinés au
  propriétaire du nom (l'appel d'origine, pas les relais du shell) ;
- route chaque notification : Ferdium → service (« Notification from
  <Service> »), app dont le nom contient « signal » → slot Signal,
  sinon → slot générique, sauf si filtrée par `host/filtres.txt` ;
- détecte le focus via AT-SPI (état **`ACTIVE`** de la frame, pas
  `FOCUSED` qui n'est jamais posé sous Wayland) : la frame Ferdium
  (« Ferdium - <Service> - … ») donne à la fois l'onglet affiché et si
  la fenêtre est au premier plan. Une notif du service dont l'onglet est
  affiché **et focusé** est ignorée (tu le lis) et son compteur remis à
  0 ; les autres apps (Signal, génériques) sont zéroées quand leur
  fenêtre est focusée ;
- envoie l'état sur le port CDC (debounce 250 ms), port détecté
  dynamiquement entre `ttyACM0` et `ttyACM3`. Au démarrage et à chaque
  (re)connexion il laisse ~0,4 s au CDC pour être prêt puis renvoie
  l'état **complet** (`C` + tous les compteurs) — un simple `C` envoyé
  trop tôt est perdu et l'affichage reste figé sur un vieux compteur.

### Service systemd (user)

L'hôte tourne en service user, démarré à la session graphique :

```sh
systemctl --user status|start|stop|restart minidisplay.service
journalctl --user -u minidisplay.service -f     # log en direct
```

Installation :

```sh
install -m 644 systemd/minidisplay.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now minidisplay.service
```

Unité `~/.config/systemd/user/minidisplay.service`
(copy dans le repo : `systemd/minidisplay.service`) :

```ini
[Unit]
Description=MiniDisplay — notifications GNOME → carte Longan Nano
After=graphical-session.target dbus.socket
Wants=dbus.socket
PartOf=graphical-session.target          # arrêté au logout

[Service]
Type=simple
ExecStart=/usr/bin/python3 /home/lecorre-m/Local/Applications/minidisplay/ferdium_display.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=graphical-session.target
```

> **Deux copies du script** : `host/ferdium_display.py` (source de dev,
> dans ce repo) et `/home/lecorre-m/Local/Applications/minidisplay/`
> (celle que le service exécute). Après un edit dans `host/`, recopier :
> `cp host/ferdium_display.py host/filtres.txt ~/Local/Applications/minidisplay/`
> puis `systemctl --user restart minidisplay.service`.
>
> Un `restart` (et tout redémarrage) renvoie `C` : l'affichage repart de
> zéro. C'est aussi le moyen rapide d'effacer un compteur résiduel.

### Personnaliser

- **Filtre** : éditer `host/filtres.txt` (une règle par ligne,
  insensible à la casse, correspondance dans le nom d'app ou le titre).
- **Nouveau service Ferdium** : l'ajouter dans `SERVICES`
  (`host/ferdium_display.py`) + une ligne dans `svc[]` (`src/main.c`,
  avec `icon_<name>` + `icon_<name>_pal`) + une icône
  (`tools/img2icon.py` depuis le logo, ou `tools/gen_icons.py` en
  version procédurale). Sinon il est compté automatiquement dans le
  slot « + ».

### Générer une icône à partir d'une image

`tools/img2icon.py` convertit n'importe quelle image (PNG/JPG, taille
quelconque) en icône 32x32 de la carte : 1 octet/pixel (index de palette)
+ palette 256 couleurs RGB565 **embarquée** avec l'icône. Le fond (canal
alpha transparent, ou couleur détectée sur les coins) devient l'index 0
= fond noir de l'écran. Les couleurs distinctes sont conservées telles
quelles (≤ 255) ; au-delà, k-means.

```sh
# 1) convertir l'image (aperçu ASCII + palette affichés, PNG agrandi optionnel)
python3 tools/img2icon.py mon_logo.png --name whatsapp \
    --preview /tmp/whatsapp_apercu.png

# options utiles :
#   --bg RRGGBB     forcer la couleur de fond à ignorer (sinon : transparence
#                   alpha ou détection sur les coins)
#   --bg-thresh N   seuil de similarité au fond (défaut 48, monter si du fond
#                   reste, baisser si le contour est grignoté)
#   --k N           nb max de couleurs 1..255 (défaut 255)
#   --fit contain|cover|stretch   (défaut cover : remplit 32x32 en coupant)
#   --no-alpha      ignorer la transparence et traiter le fond comme couleur
#   --no-bg         aucun fond à retirer (logo pleine surface, ex. Signal)
```

Le script écrit directement dans `src/icons.h` (idempotent) :
`icon_<name>[1024]` + `icon_<name>_pal[256]`, dans un bloc marqué
`>>> icon_<name> (généré par tools/img2icon.py)`.

2. **Rien à coller** : la palette est embarquée, `src/main.c` n'a pas
   à changer (sauf nouveau service → ligne dans `svc[]`). Si une icône
   procédurale du même nom existait dans `tools/gen_icons.py`, elle est
   automatiquement remplacée : `gen_icons.py` préserve les blocs image
   et ne recrée pas la version procédurale (aucun doublon possible).
3. **Build + flash** :
   ```sh
   pio run && pio run -t upload   # en mode DFU (voir plus haut)
   ```

Les 5 icônes actuelles (Tchap, openRainbow, WhatsApp, Rocket.Chat,
Signal) proviennent de logos officiels convertis ainsi ; les sources sont
à retrouver dans `/tmp/opencode/logos/` si besoin. La cloche (générique)
et la croix (+) restent procédurales (`tools/gen_icons.py`).
