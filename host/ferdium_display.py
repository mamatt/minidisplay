#!/usr/bin/env python3
"""MiniDisplay — hôte : compte les notifications et les envoie à la carte.

Écoute :
  1. les notifications GNOME (dbus-monitor, org.freedesktop.Notifications/Notify)
     - les notifs transitoires (hint D-Bus "transient", messages d'info que
       GNOME fait disparaître seul : Énergie, …) ne sont pas comptées
     - Ferdium ("Notification from <Service>") → slots Tchap/openRainbow/
       WhatsApp/Rocket ; tout autre service Ferdium → slot spécial ("+")
     - Signal → slot spécial (icône Signal)
     - autres applications → slot spécial (icône cloche), sauf si filtrées
       par host/filtres.txt (mises à jour, firmwares, …)
  2. la fenêtre focus (AT-SPI)
     - titre Ferdium "Ferdium - <Service> - ..." → service actif zéro
     - fenêtre Signal ou d'une app avec des notifs génériques → zéro

Envoie sur /dev/ttyACM0 (USB CDC de la carte Longan Nano) :
  N <service> <count>   (Tchap, openRainbow, WhatsApp, Rocket)
  S <count>             Signal
  G <count>             génériques (autres apps)
  P <count>             autres services Ferdium
  A <service>           service actif (zéro)
  R <0|1>               alerte appel openRainbow (grande icône + téléphone
                          + LED rouge clignotante)
  C                     remet tout à zéro
"""

# Marqueurs du body des notifications forgees par la recette
# openRainbow (Ferdium) quand un appel sonne (voir webview.js).
CALL_START_PREFIX = "APPEL: "
CALL_END_PREFIX = "APPEL FINI"

import os
import re
import signal
import subprocess
import sys
import threading
import time

import gi

gi.require_version("GLib", "2.0")
gi.require_version("Atspi", "2.0")
from gi.repository import GLib, Atspi  # noqa: E402

import dbus.mainloop.glib  # noqa: E402
import dbus  # noqa: E402

# bus de session : si l'environnement ne le fournit pas (service systemd),
# on le dérive de l'UID
os.environ.setdefault(
    "DBUS_SESSION_BUS_ADDRESS",
    f"unix:path=/run/user/{os.getuid()}/bus",
)

dbus.mainloop.glib.threads_init()
dbus.set_default_main_loop(dbus.mainloop.glib.DBusGMainLoop())

SERIAL_PORTS = [f"/dev/ttyACM{i}" for i in range(4)]
BAUD = 115200
# Les 4 services Ferdium qui ont un slot fixe (slots 0..3)
SERVICES = {"Tchap", "openRainbow", "WhatsApp", "Rocket"}
# Tout autre service Ferdium (Gmail, Slack, …) → slot spécial avec icône "+"
SIGNAL_APPS = ("signal",)          # app_name contenant l'un de ces mots
DEBOUNCE_MS = 250
TITLE_POLL_MS = 500

# Filtre : mots-clés (insensible à la casse) ignorés dans app_name ou summary.
# Fichier éditable : host/filtres.txt (une règle par ligne, # = commentaire)
FILTER_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "filtres.txt")
DEFAULT_FILTERS = [
    "update", "updates", "mise à jour", "mises à jour",
    "firmware", "packagekit", "unattended", "snap",
]

MATCH_RULE = (
    "type='method_call',"
    "interface='org.freedesktop.Notifications',"
    "member='Notify'"
)


def match_service(name):
    """Retourne le nom normalisé si name est un service connu, sinon None."""
    for known in SERVICES:
        if name.lower() == known.lower():
            return known
    return None


class Serial:
    def __init__(self):
        self.ser = None
        self.last_err = 0.0

    def open(self):
        """Tente d'ouvrir le port (ttyACM0..3). Retourne True si ouvert."""
        if self.ser is not None:
            return True
        import serial

        for port in SERIAL_PORTS:
            try:
                self.ser = serial.Serial(port, BAUD, timeout=1)
                self.ser.reset_input_buffer()
                print(f"[serial] connecté sur {port}", flush=True)
                return True
            except Exception as e:
                last_err = e
        now = time.monotonic()
        if now - self.last_err > 5:
            print(f"[serial] aucun port : {last_err} (je réessaie…)", flush=True)
            self.last_err = now
        return False

    def send(self, line):
        if self.ser is None:
            self.open()
        if self.ser is not None:
            try:
                self.ser.write((line + "\n").encode())
            except Exception as e:
                print(f"[serial] écriture : {e}", flush=True)
                self.close()
        else:
            print(f"[serial] envoi impossible : {line!r}", flush=True)

    def close(self):
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None

    def is_stale(self):
        """True si le port connecté n'existe plus (carte réinitialisée /
        ré-enumérée sous un autre numéro ttyACMx)."""
        if self.ser is None:
            return False
        port = getattr(self.ser, "port", None)
        return not (port and os.path.exists(port))


class DbusMonitor:
    """Écoute les appels Notify via un processus dbus-monitor."""

    STR_RE = re.compile(r'^string "((?:[^"\\]|\\.)*)"\s*$')
    HINT_RE = re.compile(r'dict entry\(\s*string "([^"]+)"\s+variant\s+int32 (\d+)\s*\)')

    def __init__(self, on_notify):
        self.on_notify = on_notify  # (app_name, summary, body, dest, hints)
        self._restart()

    def _restart(self):
        self.proc = subprocess.Popen(
            ["dbus-monitor", "--session", MATCH_RULE],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        threading.Thread(target=self._read, daemon=True).start()

    DEST_RE = re.compile(r"destination=([^\s;]+)")
    TRANSIENT_RE = re.compile(
        r"^variant\s+(?:int32 (\d+)|byte (\d+)|boolean (\w+))\s*$")

    @staticmethod
    def _process_block(lines):
        """Extraire (app_name, summary, body, transient) d'un bloc Notify.

        transient : True/False si le hint "transient" est présent,
        None sinon. Renvoie None si le bloc est incomplet."""
        strings = []
        for ln in lines:
            m = DbusMonitor.STR_RE.match(ln)
            if m:
                s = m.group(1)
                s = s.replace('\\"', '"').replace("\\\\", "\\")
                strings.append(s)
                if len(strings) == 4:  # app_name, app_icon, summary, body
                    break
        if len(strings) < 4:
            return None
        transient = None
        for i, ln in enumerate(lines):
            if ln == 'string "transient"' and i + 1 < len(lines):
                m = DbusMonitor.TRANSIENT_RE.match(lines[i + 1])
                if m:
                    vals = [v for v in m.groups() if v is not None]
                    transient = any(v in ("1", "true") for v in vals)
                break
        app_name, _icon, summary, body = strings
        return app_name, summary, body, transient

    def _read(self):
        buf = None       # lignes du bloc Notify en cours (ou None)
        dest = None
        while True:
            try:
                line = self.proc.stdout.readline()
            except (ValueError, OSError):
                break
            if not line:
                # dbus-monitor fermé → relance
                time.sleep(1)
                GLib.idle_add(self._restart)
                break
            line = line.strip()
            is_notify = line.startswith("method call") \
                and "member=Notify" in line
            if is_notify:
                if buf is not None:
                    self._emit(buf, dest)   # bloc précédent terminé
                buf = [line]
                m = self.DEST_RE.search(line)
                dest = m.group(1) if m else None
            elif buf is not None:
                if line.startswith(("method call", "signal ",
                                    "method return")):
                    # autre message → le bloc Notify est terminé
                    self._emit(buf, dest)
                    buf, dest = None, None
                    continue
                buf.append(line)

    def _emit(self, buf, dest):
        parsed = self._process_block(buf)
        if parsed is None:
            return
        app_name, summary, body, transient = parsed
        GLib.idle_add(self.on_notify, app_name, summary, body, dest,
                      bool(transient))


class App:
    def __init__(self):
        self.serial = Serial()
        self.counts = {s: 0 for s in SERVICES}  # compteurs absolus
        self.sent = {s: 0 for s in SERVICES}    # dernier état envoyé à la carte
        self.signal_n = 0          # compteur Signal
        self.sent_signal = 0
        self.other = 0             # autres services Ferdium (slot "+")
        self.sent_other = 0
        self.generic = {}          # app_name → count (slot cloche)
        self.sent_gen = 0
        self.active = None          # service fixe focusé (ou None)
        self.active_name = None     # nom brut de l'onglet focusé (ex "Gmail")
        self.rainbow_call = False   # alerte appel Rainbow active ?
        self.sent_call = False      # dernier état R envoyé à la carte
        self.send_timer = None
        self.running = True
        self.filters = self._load_filters()
        # nom unique du propriétaire de org.freedesktop.Notifications
        # (on ne compte que l'appel d'origine, pas les relais internes)
        self.notif_owner = self._get_notif_owner()

    # ---------- filtre configurable ----------
    def _load_filters(self):
        try:
            with open(FILTER_FILE, encoding="utf-8") as f:
                rules = [ln.strip().lower() for ln in f
                         if ln.strip() and not ln.strip().startswith("#")]
        except FileNotFoundError:
            rules = list(DEFAULT_FILTERS)
            print(f"[filtre] {FILTER_FILE} introuvable : "
                  f"filtres par défaut ({len(rules)} règles)", flush=True)
        print(f"[filtre] {len(rules)} règles actives", flush=True)
        return rules

    def is_filtered(self, app_name, summary):
        a = app_name.lower()
        s = summary.lower()
        return any(r in a or r in s for r in self.filters)

    def _get_notif_owner(self):
        try:
            obj = dbus.SessionBus().get_object(
                "org.freedesktop.DBus", "/org/freedesktop/DBus")
            iface = dbus.Interface(obj, "org.freedesktop.DBus")
            return str(iface.GetNameOwner("org.freedesktop.Notifications"))
        except Exception as e:
            print(f"[dbus] GetNameOwner : {e}", flush=True)
            return None

    def on_owner_changed(self, name, _old_owner, _new_owner):
        # signal NameOwnerChanged(string name, string old, string new)
        if str(name) == "org.freedesktop.Notifications":
            self.notif_owner = self._get_notif_owner()
            print(f"[dbus] propriétaire notifs : {self.notif_owner}", flush=True)

    # ---------- notifications GNOME ----------
    def on_notify(self, app_name, summary, body, dest, transient=False):
        if self.notif_owner and dest != self.notif_owner:
            return  # relais interne du shell, pas l'appel d'origine
        if transient:
            # notification transitoire (hint D-Bus "transient") : message
            # d'information que GNOME fait disparaître tout seul (Énergie,
            # chargeur, …) → ce n'est pas un non-lu, on ne compte pas.
            print(f"[transient] non comptée : {app_name!r} — {summary!r}",
                  flush=True)
            return
        if self.is_filtered(app_name, summary):
            print(f"[filtre] ignorée : {app_name!r} — {summary!r}", flush=True)
            return
        app_l = app_name.lower()
        if "ferdium" in app_l:
            m = re.match(r"^notification from\s+(.+)$",
                         summary.strip(), re.IGNORECASE)
            if not m:
                return  # autre type de notification Ferdium (relance, erreur…)
            name = m.group(1).strip()
            # --- notifications forgées par la recette openRainbow :
            #     alerte appel Rainbow (ne compte pas comme non-lu)
            if name.lower() == "openrainbow":
                if body.startswith(CALL_START_PREFIX):
                    caller = body[len(CALL_START_PREFIX):].strip()
                    self.set_call_alert(True, caller)
                    return
                if body.startswith(CALL_END_PREFIX):
                    self.set_call_alert(False, "fin d'appel")
                    return
            # l'onglet de ce service est focusé : l'utilisateur le lit,
            # ce n'est pas un non-lu → on ne compte pas
            if self.active_name and \
                    name.lower() == self.active_name.lower():
                print(f"[notif] Ferdium/{name} ignorée (onglet focusé)",
                      flush=True)
                return
            svc = match_service(name)
            if svc is not None:
                self.counts[svc] += 1
                print(f"[notif] {svc} → {self.counts[svc]}", flush=True)
            else:
                self.other += 1
                print(f"[notif] Ferdium/{name} → slot + : {self.other}",
                      flush=True)
        elif any(k in app_l for k in SIGNAL_APPS):
            self.signal_n += 1
            print(f"[notif] Signal → {self.signal_n}", flush=True)
        else:
            self.generic[app_name] = self.generic.get(app_name, 0) + 1
            print(f"[notif] générique {app_name} → "
                  f"total {sum(self.generic.values())}", flush=True)
        self.schedule_send()

    # ---------- alerte appel Rainbow ----------
    def set_call_alert(self, active, reason=""):
        """Mette à jour l'état d'alerte appel et pousse R <0|1> à la carte."""
        if active == self.rainbow_call:
            return
        self.rainbow_call = active
        self.serial.send("R 1" if active else "R 0")
        self.sent_call = active
        print(f"[appel] openRainbow alerte {'ON' if active else 'OFF'}"
              + (f" ({reason})" if reason else ""), flush=True)

    # ---------- fenêtre focus (service actif → zéro) ----------
    def poll_title(self):
        if not self.running:
            return False
        try:
            focused = self._focused_app()
            # la fenêtre Ferdium est-elle VRAIMENT focusée (pas juste ouverte) ?
            # → on lit l'état ACTIVE de la frame Ferdium (fiable sous Wayland)
            frame = self._ferdium_frame()
            ferdium_focused = False
            title = None
            if frame is not None:
                ss = frame.get_state_set()
                ferdium_focused = bool(
                    ss and ss.contains(Atspi.StateType.ACTIVE))
                title = frame.get_name()
            # 1) fenêtre Ferdium : "Ferdium - <Service> - ..."
            if title:
                parts = title.split(" - ")
                if len(parts) >= 2:
                    name = parts[1].strip()
                    svc = match_service(name)
                    # on ne considère un service comme "lu" que si la
                    # fenêtre Ferdium est focusée ET affiche cet onglet
                    if ferdium_focused and self.active_name != name:
                        self.active_name = name
                        self.active = svc
                        if svc:
                            print(f"[titre] service actif (focus) : {svc}",
                                  flush=True)
                            self.serial.send(f"A {svc}")
                            self.counts[svc] = 0
                            # focus openRainbow : l'utilisateur voit l'appel
                            # → on lève l'alerte (au cas où la fin d'appel
                            # n'aurait pas été détectée)
                            if svc == "openRainbow" and self.rainbow_call:
                                self.set_call_alert(False, "focus openRainbow")
                            self.schedule_send()
                        elif self.other > 0:
                            # autre service Ferdium (Gmail, …) : on l'a lu
                            print(f"[titre] Ferdium/{name} lu, slot + remis à 0",
                                  flush=True)
                            self.other = 0
                            self.schedule_send()
                    # la fenêtre n'est plus focusée → plus rien de "lu"
                    if not ferdium_focused and self.active_name is not None:
                        self.active_name = None
                        self.active = None
            # 2) app Signal focusée → zéro
            if (focused and "signal" in focused.lower()
                    and self.signal_n > 0):
                print(f"[focus] Signal, compteur remis à 0", flush=True)
                self.signal_n = 0
                self.schedule_send()
            # 3) app du pool générique focusée → zéro
            if focused:
                f = focused.lower()
                for app in list(self.generic):
                    if self.generic[app] > 0 and (
                            f in app.lower() or app.lower() in f):
                        print(f"[focus] {app}, compteur remis à 0",
                              flush=True)
                        self.generic[app] = 0
                        self.schedule_send()
        except Exception as e:
            print(f"[atspi] {e}", flush=True)
        return True

    def _focused_app(self):
        # Sous Wayland, l'état FOCUSED n'est jamais posé sur les frames ;
        # c'est l'état ACTIVE qui indique la fenêtre au premier plan.
        desktop = Atspi.get_desktop(0)
        for i in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(i)
            if not app:
                continue
            for j in range(app.get_child_count()):
                win = app.get_child_at_index(j)
                if not win or win.get_role_name() != "frame":
                    continue
                ss = win.get_state_set()
                if ss and ss.contains(Atspi.StateType.ACTIVE):
                    return app.get_name() or ""
        return None

    def _ferdium_frame(self):
        """Renvoie la frame AT-SPI de la fenêtre Ferdium (ou None).

        Le titre (onglet actif) et l'état de focus (ACTIVE) se lisent tous
        deux sur cette frame. Sous Wayland, l'état FOCUSED n'est jamais posé
        mais ACTIVE bascule correctement quand la fenêtre est focusée.
        """
        desktop = Atspi.get_desktop(0)
        for i in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(i)
            if not app:
                continue
            if "ferdium" in (app.get_name() or "").lower():
                for j in range(app.get_child_count()):
                    win = app.get_child_at_index(j)
                    if win and win.get_role_name() == "frame":
                        return win
        return None

    # ---------- (ré)ouverture du port ----------
    def _sync_card(self):
        """Renvoyer l'état complet à la carte (clear + tous les compteurs)."""
        self.serial.send("C")
        for svc in SERVICES:
            self.serial.send(f"N {svc} {self.counts[svc]}")
            self.sent[svc] = self.counts[svc]
        gen_total = sum(self.generic.values())
        self.serial.send(f"S {self.signal_n}")
        self.sent_signal = self.signal_n
        self.serial.send(f"G {gen_total}")
        self.sent_gen = gen_total
        self.serial.send(f"P {self.other}")
        self.sent_other = self.other
        self.serial.send("R 1" if self.rainbow_call else "R 0")
        self.sent_call = self.rainbow_call

    def _sync_card_delayed(self):
        self._sync_card()
        print("[serial] état resynchronisé", flush=True)
        return False

    def _reopen(self):
        # carte réinitialisée / ré-enumérée : le port connecté a disparu
        if self.serial.is_stale():
            print("[serial] port perdu, je me reconnecte…", flush=True)
            self.serial.close()
        if self.serial.ser is None and self.serial.open():
            # la carte vient (re)devenir disponible : on laisse le temps au
            # CDC d'être prêt, puis on renvoie l'état complet
            GLib.timeout_add(400, self._sync_card_delayed)
            print("[serial] carte (re)connectée, resynchronisation…",
                  flush=True)
        return True

    # ---------- envoi débounce ----------
    def schedule_send(self):
        if self.send_timer is not None:
            GLib.source_remove(self.send_timer)
        self.send_timer = GLib.timeout_add(DEBOUNCE_MS, self._flush)

    def _flush(self):
        self.send_timer = None
        for svc in SERVICES:
            if self.counts[svc] != self.sent[svc]:
                self.serial.send(f"N {svc} {self.counts[svc]}")
                self.sent[svc] = self.counts[svc]
        if self.signal_n != self.sent_signal:
            self.serial.send(f"S {self.signal_n}")
            self.sent_signal = self.signal_n
        gen_total = sum(self.generic.values())
        if gen_total != self.sent_gen:
            self.serial.send(f"G {gen_total}")
            self.sent_gen = gen_total
        if self.other != self.sent_other:
            self.serial.send(f"P {self.other}")
            self.sent_other = self.other
        return False

    def stop(self, *args):
        self.running = False
        if self.loop is not None:
            self.loop.quit()

    def run(self):
        self.loop = GLib.MainLoop()
        # surveiller les changements de propriétaire du daemon de notifs
        bus = dbus.SessionBus()
        bus.add_signal_receiver(
            self.on_owner_changed,
            signal_name="NameOwnerChanged",
            dbus_interface="org.freedesktop.DBus",
            bus_name="org.freedesktop.DBus",
            path="/org/freedesktop/DBus",
        )
        # réinitialiser la carte au démarrage : on ouvre le port, on laisse
        # le temps au CDC d'être prêt, puis on renvoie l'état complet
        if self.serial.open():
            time.sleep(0.4)
            self._sync_card()

        try:
            Atspi.init()
        except Exception as e:
            print(f"[atspi] init : {e} (je réessaie au polling)", flush=True)
        DbusMonitor(self.on_notify)
        GLib.timeout_add(TITLE_POLL_MS, self.poll_title)
        # réouverture périodique du port si la carte n'est pas branchée
        GLib.timeout_add(2000, self._reopen)

        self.loop.run()


if __name__ == "__main__":
    app = App()
    signal.signal(signal.SIGINT, app.stop)
    signal.signal(signal.SIGTERM, app.stop)
    print(f"MiniDisplay : ports={SERIAL_PORTS}, services={sorted(SERVICES)}", flush=True)
    app.run()
