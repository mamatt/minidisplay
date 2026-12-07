# AGENTS.md — guide pour les agents IA

MiniDisplay : petite carte **Longan Nano (GD32VF103CBT6) + LCD ST7735S 160x80**
branchée USB qui affiche les notifications **GNOME** d'un hôte Linux
(5 slots de 32 px : Tchap / openRainbow / WhatsApp / Rocket + slot spécial
Signal/cloche/croix), avec LED verte (non-lus) et **alerte appel openRainbow**
(plein écran Rainbow + téléphone pulsant + LED rouge).

Le projet est **autonome** (libs vendées dans `lib/`), basé sur LnLcdProc
(crédit dans le README).

## Structure

```
src/main.c             firmware : LCD, USB CDC, protocole, alerte appel, LEDs
src/icons.h            icônes 32x32 (1 octet/pixel + palette RGB565) — GÉNÉRÉ
src/icon/*.png         SOURCES des icônes (tchap, rainbow, whatsapp, rocket,
                       signal, phone) — c'est ici qu'on change une icône
src/system_gd32vf103.c shadow OBLIGATOIRE : horloge 96 MHz (voir pièges)
lib/                   lcd / usbcdc / systick (vendu)
host/ferdium_display.py   hôte : D-Bus + AT-SPI → USB (source de vérité)
host/filtres.txt       mots-clés de notifs à ignorer
tools/build_icons.sh   SEUL moyen de régénérer src/icons.h
tools/img2icon.py      image → icône (blocs marqués, idempotent)
tools/gen_icons.py     icônes procédurales restantes (generic/plus) SEULEMENT
systemd/minidisplay.service   service systemd user de l'hôte
```

## Build et flash (firmware)

```sh
export PATH="$HOME/.platformio/penv/bin:$PATH"
pio run                  # build incrémental ~0,5 s
# flash en DFU : maintenir BOOT + presser RESET → device 28e9:0189 →
pio run -t upload        # puis RESET pour démarrer
```

- Ne **pas** reflasher sans la demande explicite de l'utilisateur.
- La carte en mode normal expose 4 ports CDC `/dev/ttyACM0..3` (numéro
  variable) — **détection dynamique obligatoire**, jamais de port codé en
  dur côté hôte. `sudo` : jamais.

## Protocole série (hôte → carte, 115200, lignes terminées \n)

| cmd            | effet |
|----------------|-------|
| `N <service> <count>` | compteur d'un service Ferdium (Tchap, openRainbow, WhatsApp, Rocket) |
| `S <count>`    | Signal (slot spécial) |
| `G <count>`    | génériques / autres apps (slot cloche) |
| `P <count>`    | autres services Ferdium (slot « + ») |
| `A <service>`  | service actif → zéro + mise en avant |
| `R <0\|1>`     | alerte appel openRainbow ON/OFF (plein écran + LED rouge) |
| `C`            | tout remettre à zéro (y compris l'alerte) |

Slot spécial : priorité croix (P) > Signal (S) > cloche (G).
La carte clignote la LED verte 3×200 ms à chaque arrivée de notif
(détection interne : total des non-lus en augmentation).

## Hôte

- Source : `host/ferdium_display.py`. **Copie production** :
  `/home/lecorre-m/Local/Applications/minidisplay/ferdium_display.py`
  (chemin dur dans le service) → après modification : `cp` puis
  `systemctl --user restart minidisplay.service`.
- Log : `journalctl --user -u minidisplay.service -f`.
- Notifications GNOME : parse des appels `Notify` via un subprocess
  `dbus-monitor` (hints inclus, ex. `transient`). Les **notifs
  transitoires (hint `transient`) ne sont pas comptées**.
- Non-lus : focus détecté via **AT-SPI**, état `ACTIVE` de la frame
  (fiable sous Wayland ; `FOCUSED` n'est jamais posé). Titre Ferdium :
  `Ferdium - <Service> - ...` ; format des notifs Ferdium :
  `Notification from <Service>`.
- Un `systemctl --user restart` envoie `C` puis un resync complet :
  **tout resync hôte renvoie `R 0`** — une alerte `R 1` envoyée à la main
  (test) sera levée par le prochain resync. C'est normal.

## Alerte appel openRainbow

Détection dans la **recette Ferdium** (pas via AT-SPI : seul
`application > frame` est exposé, pas le contenu Chromium) :

- `~/.config/Ferdium/recipes/dev/openrainbow/webview.js` — détecte
  `.extCallNotification` OU `[id*="answerPhone"]` (apparaît à la sonnerie,
  disparaît à la fin ; couvre appels externes + internes), numéro dans
  `.extCallNotif__origin`, et forge
  `notify-send -a Ferdium "Notification from openRainbow" "APPEL: <num>"`
  / `"APPEL FINI"` → hôte → `R 1` / `R 0`.
- Log webview : `/tmp/opencode/rainbow_call.log`.
- **Après tout changement de `webview.js` : redémarrage complet de
  Ferdium** (Ctrl+R ne ré-injecte PAS le script).
- Écran d'alerte : Rainbow 64×64 + « ... » + téléphone 24×24 **pulse par
  atténuation** (palette dérivée `phone_pal_dim`), seule la zone téléphone
  est rafraîchie (`phone_dirty` + `draw_alert_phone()`) — un redraw
  écran complet provoquait un flicker visible sur le Rainbow.
- LED rouge RGB (PC13, active basse) : clignotement 200 ms pendant l'appel,
  partagée avec le pulse via `red_state`. LED verte PA1. Rouge power DS1
  non contrôlable.
- Test manuel : envoyer `R 1` / `R 0` sur le port CDC.

## Icônes

- **Jamais d'icône procédurale pour les services** (choix utilisateur :
  « c'est toujours décevant ») — toujours de vraies images.
- Changer une icône : remplacer `src/icon/<name>.png` →
  `sh tools/build_icons.sh` → `pio run` → flash DFU.
  (`signal.png` se convertit avec `--no-bg` ; le `phone.png` doit rester
  **blanc** — noir invisible sur fond noir.)
- `src/icons.h` est 100 % généré ; ne jamais l'éditer à la main. Les
  blocs `>>> icon_<name> (généré par tools/img2icon.py) >>>` sont
  idempotents.

## Pièges connus

1. **96 MHz obligatoire** : `src/system_gd32vf103.c` est un shadow du SDK
   avec `__SYSTEM_CLOCK_96M_PLL_HXTAL` sélectionné. Avec 108 MHz, l'USB CDC
   devient **muet** (le build passe, la carte ne répond plus).
2. **`oledfont.h` : ne jamais l'inclure** (conflit de polices avec le
   driver LCD actuel).
3. **pkill/pgrep** : une commande shell contenant littéralement
   `ferdium_display.py` matche son propre shell et se tue. Séparer le kill
   et le lancement en deux commandes.
4. **cairosvg** : un SVG en fond transparent converti en mode `L` donne un
   faux « tout noir » — composer sur blanc pour apercevoir. venv :
   `/tmp/opencode/svgenv` (éphemère).
5. **python-dbus ancien** : `add_signal_receiver(...)` sans kwarg `sender`.
6. **AT-SPI** : erreurs `GetItems ... cache` sporadiques dans le journal =
   inoffensives (apps qui se ferment).

## Conventions

- Répondre en **français**.
- Commits en français, un commit par fonctionnalité/fix.
- Ne pas reflasher ni redémarrer le service sans le dire à l'utilisateur.
- Test d'affichage rapide : écrire directement sur `/dev/ttyACM0`
  (ex. `N Tchap 3`, `C` pour purger).
