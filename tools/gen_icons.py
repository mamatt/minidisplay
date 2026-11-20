#!/usr/bin/env python3
"""Génère les icônes procédurales 32x32 du firmware.

Format : 32x32 pixels, 1 octet/pixel (index palette) + palette 256 entrées
RGB565 par icône. Index 0 = fond d'écran (transparent / noir).

Les icônes issues d'images (créées par tools/img2icon.py, blocs marqués
"/* >>> icon_X (généré par tools/img2icon.py) >>> */") sont PRÉSERVÉES lors
de la régénération et remplacent les versions procédurales du même nom :
on peut relancer ce script dans n'importe quel ordre sans rien perdre.
"""

import os
import re

W = H = 32
BG = 0  # index "transparent" (fond d'écran)
PAL_SIZE = 256


def new_icon():
    return [[BG] * W for _ in range(H)]


def set_px(img, x, y, c):
    if 0 <= x < W and 0 <= y < H:
        img[y][x] = c


def fill_rect(img, x0, y0, x1, y1, c):
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            set_px(img, x, y, c)


def round_rect(img, x0, y0, x1, y1, r, c):
    fill_rect(img, x0 + r, y0, x1 - r, y1, c)
    fill_rect(img, x0, y0 + r, x1, y1 - r, c)
    fill_rect(img, x0 + r, y0, x1 - r, y0 + r - 1, c)
    fill_rect(img, x0 + r, y1 - r + 1, x1 - r, y1, c)
    # coins
    for (cx, cy) in ((x0 + r, y0 + r), (x1 - r, y0 + r), (x0 + r, y1 - r), (x1 - r, y1 - r)):
        for y in range(cy - r, cy + r + 1):
            for x in range(cx - r, cx + r + 1):
                dx, dy = x - cx, y - cy
                if dx * dx + dy * dy <= r * r:
                    set_px(img, x, y, c)


def disk(img, cx, cy, r, c):
    for y in range(H):
        for x in range(W):
            dx, dy = x - cx, y - cy
            if dx * dx + dy * dy <= r * r:
                set_px(img, x, y, c)


def circle_ring(img, cx, cy, r, c):
    for y in range(H):
        for x in range(W):
            dx, dy = x - cx, y - cy
            d2 = dx * dx + dy * dy
            if (r - 1) * (r - 1) < d2 <= r * r + (r // 2):
                set_px(img, x, y, c)


def draw_glyph(img, glyph, ox, oy, scale, c):
    """glyph: liste de 7 lignes de 5 chars '1'/'0'."""
    for gy, row in enumerate(glyph):
        for gx, ch in enumerate(row):
            if ch == '1':
                for dy in range(scale):
                    for dx in range(scale):
                        set_px(img, ox + gx * scale + dx, oy + gy * scale + dy, c)


# ---------- glyphes 5x7 ----------
GLYPH_T = [
    "11111",
    "00100",
    "00100",
    "00100",
    "00100",
    "00100",
    "00100",
]
GLYPH_M = [
    "10001",
    "11011",
    "10101",
    "10101",
    "10001",
    "10001",
    "10001",
]
GLYPH_R = [
    "11110",
    "10001",
    "10001",
    "11110",
    "10100",
    "10010",
    "10001",
]
GLYPH_PHONE = [
    "01110",
    "10001",
    "10000",
    "01000",
    "00100",
    "00010",
    "01110",
]


def icon_tchap():
    img = new_icon()
    disk(img, 15, 15, 15, 1)                    # cercle bleu marine (idx 1)
    disk(img, 15, 15, 12, 2)                    # fond blanc (idx 2)
    draw_glyph(img, GLYPH_T, 8, 5, 3, 3)        # T rouge (idx 3)
    return img


def icon_rainbow():
    img = new_icon()
    circle_ring(img, 15, 15, 15, 1)             # anneau rouge
    circle_ring(img, 15, 15, 10, 2)             # anneau orange
    circle_ring(img, 15, 15, 5, 3)              # anneau bleu
    return img


def icon_whatsapp():
    img = new_icon()
    disk(img, 15, 15, 15, 1)                    # disque vert (idx 1)
    round_rect(img, 6, 6, 25, 21, 5, 2)         # bulle blanche
    fill_rect(img, 7, 21, 9, 23, 2)             # queue de la bulle
    set_px(img, 7, 24, 2)
    draw_glyph(img, GLYPH_PHONE, 11, 8, 2, 1)   # combiné vert
    return img


def icon_rocket():
    img = new_icon()
    round_rect(img, 0, 0, 31, 31, 8, 1)         # fond orange
    draw_glyph(img, GLYPH_R, 8, 4, 4, 2)        # R blanc
    return img


def icon_signal():
    img = new_icon()
    round_rect(img, 0, 0, 31, 31, 8, 1)         # fond bleu (idx 1)
    round_rect(img, 6, 6, 25, 21, 4, 2)         # bulle blanche (idx 2)
    fill_rect(img, 7, 21, 9, 23, 2)             # queue de la bulle
    return img


def icon_generic():
    img = new_icon()
    fill_rect(img, 14, 1, 17, 3, 1)             # bouton
    disk(img, 15, 15, 10, 1)                    # dôme
    fill_rect(img, 5, 15, 25, 24, 1)            # flancs
    fill_rect(img, 3, 24, 28, 27, 1)            # lèvre
    disk(img, 15, 29, 2, 1)                     # langue
    return img


def icon_plus():
    img = new_icon()
    fill_rect(img, 13, 5, 18, 26, 1)            # vertical
    fill_rect(img, 5, 13, 26, 18, 1)            # horizontal
    return img


def encode(img):
    """32x32, 1 octet/pixel (8 bits), ligne par ligne → 1024 octets."""
    out = []
    for row in img:
        out += [v & 0xFF for v in row]
    while len(out) < W * H:
        out.append(0)
    return out


def palette565(colors):
    """colors : RGB565 pour les indices 1..N → palette complète 256
    (index 0 = 0x0000 = fond d'écran)."""
    pal = [0x0000] + [c & 0xFFFF for c in colors]
    while len(pal) < PAL_SIZE:
        pal.append(0x0000)
    return pal[:PAL_SIZE]


IMG_BLOCK_RE = re.compile(
    r"/\* >>> icon_(\w+) \(généré par tools/img2icon\.py\) >>> \*/"
    r".*?/\* <<< icon_\1 <<< \*/\n?", re.S)


def load_img_blocks(path):
    """Retourne {nom: bloc} des icônes image présentes dans le fichier."""
    if not os.path.exists(path):
        return {}
    content = open(path, encoding="utf-8").read()
    return {m.group(1): m.group(0) for m in IMG_BLOCK_RE.finditer(content)}


if __name__ == "__main__":
    import sys
    icons = {
        "tchap": (icon_tchap(), (0x001F, 0xFFFF, 0xF800)),      # marine, blanc, rouge
        "rainbow": (icon_rainbow(), (0xF800, 0xFC00, 0x041F)),  # rouge, orange, bleu
        "whatsapp": (icon_whatsapp(), (0x0770, 0xFFFF)),
        "rocket": (icon_rocket(), (0xFC07, 0xFFFF)),
        "signal": (icon_signal(), (0x3F7E, 0xFFFF)),            # bleu Signal, bulle blanche
        "generic": (icon_generic(), (0xFFE0,)),                 # cloche jaune
        "plus": (icon_plus(), (0xFFFF,)),                       # croix blanche
    }
    outpath = sys.argv[1] if len(sys.argv) > 1 else None
    img_blocks = load_img_blocks(outpath) if outpath else {}

    if outpath:
        out = open(outpath, "w")
        out.write("/* généré par tools/gen_icons.py — icônes 32x32, 1 octet/pixel,\n"
                  "   palette 256 couleurs RGB565 (index 0 = fond d'écran) */\n")
        out.write("#ifndef __ICONS_H\n#define __ICONS_H\n#include <stdint.h>\n")
        out.write("typedef unsigned char u8;\n\n")
    else:
        out = sys.stdout

    for name, (img, pal) in icons.items():
        if name in img_blocks:
            continue  # remplacée par une icône issue d'une image
        data = encode(img)
        assert len(data) == 1024
        out.write("/* %s: pal = [BG, " % name +
                  ", ".join("0x%04X" % p for p in pal) + " ] */\n")
        out.write("const u8 icon_%s[1024] = {\n" % name)
        for i in range(0, len(data), 16):
            out.write("    " + ", ".join("0x%02X" % b for b in data[i:i + 16]) + ",\n")
        out.write("};\n\n")
        p565 = palette565(pal)
        out.write("const u16 icon_%s_pal[256] = {\n" % name)
        for i in range(0, len(p565), 8):
            out.write("    " + ", ".join("0x%04X" % b for b in p565[i:i + 8]) + ",\n")
        out.write("};\n\n")
        if not outpath:
            print("-- %s --" % name)
            for row in img:
                print("  " + "".join(
                    "." if c == 0 else "123456789ABCDEF"[min(c, 16) - 1] for c in row))
            print()

    for name in sorted(img_blocks):
        out.write(img_blocks[name])
    if outpath:
        out.write("#endif\n")
        out.close()
        print("écrit :", outpath)
        if img_blocks:
            print("icônes image préservées :", ", ".join(sorted(img_blocks)))
