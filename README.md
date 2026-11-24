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

## Alerte appel openRainbow

Quand un **appel openRainbow sonne** (externe ou interne), l'écran
passe en **mode alerte plein écran** : grand logo Rainbow (64x64) +
« … » + **téléphone qui sonne** à droite, et la **LED rouge** (RGB
PC13) **clignote en continu** (200 ms). Le téléphone **pulse blanc ↔
gris** au même rythme, mais **seule sa zone est rafraîchie** (pas de
flicker sur le logo). L'alerte reste active **jusqu'à la fin de
l'appel** (réponse, refus, ou fin) — ou dès que tu **focalises** la
fenêtre openRainbow (tu vois l'appel, l'alerte se lève).

La détection est faite **dans la webview openRainbow** (recette
Ferdium, `webview.js`) qui **forge une notification** à l'apparition /
à la disparition du panneau d'appel : l'hôte intercepte ces notifs et
pousse `R 1` / `R 0` à la carte.

```
sonnerie ─► webview.js forge notify-send "APPEL: <numéro>"
              ─► hôte détecte le préfixe ─► R 1 ─► écran alerte + LED rouge
fin d'appel (ou focus openRainbow) ─► "APPEL FINI" / focus ─► R 0 ─► écran normal
```

> **À faire après un changement de `webview.js`** : **redémarrer
> Ferdium** (Ctrl+R ne ré-injecte pas le script de la recette).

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
- **Notifs transitoires ignorées** : les notifications portées du hint
  D-Bus `transient` (messages d'information que GNOME fait disparaître
  tout seul : Énergie/chargeur, batterie, …) **ne sont pas comptées** —
  elles n'ont pas de fenêtre à focaliser pour être « lues » et finissaient
  par s'accumuler en non-lus éternels.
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
- **LED rouge** (RGB PC13) : **clignotement continu (200 ms) pendant
  l'alerte appel openRainbow**, éteinte sinon (le téléphone de l'alerte
  pulse au même rythme).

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
| `R <0\|1>`        | alerte appel openRainbow ON/OFF (plein écran + LED rouge) |
| `C`               | remet tous les compteurs à zéro **et** lève l'alerte (`R 0`) |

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
echo "R 1" > /dev/ttyACM0   # mode alerte appel (plein écran + LED rouge)
echo "R 0" > /dev/ttyACM0   # fin d'alerte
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
- **alerte appel openRainbow** : intercepte les notifications forgées
  par la recette openRainbow (voir ci-dessous) — body
  `APPEL: <numéro>` → `R 1`, `APPEL FINI` → `R 0`. Ces notifs **ne
  comptent pas** comme non-lus. Focaliser l'onglet openRainbow lève
  aussi l'alerte (filet de sécurité si la fin n'a pas été détectée).

### Recette Ferdium : détection d'appel (openRainbow)

La détection passe par la **webview openRainbow** (recette Ferdium
`dev/openrainbow`, `~/.config/Ferdium/recipes/dev/openrainbow/webview.js`),
pas par l'hôte : le contenu web de Chromium n'est **pas** exposé à
AT-SPI, seul le DOM (dans la webview) peut voir le panneau d'appel.

Le script :
- conserve le **badge de non-lus** existant
  (`span.conversation-cell__counter` → `Ferdi.setBadge`) ;
- **détecte la sonnerie** via l'apparition du panneau d'appel :
  `.extCallNotification` (panneau externe) **ou** `[id*="answerPhone"]`
  (bouton Accepter, générique → couvre aussi les appels internes).
  Ce panneau **apparaît au début de la sonnerie et disparaît à la fin**
  (réponse / refus / fin) ;
- lit le **numéro** appelant dans `.extCallNotif__origin`
  (ou `.ringingSupervised-cell__name` en secours) ;
- **forge une notification** `notify-send` à chaque transition :
  - début : `notify-send -a Ferdium "Notification from openRainbow"
    "APPEL: <numéro>"`
  - fin : `notify-send -a Ferdium "Notification from openRainbow"
    "APPEL FINI"`

  Le préfixe `Notification from openRainbow` fait router la notif vers
  l'hôte (comme une vraie notif Ferdium openRainbow). Ces notifs sont
  **visibles dans la barre GNOME** (volontaire) mais **ne comptent pas**
  comme non-lus côté hôte.
- log dans `/tmp/opencode/rainbow_call.log` (APPEL DEBUT/FIN + résultat
  `notify-send`).

> **Rechargement** : Ctrl+R dans Ferdium **ne ré-injecte pas** le script
> de la recette. Après un edit de `webview.js`, **redémarrer Ferdium**.

> **Signal faux écarté** : `.ringingSupervised-cell__container` est
> l'affichage persistant du « dernier appel » (présent en continu depuis
> le 1er appel, même sans sonnerie) → inutilisable pour détecter la
> sonnerie. Seul le panneau `.extCallNotification` / bouton Accepter
> marque réellement le début/fin de sonnerie.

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
  avec `icon_<name>` + `icon_<name>_pal`) + une icône : déposer le logo
  en `src/icon/<name>.png` puis régénérer avec `sh tools/build_icons.sh`
  (ou `tools/img2icon.py` directement, voir ci-dessous). Sinon il est
  compté automatiquement dans le slot « + ».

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

**Sources des icônes : `src/icon/`.** Les 6 icônes image (tchap,
whatsapp, rocket, signal, rainbow, phone) ont leur source PNG dans
`src/icon/`. **`sh tools/build_icons.sh` est le seul moyen de
régénérer `src/icons.h`** : il écrit d'abord la base procédurale
(cloche générique + croix, `tools/gen_icons.py`) puis convertit chaque
PNG de `src/icon/` (`signal` en `--no-bg`, les autres par transparence
alpha). Le script est idempotent — relancer ne change rien tant que les
sources ne bougent pas. Pour changer une icône : remplacer le PNG dans
`src/icon/`, relancer le script, puis build + flash.

2. **Rien à coller** : la palette est embarquée, `src/main.c` n'a pas
   à changer (sauf nouveau service → ligne dans `svc[]`).
3. **Build + flash** :
   ```sh
   pio run && pio run -t upload   # en mode DFU (voir plus haut)
   ```

Les icônes **Tchap, openRainbow, WhatsApp, Rocket.Chat, Signal** et le
**téléphone** (alerte appel) proviennent de logos/images officiels
convertis par `img2icon.py` ; leurs sources sont définitivement dans
`src/icon/`. La cloche (générique) et la croix (+) restent les seules
icônes procédurales (`tools/gen_icons.py`).

> Le **téléphone** et le **logo Rainbow** de l'alerte appel sont
> des images (pas procédurales) : le vrai logo openRainbow
> (`logo__rainbow.svg` de `web.openrainbow.com`, rendu 256 couleurs)
> et un téléphone-sonnerie 32x32 **inversé en blanc** (noir → invisible
> sur l'écran noir). Ils sont utilisés à la fois pour le slot openRainbow
> (écran normal) et l'écran d'alerte (téléphone redimensionné 24x24 +
> pulse d'atténuation, voir `src/main.c`).
