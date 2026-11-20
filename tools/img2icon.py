#!/usr/bin/env python3
"""Convertit une image (PNG/JPG, taille quelconque) en icône 32x32 du firmware.

Format : 32x32 pixels, 1 octet/pixel (index dans une palette de 256 couleurs
RGB565) + palette de 256 entrées par icône. Index 0 = fond (devient le fond
noir de l'écran).

Le script :
  1. charge l'image et l'adapte à 32x32 (contain / cover / stretch),
  2. détecte le fond : canal alpha (transparence) sinon couleur des coins
     (ou --bg RRGGBB pour forcer),
  3. quantifie les pixels "non fond" sur --k couleurs max (défaut 255),
  4. écrit dans src/icons.h : icon_<name>[1024] + icon_<name>_pal[256]
     (blocs marqués, idempotent — et PRÉSERVÉS par tools/gen_icons.py,
     ils remplacent automatiquement la version procédurale du même nom),
  5. affiche un aperçu ASCII + la palette, et peut sauvegarder un aperçu PNG.

La palette est EMBARQUÉE dans l'icône : rien à coller dans src/main.c.

Usage :
    python3 tools/img2icon.py logo.png --name whatsapp
    python3 tools/img2icon.py logo.png --name tchap --bg 000000 --k 32
    python3 tools/img2icon.py logo.png --name rocket --fit contain
    python3 tools/img2icon.py logo.png --name signal --preview /tmp/aper.png
"""

import argparse
import os
import re
from collections import Counter

from PIL import Image

SIZE = 32          # icône 32x32
SS = 3             # sur-échantillonnage (32*SS avant lissage BOX)
DEFAULT_OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "src", "icons.h")


# ---------------------------------------------------------------- encodage
def rgb565(r, g, b):
    return ((r >> 3) & 0x1F) << 11 | ((g >> 2) & 0x3F) << 5 | ((b >> 3) & 0x1F)


def rgb565_to_888(v):
    r5 = (v >> 11) & 0x1F
    g6 = (v >> 5) & 0x3F
    b5 = v & 0x1F
    return (r5 << 3 | r5 >> 2, g6 << 2 | g6 >> 4, b5 << 3 | b5 >> 2)


def encode(grid):
    """grid : 32 lignes x 32 valeurs (0..255) → 1024 octets (1 octet/pixel)."""
    out = []
    for row in grid:
        out += [v & 0xFF for v in row]
    return out


def palette565(centers):
    """centers : liste de (rgb888, v565) → palette 256 RGB565, index 0 = fond."""
    pal = [0x0000]
    for (_rgb, v) in centers:
        pal.append(v)
    while len(pal) < 256:
        pal.append(0x0000)
    return pal


def c_blocks(name, data, pal):
    lines = ["const u8 icon_%s[1024] = {" % name]
    for i in range(0, len(data), 16):
        lines.append("    " + ", ".join("0x%02X" % b for b in data[i:i + 16]) + ",")
    lines.append("};")
    lines.append("")
    lines.append("const u16 icon_%s_pal[256] = {" % name)
    for i in range(0, len(pal), 8):
        lines.append("    " + ", ".join("0x%04X" % b for b in pal[i:i + 8]) + ",")
    lines.append("};")
    return "\n".join(lines)


# ---------------------------------------------------------------- couleurs
def detect_bg(img_rgba):
    """Couleur de fond = couleur la plus fréquente parmi les 4 coins."""
    w, h = img_rgba.size
    corners = [img_rgba.getpixel((x, y))[:3]
               for x, y in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
    return Counter(corners).most_common(1)[0][0]


def kmeans(pixels, k, iters=25, seed=12345):
    """k-means simple sur une liste de (r,g,b) → k centres."""
    import random
    random.seed(seed)
    if not pixels:
        return []
    distinct = sorted(set(pixels))
    if k >= len(distinct):
        return distinct[:]
    # init : k couleurs distinctes espacées (déterministe)
    step = len(distinct) / k
    centers = [distinct[int(i * step)][:] for i in range(k)]
    for _ in range(iters):
        clusters = [[] for _ in range(k)]
        for p in pixels:
            i = min(range(k), key=lambda i: sum(
                (a - b) ** 2 for a, b in zip(p, centers[i])))
            clusters[i].append(p)
        for i in range(k):
            if clusters[i]:
                n = len(clusters[i])
                centers[i] = tuple(sum(c[j] for c in clusters[i]) // n
                                   for j in range(3))
    return centers


def quantize(fg, k):
    """fg : liste de (r,g,b) 8 bits → liste de (couleur888, valeur565),
    ≤ k entrées (max 255), dominante en premier.

    La dédoublonnage se fait dans l'espace d'affichage (RGB565) : l'écran ne
    distingue que ces couleurs, donc deux tons 8 bits identiques en 565
    n'ont qu'à partager un seul index de palette."""
    if not fg:
        return []
    k = min(k, 255)
    freq565 = Counter(rgb565(*p) for p in fg)
    distinct = sorted(freq565, key=lambda v: -freq565[v])
    if len(distinct) <= k:
        return [(rgb565_to_888(v), v) for v in distinct]
    # trop de couleurs : k-means en 8 bits, puis dédoublonnage en 565
    centers = kmeans(fg, k)
    counts = Counter()
    for p in fg:
        i = min(range(len(centers)), key=lambda i: sum(
            (a - b) ** 2 for a, b in zip(p, centers[i])))
        counts[i] += 1
    order = sorted(range(len(centers)), key=lambda i: -counts[i])
    out, seen = [], set()
    for i in order:
        v = rgb565(*centers[i])
        if v in seen:
            continue
        seen.add(v)
        out.append((centers[i], v))
    return out


def is_bg(px_rgb, bg, thresh):
    return (abs(px_rgb[0] - bg[0]) <= thresh
            and abs(px_rgb[1] - bg[1]) <= thresh
            and abs(px_rgb[2] - bg[2]) <= thresh)


# ---------------------------------------------------------------- pipeline
def to_grid(img_rgba, fit, bg, bg_thresh, k, use_alpha, no_bg):
    w, h = img_rgba.size
    # adaptation à la taille (sur-échantillonnage pour l'anti-crénelage)
    big = SIZE * SS
    if fit == "stretch":
        scaled = img_rgba.resize((big, big), Image.LANCZOS)
    else:
        if fit == "cover":
            s = max(big / w, big / h)
        else:  # contain
            s = min(big / w, big / h)
        nw, nh = max(1, round(w * s)), max(1, round(h * s))
        scaled = img_rgba.resize((nw, nh), Image.LANCZOS)
        if fit == "cover":
            x0, y0 = (nw - big) // 2, (nh - big) // 2
            scaled = scaled.crop((x0, y0, x0 + big, y0 + big))
        else:
            canvas = Image.new("RGBA", (big, big), (0, 0, 0, 0))
            canvas.paste(scaled, ((big - nw) // 2, (big - nh) // 2))
            scaled = canvas
    # lissage BOX → 32x32
    small = scaled.resize((SIZE, SIZE), Image.BOX)

    px = small.load()

    def is_fond(x, y):
        r, g, b, a = px[x, y]
        if use_alpha and a < 128:
            return True   # transparence : toujours respectée
        if not no_bg and not use_alpha and is_bg((r, g, b), bg, bg_thresh):
            return True
        return False

    fg = []
    for y in range(SIZE):
        for x in range(SIZE):
            if not is_fond(x, y):
                r, g, b, a = px[x, y]
                fg.append((r, g, b))

    centers = quantize(fg, k)   # [(rgb888, v565), ...]
    refs = [c[0] for c in centers]
    grid = []
    for y in range(SIZE):
        row = []
        for x in range(SIZE):
            r, g, b, a = px[x, y]
            if is_fond(x, y):
                row.append(0)
                continue
            if not refs:
                row.append(0)
                continue
            # plus proche centre → index 1..len(centers)
            i = min(range(len(refs)), key=lambda i: sum(
                (v - c) ** 2 for v, c in zip((r, g, b), refs[i])))
            row.append(i + 1)
        grid.append(row)
    return grid, centers


# ---------------------------------------------------------------- sortie
def write_icons(path, name, blocks):
    """Insère/remplace le bloc icon_name dans le fichier d'icônes (idempotent)."""
    block = ("/* >>> icon_%s (généré par tools/img2icon.py) >>> */\n" % name
             + blocks + "\n" + "/* <<< icon_%s <<< */\n" % name)

    if os.path.exists(path):
        content = open(path, encoding="utf-8").read()
    else:
        content = ("/* icônes 32x32, 1 octet/pixel, palette 256 couleurs */\n"
                   "#ifndef __ICONS_H\n#define __ICONS_H\n"
                   "#include <stdint.h>\n"
                   "typedef unsigned char u8;\n")
    # retire un éventuel bloc existant pour ce nom (img2icon ou gen_icons,
    # format actuel 1024/_pal et ancien 64)
    content = re.sub(
        r"/\* >>> icon_%s \(généré.*?<<< icon_%s <<< \*/\n?" % (name, name),
        "", content, flags=re.S)
    content = re.sub(
        r"const u8 icon_%s\[(64|1024)\] = \{[^;]*\};\n?" % name, "", content)
    content = re.sub(
        r"const u16 icon_%s_pal\[256\] = \{[^;]*\};\n?" % name, "", content)
    content = content.rstrip("\n")
    if content.endswith("#endif"):
        body, tail = content[:-len("#endif")], "#endif\n"
    else:
        body, tail = content + "\n", "#endif\n"
    content = body + "\n" + block + "\n" + tail
    open(path, "w", encoding="utf-8").write(content)


def ascii16(grid):
    """aperçu compact 16x16 (un char par bloc 2x2, 1re couleur non-fond)."""
    chars = "0123456789ABCDEFGHIJKLMNO"
    out = []
    for y in range(0, SIZE, 2):
        row = []
        for x in range(0, SIZE, 2):
            v = 0
            for dy in range(2):
                for dx in range(2):
                    if grid[y + dy][x + dx] != 0:
                        v = grid[y + dy][x + dx]
                        break
                if v:
                    break
            row.append(chars[min(v, 15)])
        out.append("".join(row))
    return out


def preview(grid, centers, save_png=None):
    print("\n-- aperçu 16x16 compact (.=fond, chiffres/lettres=index couleur) --")
    for line in ascii16(grid):
        print("  " + line)
    shown = centers[:16]
    print("\n-- palette (%d couleurs, 1=dominante …) --" % len(centers))
    for i, (rgb, v) in enumerate(shown, start=1):
        print("  index %3d : RGB(%3d,%3d,%3d)  →  0x%04X"
              % (i, rgb[0], rgb[1], rgb[2], v))
    if len(centers) > 16:
        print("  … +%d autres" % (len(centers) - 16))
    print("\n-- la palette est embarquée dans l'icône : rien à coller dans main.c --")

    if save_png:
        # aperçu sur fond noir, 4x (128x128), pixels aplanis
        S = 4
        img = Image.new("RGB", (SIZE * S, SIZE * S), (0, 0, 0))
        px = img.load()
        cols = [(0, 0, 0)] + [c[0] for c in centers]
        for y, row in enumerate(grid):
            for x, idx in enumerate(row):
                c = cols[idx] if idx < len(cols) else (255, 0, 255)
                for dy in range(S):
                    for dx in range(S):
                        px[x * S + dx, y * S + dy] = c
        img.save(save_png)
        print("\n🖼 aperçu sauvegardé : %s" % save_png)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image", help="fichier image (PNG/JPG)")
    ap.add_argument("--name", required=True, help="nom de l'icône (ex: whatsapp)")
    ap.add_argument("--out", default=DEFAULT_OUT,
                    help="fichier d'icônes à écrire (défaut src/icons.h)")
    ap.add_argument("--bg", help="couleur de fond à ignorer, RRGGBB (sinon auto)")
    ap.add_argument("--bg-thresh", type=int, default=48,
                    help="seuil de similarité au fond (défaut 48)")
    ap.add_argument("--k", type=int, default=255,
                    help="nb max de couleurs 1..255 (défaut 255)")
    ap.add_argument("--fit", choices=["contain", "cover", "stretch"],
                    default="cover", help="adaptation à 32x32 (défaut cover)")
    ap.add_argument("--no-alpha", action="store_true",
                    help="ignorer le canal alpha et utiliser la détection du fond")
    ap.add_argument("--no-bg", action="store_true",
                    help="aucun fond à retirer : toute l'image est l'icône "
                         "(logos pleine surface, ex. carré arrondi bleu Signal)")
    ap.add_argument("--preview", metavar="PNG",
                    help="sauvegarde un aperçu 128x128 (fond noir) dans ce fichier")
    args = ap.parse_args()
    args.name = re.sub(r"[^a-z0-9_]", "_", args.name.lower())

    img = Image.open(args.image)
    img_rgba = img.convert("RGBA")
    # transparence réelle = au moins un pixel d'alpha < 255 (après conversion,
    # ce qui couvre aussi les PNG colormap "P" avec canal tRNS)
    use_alpha = (not args.no_alpha) and img_rgba.getchannel("A").getextrema()[0] < 255
    if args.bg:
        bg = tuple(int(args.bg[i:i + 2], 16) for i in (0, 2, 4))
    else:
        bg = detect_bg(img_rgba)
    print("fond détecté/forcé : RGB%s%s" % (tuple(bg),
          " (alpha utilisé)" if use_alpha else " (détection couleur)"))

    grid, centers = to_grid(img_rgba, args.fit, bg, args.bg_thresh,
                            max(1, min(255, args.k)), use_alpha, args.no_bg)
    if not centers:
        print("⚠ aucun pixel au premier plan : icône vide")
    data = encode(grid)
    pal = palette565(centers)
    write_icons(args.out, args.name, c_blocks(args.name, data, pal))
    preview(grid, centers, save_png=args.preview)
    print("\n✔ écrit dans %s (icon_%s[1024] + icon_%s_pal[256])"
          % (os.path.relpath(args.out), args.name, args.name))
    print("  → gen_icons.py préserve cette icône et ne recrée pas la version")
    print("    procédurale du même nom : aucun doublon possible.")


if __name__ == "__main__":
    main()
