
/*!
    \file  main.c
    \brief MiniDisplay — affichage des messages non lus
           (Longan Nano GD32VF103CBT6 + LCD ST7735S 160x80)

    Protocole hôte (lignes terminées par '\n', via USB CDC /dev/ttyACM0) :
        N <service> <count>   compteur d'un service Ferdium
                             (Tchap, openRainbow, WhatsApp, Rocket)
        S <count>             compteurs Signal
        G <count>             compteurs génériques (autres applications)
        P <count>             compteur des AUTRES services Ferdium
        A <service>           service actif (zéro le compteur,
                             "Signal" accepté aussi)
        R <0|1>               alerte appel openRainbow : plein écran
                              (icône Rainbow 2x + téléphone qui sonne
                              + compteur) + LED rouge clignotante
        C                     remet tous les compteurs à zéro

    UI : fond noir, 5 colonnes de 32 px.
        Colonnes 0..3 : services Ferdium (icône + compteur si > 0).
        Colonne 4     : slot spécial —
                           icône "+" si P > 0 (autres services Ferdium),
                           sinon icône Signal si S > 0,
                           sinon cloche (générique) si G > 0,
                           compteur = S + G + P (plafonné à 99).
        Compteur : police 8x16 du driver grossie x2 (16x32 px).
*/

#include "gd32vf103.h"
#include "drv_usb_hw.h"
#include "cdc_acm_core.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include "lcd.h"
#include "icons.h"

/* police 8x16 du driver (définie dans lcd.o, voir oledfont.h) */
extern const u8 asc2_1608[1520];

/* USB part */
extern uint8_t packet_sent, packet_receive;
extern __IO uint32_t receive_length;
extern uint8_t usb_data_buffer[CDC_ACM_DATA_PACKET_SIZE];

usb_core_driver USB_OTG_dev =
{
    .dev = {
        .desc = {
            .dev_desc       = (uint8_t *)&device_descriptor,
            .config_desc    = (uint8_t *)&configuration_descriptor,
            .strings        = usbd_strings,
        }
    }
};

/* ----------------------------- UI -------------------------------- */

#define MAX_SERVICES 4      /* slots Ferdium fixes */
#define SLOT_W       32
#define ICON_SIZE    32     /* icône 32x32, 1 octet/pixel, palette 256 couleurs */
#define ICON_Y       4      /* icône 32x32 : y 4..35 */
#define COUNT_Y      42     /* compteur 16x32 : y 42..73 */
#define SCREEN_BG    BLACK
#define COUNT_COLOR  WHITE

typedef struct {
    const char *name;
    const u8   *icon;      /* 1024 octets : 32x32, 1 octet/pixel */
    const u16  *pal;       /* palette 256 entrées RGB565, [0] = fond écran */
    u8          count;     /* 0..99 */
    u8          active;
} service_t;

static service_t svc[MAX_SERVICES] = {
    { "Tchap",       icon_tchap,    icon_tchap_pal,    0, 0 },
    { "openRainbow", icon_rainbow,  icon_rainbow_pal,  0, 0 },
    { "WhatsApp",    icon_whatsapp, icon_whatsapp_pal, 0, 0 },
    { "Rocket",      icon_rocket,   icon_rocket_pal,   0, 0 },
};

/* Slot spécial (colonne 4) : Signal / générique / autres Ferdium */
static volatile u8 cnt_signal = 0;
static volatile u8 cnt_gen    = 0;
static volatile u8 cnt_other  = 0;

/* Alerte appel openRainbow : plein écran (grande icône + téléphone qui
 * sonne) + LED rouge clignotante, jusqu'à R 0 (fin d'appel ou focus). */
static volatile u8 call_alert = 0;
/* phase du clignotement rouge (0 = LED/icône éteinte, 1 = allumée) ;
   le téléphone de l'alerte est atténué quand red_state == 0 */
static u8 red_state = 0;
/* palette téléphone atténuée (gris foncé) pour le clignotement sans flicker */
static u16 phone_pal_dim[256];
static u8  phone_dim_init = 0;

static volatile u8 dirty = 1;
/* à re-éclater au prochain clignotement : seul le téléphone est rafraîchi
   (zone limitée), pas tout l'écran → pas de flicker sur le Rainbow */
static volatile u8 phone_dirty = 0;

/*!
    \brief dessine une icône 32x32 (1 octet/pixel) avec sa palette 256 couleurs
 */
static void draw_icon(u16 x, u16 y, const u8 *bmp, const u16 *pal)
{
    LCD_Address_Set(x, y, x + ICON_SIZE - 1, y + ICON_SIZE - 1);
    for (u16 i = 0; i < ICON_SIZE * ICON_SIZE; i++) {
        LCD_WR_DATA(pal[bmp[i]]);
    }
}

/*!
    \brief affiche un chiffre en 16x32 (police 8x16 du driver grossie x2)
    \note  asc2_1608 : 1 octet par ligne, bit 0 = pixel le plus à gauche
 */
static void draw_digit_big(u16 x, u16 y, u8 d, u16 color)
{
    LCD_Address_Set(x, y, x + 15, y + 31);
    for (u8 row = 0; row < 16; row++) {
        /* la table est indexée par (caractère - ' ') : '0' est à l'index 16 */
        u8 byte = asc2_1608[(u16)(d + 16) * 16 + row];
        for (u8 sy = 0; sy < 2; sy++) {
            for (u8 p = 0; p < 8; p++) {
                u16 col = (byte & (1u << p)) ? color : SCREEN_BG;
                for (u8 sx = 0; sx < 2; sx++) {
                    LCD_WR_DATA(col);
                }
            }
        }
    }
}

/*!
    \brief compteur sous l'icône (1 ou 2 chiffres, centré sur la colonne)
 */
static void draw_count(u16 x, u8 n)
{
    if (n > 9) {
        draw_digit_big(x, COUNT_Y, (u8)(n / 10), COUNT_COLOR);
        draw_digit_big(x + 16, COUNT_Y, (u8)(n % 10), COUNT_COLOR);
    } else {
        draw_digit_big(x + 8, COUNT_Y, n, COUNT_COLOR);
    }
}

/*!
    \brief affiche la colonne d'un service Ferdium (icône + compteur si non-lus)
 */
static void draw_slot(u8 i)
{
    u16 x = (u16)i * SLOT_W;

    if (svc[i].count == 0) {
        return;  /* rien à afficher : colonne noire */
    }

    draw_icon(x, ICON_Y, svc[i].icon, svc[i].pal);
    draw_count(x, svc[i].count);
}

/*!
    \brief slot spécial (colonne 4) : + / Signal / cloche
 */
static void draw_slot_special(void)
{
    u16 x = (u16)MAX_SERVICES * SLOT_W;
    u8 total = (u8)(cnt_signal + cnt_gen + cnt_other);
    const u8  *icon;
    const u16 *pal;

    if (cnt_other > 0) {
        icon = icon_plus;
        pal  = icon_plus_pal;
    } else if (cnt_signal > 0) {
        icon = icon_signal;
        pal  = icon_signal_pal;
    } else if (cnt_gen > 0) {
        icon = icon_generic;
        pal  = icon_generic_pal;
    } else {
        return;
    }

    if (total > 99) {
        total = 99;
    }
    draw_icon(x, ICON_Y, icon, pal);
    draw_count(x, total);
}

/*!
    \brief dessine une icône 32x32 à l'échelle s (s=2 → 64x64)
    \note  écriture dans le vrai ordre raster (ligne par ligne) : pour chaque
           ligne de sortie, on parcourt les colonnes source et on répète
           s fois chaque pixel. Écrire un bloc s×s en pixels consécutifs
           ferait « boucler » la ligne (fenêtre de largeur size, pas size×s).
 */
static void draw_icon_scaled(u16 x, u16 y, const u8 *bmp, const u16 *pal, u8 s)
{
    u16 size = (u16)(ICON_SIZE * s);
    LCD_Address_Set(x, y, x + size - 1, y + size - 1);
    for (u16 oy = 0; oy < size; oy++) {
        u16 sy = (u16)(oy / s);
        for (u16 sx = 0; sx < ICON_SIZE; sx++) {
            u16 col = pal[bmp[(u16)(sy * ICON_SIZE + sx)]];
            for (u8 k = 0; k < s; k++) {
                LCD_WR_DATA(col);
            }
        }
    }
}

/*!
    \brief dessine une icône 32x32 à une taille arbitraire w×h (voisin le plus proche)
 */
static void draw_icon_size(u16 x, u16 y, const u8 *bmp, const u16 *pal, u16 w, u16 h)
{
    LCD_Address_Set(x, y, x + w - 1, y + h - 1);
    for (u16 oy = 0; oy < h; oy++) {
        u16 sy = (u16)((oy * ICON_SIZE) / h);
        for (u16 ox = 0; ox < w; ox++) {
            u16 sx = (u16)((ox * ICON_SIZE) / w);
            LCD_WR_DATA(pal[bmp[sy * ICON_SIZE + sx]]);
        }
    }
}

static void draw_dot(u16 x, u16 y)
{
    LCD_Address_Set(x, y, x + 1, y + 1);
    LCD_WR_DATA(0xFFFF);
    LCD_WR_DATA(0xFFFF);
    LCD_WR_DATA(0xFFFF);
    LCD_WR_DATA(0xFFFF);
}

/* Alerte appel : logo Rainbow 2x (64x64) + « ... » + téléphone 24x24 centré
 * dans l'espace restant à droite du logo + compteur openRainbow (16x32)
 * à droite si > 0. 160 px = 64 (Rainbow) + espace (télé + points) + 32 (compteur) */
#define ALERT_RAINBOW_W 64  /* largeur du logo Rainbow (2x) */
#define ALERT_PHONE_W   24  /* taille du téléphone */

static void alert_phone_pos(u16 *px, u16 *py)
{
    u16 right = (svc[1].count > 0) ? 128 : 160;
    *px = ALERT_RAINBOW_W + (right - ALERT_RAINBOW_W - ALERT_PHONE_W) / 2;
    *py = 8 + (64 - ALERT_PHONE_W) / 2;  /* centré verticalement sur le bloc 64 px */
}

/* dessine SEULEMENT le téléphone (zone limitée → pas de flicker sur le
 * Rainbow) ; pleine luminosité quand la LED rouge est allumée, atténué sinon */
static void draw_alert_phone(void)
{
    if (!phone_dim_init) {
        for (int i = 0; i < 256; i++) {
            u16 v = icon_phone_pal[i];
            u16 r = ((v >> 11) & 0x1F) >> 2;
            u16 g = ((v >> 5) & 0x3F) >> 2;
            u16 b = (v & 0x1F) >> 2;
            phone_pal_dim[i] = (u16)((r << 11) | (g << 5) | b);
        }
        phone_dim_init = 1;
    }
    u16 px, py;
    alert_phone_pos(&px, &py);
    draw_icon_size(px, py, icon_phone,
                   red_state ? icon_phone_pal : phone_pal_dim,
                   ALERT_PHONE_W, ALERT_PHONE_W);
}

static void ui_draw_call_alert(void)
{
    u16 phone_x, phone_y;
    alert_phone_pos(&phone_x, &phone_y);

    draw_icon_scaled(0, 8, icon_rainbow, icon_rainbow_pal, 2);
    draw_alert_phone();

    /* 3 points « ... » centrés dans l'interstice logo/téléphone */
    u16 gap  = phone_x - ALERT_RAINBOW_W;
    u16 span = 14;  /* 3 points 2x2 espacés de 6 px */
    u16 dx   = ALERT_RAINBOW_W + (gap - span) / 2;
    u16 dy   = 8 + (64 - 2) / 2;  /* centre vertical du bloc (y=39..40) */
    for (u16 i = 0; i < 3; i++) {
        draw_dot(dx + i * 6, dy);
    }

    if (svc[1].count > 0) {
        draw_count(128, svc[1].count);  /* openRainbow = slot 1 */
    }
}

/*!
    \brief redessine tout l'écran (ou l'alerte appel si active)
 */
static void ui_draw(void)
{
    LCD_Clear(SCREEN_BG);
    if (call_alert) {
        ui_draw_call_alert();
        return;
    }
    for (u8 i = 0; i < MAX_SERVICES; i++) {
        draw_slot(i);
    }
    draw_slot_special();
}

/* --------------------------- protocole --------------------------- */

static int find_service(const char *name)
{
    for (u8 i = 0; i < MAX_SERVICES; i++) {
        if (0 == strcasecmp(svc[i].name, name)) {
            return (int)i;
        }
    }
    return -1;
}

static void set_count8(volatile u8 *p, int count)
{
    *p = (count > 99) ? 99 : (count < 0 ? 0 : (u8)count);
    dirty = 1;
}

/*!
    \brief nombre total de non-lus (4 services + Signal + générique + autres)
 */
static u32 total_unread(void)
{
    u32 total = (u32)cnt_signal + cnt_gen + cnt_other;
    for (u8 i = 0; i < MAX_SERVICES; i++) {
        total += svc[i].count;
    }
    return total;
}

/* LED verte : 3 clignotements (200 ms allumée / 200 ms éteinte)
 * à l'arrivée d'une notification, puis reste allumée tant qu'il
 * y a des non-lus (état normal géré par leds_update). */
#define BLINK_HALF_MS 200
static u8  blink_pending = 0;  /* clignotement à déclencher */
static u8  blink_left    = 0;  /* phases allumées restantes */
static u8  blink_on      = 0;  /* LED verte allumée en ce moment */
static u16 blink_ms      = 0;  /* temps écoulé dans la phase courante */

/* LED rouge : clignotement continu (200 ms) pendant l'alerte appel
   (red_state déclaré en haut, partagé avec l'affichage de l'alerte) */
static u16 red_ms    = 0;

static void process_line(char *line)
{
    u32 before = total_unread();

    /* N <service> <count> : met à jour le compteur Ferdium */
    if (line[0] == 'N' || line[0] == 'n') {
        char name[16];
        int count;
        if (2 == sscanf(line + 1, " %15s %d", name, &count)) {
            int i = find_service(name);
            if (i >= 0 && count >= 0) {
                svc[i].count = (count > 99) ? 99 : (u8)count;
                dirty = 1;
            }
        }
    }
    /* S <count> : Signal */
    else if (line[0] == 'S' || line[0] == 's') {
        int count;
        if (1 == sscanf(line + 1, " %d", &count)) {
            set_count8(&cnt_signal, count);
        }
    }
    /* G <count> : générique */
    else if (line[0] == 'G' || line[0] == 'g') {
        int count;
        if (1 == sscanf(line + 1, " %d", &count)) {
            set_count8(&cnt_gen, count);
        }
    }
    /* P <count> : autres services Ferdium */
    else if (line[0] == 'P' || line[0] == 'p') {
        int count;
        if (1 == sscanf(line + 1, " %d", &count)) {
            set_count8(&cnt_other, count);
        }
    }
    /* A <service> : service actif → zéro + mise en avant */
    else if (line[0] == 'A' || line[0] == 'a') {
        char name[16];
        if (1 == sscanf(line + 1, " %15s", name)) {
            int i = find_service(name);
            if (i >= 0) {
                for (u8 j = 0; j < MAX_SERVICES; j++) {
                    svc[j].active = (j == (u8)i);
                }
                svc[i].count = 0;
                dirty = 1;
            } else if (0 == strcasecmp(name, "Signal")) {
                cnt_signal = 0;
                dirty = 1;
            }
        }
    }
    /* R <0|1> : alerte appel openRainbow (plein écran + LED rouge) */
    else if (line[0] == 'R' || line[0] == 'r') {
        int on;
        if (1 == sscanf(line + 1, " %d", &on)) {
            call_alert = (on != 0);
            dirty = 1;
        }
    }
    /* C : tout remettre à zéro */
    else if (line[0] == 'C' || line[0] == 'c') {
        for (u8 j = 0; j < MAX_SERVICES; j++) {
            svc[j].count = 0;
            svc[j].active = 0;
        }
        cnt_signal = 0;
        cnt_gen = 0;
        cnt_other = 0;
        call_alert = 0;
        dirty = 1;
    }

    /* un compteur a augmenté → une notification est arrivée :
       déclenche les 3 clignotements de la LED verte */
    if (total_unread() > before) {
        blink_pending = 1;
    }
}

#define LINE_BUF_SIZE 48
static char line_buf[LINE_BUF_SIZE];
static u8 line_pos = 0;

/*!
    \brief alimente le parseur avec les octets reçus
 */
static void rx_feed(const u8 *data, u32 n)
{
    for (u32 i = 0; i < n; i++) {
        char c = (char)data[i];
        if (c == '\n' || c == '\r') {
            if (line_pos > 0) {
                line_buf[line_pos] = '\0';
                line_pos = 0;
                process_line(line_buf);
            }
        } else if (c >= 0x20 && c < 0x7F && line_pos < LINE_BUF_SIZE - 1) {
            line_buf[line_pos++] = c;
        }
    }
}

/* ------------------------------ LEDs ----------------------------- */
/*
 * LED RGB (active basse, anode commune sur 3V3) :
 *    PC13 : Rouge   → clignotement pendant l'alerte appel Rainbow
 *    PA1  : Vert    → non-lus > 0 ; 3 clignotements à l'arrivée
 *    PA2  : Bleu    → (réservé)
 * NB : la LED rouge power (DS1, GND→2K→3V3) n'est pas branchée sur la
 *     puce : indicateur d'alimentation, non contrôlable.
 * PC13 (rouge RGB) : clignotement continu pendant l'alerte appel Rainbow,
 *     éteinte sinon.
 */
void led_init(void)
{
    rcu_periph_clock_enable(RCU_GPIOC);
    rcu_periph_clock_enable(RCU_GPIOA);

    gpio_init(GPIOC, GPIO_MODE_OUT_PP, GPIO_OSPEED_50MHZ, GPIO_PIN_13);
    gpio_init(GPIOA, GPIO_MODE_OUT_PP, GPIO_OSPEED_50MHZ, GPIO_PIN_1);
    gpio_init(GPIOA, GPIO_MODE_OUT_PP, GPIO_OSPEED_50MHZ, GPIO_PIN_2);

    /* toutes éteintes (active basse) */
    GPIO_BOP(GPIOC) = GPIO_PIN_13;
    GPIO_BOP(GPIOA) = GPIO_PIN_1;
    GPIO_BOP(GPIOA) = GPIO_PIN_2;
}

void red_on(void)   { GPIO_BC(GPIOC) = GPIO_PIN_13; }
void red_off(void)  { GPIO_BOP(GPIOC) = GPIO_PIN_13; }
void green_on(void) { GPIO_BC(GPIOA) = GPIO_PIN_1; }
void green_off(void){ GPIO_BOP(GPIOA) = GPIO_PIN_1; }
void blue_on(void)  { GPIO_BC(GPIOA) = GPIO_PIN_2; }
void blue_off(void) { GPIO_BOP(GPIOA) = GPIO_PIN_2; }

static void leds_update(u16 dt_ms)
{
    if (blink_pending) {
        blink_pending = 0;
        blink_left = 3;
        blink_on = 0;
        blink_ms = 0;
    }

    if (blink_left > 0) {
        blink_ms += dt_ms;
        if (blink_ms >= BLINK_HALF_MS) {
            blink_ms = 0;
            if (blink_on) {
                green_off();
                blink_on = 0;
                blink_left--;
            } else {
                green_on();
                blink_on = 1;
            }
        }
    } else if (total_unread() > 0) {
        green_on();
    } else {
        green_off();
    }

    /* LED rouge : clignotement 200 ms tant que l'alerte appel est active,
       sinon éteinte */
    if (call_alert) {
        red_ms += dt_ms;
        if (red_ms >= BLINK_HALF_MS) {
            red_ms = 0;
            red_state ^= 1;
            if (red_state) {
                red_on();
            } else {
                red_off();
            }
            phone_dirty = 1;  /* seul le téléphone est rafraîchi (pas tout l'écran) */
        }
    } else if (red_state) {
        red_state = 0;
        red_ms = 0;
        red_off();
    }
}

/*!
    \brief      delay a time in milliseconds
    \param[in]  count: count in milliseconds
    \param[out] none
    \retval     none
 */
void delay_1ms(uint32_t count)
{
    uint64_t start_mtime, delta_mtime;

    // Don't start measuring until we see an mtime tick
    uint64_t tmp = get_timer_value();
    do {
        start_mtime = get_timer_value();
    } while (start_mtime == tmp);

    do {
        delta_mtime = get_timer_value() - start_mtime;
    } while (delta_mtime < (SystemCoreClock / 4000.0 * count));
}

/*!
    \brief      main function
    \param[in]  none
    \param[out] none
    \retval     none
 */
int main(void)
{
    led_init();
    Lcd_Init();
    BACK_COLOR = SCREEN_BG;
    ui_draw();

    eclic_global_interrupt_enable();
    eclic_priority_group_set(ECLIC_PRIGROUP_LEVEL2_PRIO2);
    usb_rcu_config();
    usb_timer_init();
    usb_intr_config();
    usbd_init(&USB_OTG_dev, USB_CORE_ENUM_FS, &usbd_cdc_cb);

    /* attend l'énumération USB */
    while (USBD_CONFIGURED != USB_OTG_dev.dev.cur_status) {
    }

    while (1) {
        if (USBD_CONFIGURED == USB_OTG_dev.dev.cur_status) {
            if (1 == packet_receive) {
                u32 n = receive_length;
                packet_receive = 0;
                receive_length = 0;
                if (n > 0) {
                    rx_feed(usb_data_buffer, n);
                }
                usbd_ep_recev(&USB_OTG_dev, CDC_ACM_DATA_OUT_EP,
                              usb_data_buffer, CDC_ACM_DATA_PACKET_SIZE);
            }
        }

        if (dirty) {
            ui_draw();
            dirty = 0;
            phone_dirty = 0;  /* le redraw complet inclut déjà le téléphone */
        } else if (phone_dirty && call_alert) {
            draw_alert_phone();  /* zone limitée : pas de flicker sur le Rainbow */
            phone_dirty = 0;
        }
        leds_update(10);
        delay_1ms(10);
    }
}
