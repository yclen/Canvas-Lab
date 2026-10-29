"""gui_kit.py — what the lab's app windows share (spectrometer_gui.py, power_sweep_gui.py, …).

Each app is its own pygame window, launched on its own or from a canvas
launcher object (things.py, AppLauncher), and reaches the hardware only
through the instrument server — never opening a device itself. This module is
their common look (the canvas's: its objects and inspector) and behaviour:

    class MyApp(gui_kit.BaseApp):
        TITLE, APP_ID, ICON = "My app", "Yaakov.MyApp", ".../assets/my.png"
        def update(self): ...                   # once a frame, before drawing
        def draw(self, surface, area): ...      # everything above the status bar
    MyApp().run()

BaseApp gives: the window (its own taskbar identity and icon, resizable, a
minimum size), the frame loop, clicks (whatever a frame draws registers its
rect in self.hot), click-to-type values (Tab: the next one, Esc: never mind;
a value sent to a device but not yet applied shows amber — see self.sent),
a question over everything (ask), notes in the status bar (say), and the
widgets: button, progress_button, tabs, section, text_row, field_row,
text_field_row, range_row, choice_row, toggle_row, slider.

Plot is an x-y plot of a few series (linear or log axes) on the instrument's
dark screen, with the spectrometer's mouse: drag a band / box to zoom, the
wheel zooms, right-drag pans, double-click shows it all, and the mouse reads
off the nearest point.
"""

import math
import os
import time

import numpy as np
import pygame

import plotting

# ---- Look: the canvas's objects (things.py) and inspector (canvas.py) -------------------
BG = (25, 25, 30)
BODY = (36, 38, 46)                 # an instrument's case
SCREEN = (7, 9, 13)                 # its display
GRID = (28, 34, 46)
CURVE = (150, 230, 255)
LIVE = (235, 70, 60)
PANEL_BG = (34, 34, 42)
PANEL_BORDER = (70, 70, 84)
TITLE = (235, 235, 240)
LABEL = (150, 150, 165)
VALUE = (228, 228, 234)
SECTION = (128, 128, 146)
DIVIDER = (54, 54, 66)
HOVER = (58, 58, 72)
ACCENT = (120, 175, 255)
WARN = (240, 150, 90)
GOOD = (90, 200, 110)
PENDING = (240, 190, 60)            # a value sent, not yet applied (the canvas's pending ring)
GO = (60, 130, 70)
STOP = (170, 48, 48)
AXIS_TEXT = (100, 106, 120)
PLACEHOLDER = (95, 95, 110)
BUTTONS = {"plain": ((70, 70, 88), TITLE), "go": (GO, (240, 240, 240)),
           "stop": (STOP, (250, 240, 240)), "off": ((55, 55, 64), (120, 120, 130))}
STATUS_COLORS = {"ok": (90, 200, 110), "starting": (240, 190, 60), "error": (235, 80, 70),
                 "missing": (235, 80, 70), "offline": (110, 110, 120)}
STATUS_TEXT = {"ok": "ready", "starting": "starting…", "error": "error", "missing": "not on the server",
               "offline": "connecting to the instrument server…"}
FONT = "bahnschrift"

PANEL_W = 320
STATUS_H = 30
PAD = 16
ROW_H = 31
FPS = 60
NOTE_SECONDS = 6.0                  # how long a note of ours stays in the status bar
DRAG_PX = 6                         # a drag shorter than this is a click
DOUBLE_CLICK_S = 0.4
ZOOM_STEP = 0.8                     # one wheel notch: this much of the range shown

_fonts = {}


def font(size, bold=False):
    key = (size, bold)
    if key not in _fonts:
        _fonts[key] = pygame.font.SysFont(FONT, size, bold=bold)
    return _fonts[key]


def shade(color, factor):
    return tuple(max(0, min(255, int(c * factor))) for c in color)


def clip_text(text, f, max_width):
    if f.size(text)[0] <= max_width:
        return text
    while text and f.size(text + "…")[0] > max_width:
        text = text[:-1]
    return text + "…"


def format_si(value, unit="", digits=4):
    """1.234 µW, 56.7 k counts/s: `digits` significant digits and an SI prefix."""
    if value is None or not math.isfinite(value):
        return "—"
    if value == 0:
        return f"0 {unit}".strip()
    exp = max(-12, min(12, int(math.floor(math.log10(abs(value)) / 3) * 3)))
    prefix = {-12: "p", -9: "n", -6: "µ", -3: "m", 0: "", 3: "k", 6: "M", 9: "G", 12: "T"}[exp]
    text = f"{value / 10 ** exp:.{digits}g}"
    if len(unit) > 2:                                   # a word: "56.7 k counts/s"
        return " ".join(p for p in (text, prefix, unit) if p)
    return f"{text} {prefix}{unit}".strip()


class BaseApp:
    """A lab app's window. Subclasses set the class attributes and fill in the hooks."""

    TITLE = "App"
    APP_ID = "Yaakov.App"           # Windows' taskbar identity: its own button and icon, not python's
    ICON = None                     # a .png
    WINDOW = (1280, 760)
    MIN_WINDOW = (860, 720)
    TEXT_FIELDS = ()                # fields typed as text; the rest are numbers
    LABELS = {}                     # field -> its label (for "… isn't a number")
    EDIT_ORDERS = []                # [[field, …]]: Tab goes round the one the field is in

    def __init__(self, title=None, size=None):
        if os.name == "nt":
            try:
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(self.APP_ID)
            except (AttributeError, OSError):
                pass
        pygame.init()
        pygame.key.set_repeat(400, 35)
        if self.ICON:
            try:
                pygame.display.set_icon(pygame.image.load(self.ICON))
            except (pygame.error, FileNotFoundError):
                pass
        self.screen = pygame.display.set_mode(size or self.WINDOW, pygame.RESIZABLE)
        pygame.display.set_caption(title or self.TITLE)
        self.clock = pygame.time.Clock()
        self.running = True
        self.mouse = (-1, -1)
        self.hot = []                   # [(rect, callback)] drawn this frame: what a click can hit
        self.editing = None             # the field being typed into, and its text
        self.text = ""
        self.fresh = False              # the text is as it was (shown selected): typing replaces it
        self.sent = {}                  # field -> (value sent, …): amber until the device has it
        self.modal = None               # (title, text, ok label, on ok) — a question over everything
        self.note = None                # (text, color, when): ours, shown in the status bar
        self.dragging = None            # a slider being dragged: its setter, called with the mouse x

    # --- Hooks (a subclass fills these in) ------------------------------------------------
    def update(self):
        """Once a frame, before drawing: read the devices, move things along."""

    def draw(self, surface, area):
        """Everything above the status bar."""

    def status_line(self):
        """(text, color, right-hand text) for the status bar when there's no note of ours."""
        return "", LABEL, ""

    def on_event(self, event):
        """An event no widget took (mouse on a plot, the wheel …)."""

    def on_key(self, event):
        """A key, when nothing is being typed (or with Ctrl held)."""

    def close(self):
        """The window is closing: let go of the devices."""

    def can_edit(self, key):
        return True

    def field_value(self, key):
        return getattr(self, key)

    def format_value(self, key, value):
        if key in self.TEXT_FIELDS:
            return value or ""
        return "—" if value is None else f"{value:g}"

    def parse_value(self, key, text):
        """What was typed -> the field's value (raise ValueError if it isn't one)."""
        if key in self.TEXT_FIELDS:
            return " ".join(text.split())
        value = float(text.strip().replace(" ", ""))
        if not math.isfinite(value):
            raise ValueError(text)
        return value

    def apply_value(self, key, value):
        """A typed value, committed."""
        setattr(self, key, value)

    # --- The loop -------------------------------------------------------------------------
    def run(self):
        try:
            while self.running:
                self.frame()
        finally:
            self.close()
            pygame.quit()

    def frame(self):
        for event in pygame.event.get():
            self.handle(event)
        self.update()
        surface = self.screen
        w, h = surface.get_size()
        if w < self.MIN_WINDOW[0] or h < self.MIN_WINDOW[1]:
            self.screen = surface = pygame.display.set_mode(
                (max(w, self.MIN_WINDOW[0]), max(h, self.MIN_WINDOW[1])), pygame.RESIZABLE)
            w, h = surface.get_size()
        self.hot = []
        surface.fill(BG)
        self.draw(surface, pygame.Rect(0, 0, w, h - STATUS_H))
        self.draw_status_bar(surface, pygame.Rect(0, h - STATUS_H, w, STATUS_H))
        if self.modal is not None:
            self.hot = []                               # only the question can be clicked
            self.draw_modal(surface)
        pygame.display.flip()
        self.clock.tick(FPS)

    def handle(self, event):
        if event.type == pygame.QUIT:
            self.running = False
            return
        if event.type == pygame.MOUSEMOTION:
            self.mouse = event.pos
            if self.dragging is not None:
                self.dragging(event.pos[0])
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            self.dragging = None
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            self.mouse = event.pos
            for rect, callback in reversed(self.hot):
                if rect.collidepoint(event.pos):
                    callback()
                    return
            if self.modal is None:
                self.commit_edit()                      # a click anywhere else: keep what was typed
        elif event.type == pygame.WINDOWLEAVE:
            self.mouse = (-1, -1)                       # no cursor readout left behind
        elif event.type == pygame.TEXTINPUT:
            if self.editing:
                self.text = event.text if self.fresh else self.text + event.text
                self.fresh = False
            return
        elif event.type == pygame.KEYDOWN:
            self.key(event)
            return
        if self.modal is None:
            self.on_event(event)

    def key(self, event):
        if self.modal is not None:
            if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                on_ok, self.modal = self.modal[3], None
                on_ok()
            elif event.key == pygame.K_ESCAPE:
                self.modal = None
            return
        if self.editing and not event.mod & pygame.KMOD_CTRL:
            if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.commit_edit()
            elif event.key == pygame.K_TAB:
                self.commit_edit(advance=True)
            elif event.key == pygame.K_ESCAPE:
                self.editing = None
            elif event.key == pygame.K_BACKSPACE:
                self.text = "" if self.fresh else self.text[:-1]
                self.fresh = False
            elif event.key in (pygame.K_END, pygame.K_RIGHT, pygame.K_LEFT, pygame.K_HOME):
                self.fresh = False                      # keep the text, add to it
            return
        self.on_key(event)

    def say(self, text, color=VALUE):
        self.note = (text, color, time.monotonic())

    def ask(self, title, text, ok_label, on_ok):
        self.modal = (title, text, ok_label, on_ok)

    # --- Typing a value -------------------------------------------------------------------
    def edit_text(self, key, value):
        """The text a field starts with when clicked."""
        if key in self.TEXT_FIELDS:
            return value or ""
        return "" if value is None else f"{value:g}"

    def start_edit(self, key):
        self.commit_edit()
        if not self.can_edit(key):
            return
        self.editing, self.fresh = key, True
        self.text = self.edit_text(key, self.field_value(key))

    def commit_edit(self, advance=False):
        key, self.editing = self.editing, None
        if key is None:
            return
        try:
            value = self.parse_value(key, self.text)
        except ValueError:
            self.say(f"{self.LABELS.get(key, key)}: {self.text!r} isn't a number", WARN)
            return
        self.apply_value(key, value)
        if advance:
            order = next((o for o in self.EDIT_ORDERS if key in o), None)
            if order:
                self.start_edit(order[(order.index(key) + 1) % len(order)])

    # --- Widgets --------------------------------------------------------------------------
    def button(self, surface, rect, label, callback, style="plain", enabled=True, size=17):
        fill, text = BUTTONS[style if enabled else "off"]
        if enabled and rect.collidepoint(self.mouse):
            fill = tuple(min(255, c + 14) for c in fill)
        pygame.draw.rect(surface, fill, rect, border_radius=6)
        f = font(size)
        ts = f.render(clip_text(label, f, rect.width - 12), True, text)
        surface.blit(ts, ts.get_rect(center=rect.center))
        if enabled:
            self.hot.append((rect, callback))

    def progress_button(self, surface, rect, label, callback, running=False, progress=0.0,
                        running_label="", enabled=True, color=GO, pending=False):
        """A big action button (green); while running, a bar filling with progress
        (0-1) and running_label — a click then stops it."""
        if running:
            pygame.draw.rect(surface, shade(color, 0.6), rect, border_radius=8)
            fill = rect.copy()
            fill.width = round(rect.width * min(1.0, max(0.0, progress)))
            if fill.width:
                pygame.draw.rect(surface, color, fill, border_radius=8)
            text, ink = running_label or label, (240, 240, 240)
        else:
            base = color if enabled else BUTTONS["off"][0]
            if enabled and rect.collidepoint(self.mouse):
                base = shade(base, 1.15)
            pygame.draw.rect(surface, base, rect, border_radius=8)
            text, ink = label, (240, 240, 240) if enabled else (120, 120, 130)
        if pending:
            pygame.draw.rect(surface, PENDING, rect.inflate(4, 4), width=2, border_radius=9)
        f = font(18, bold=True)
        ts = f.render(clip_text(text, f, rect.width - 16), True, ink)
        surface.blit(ts, ts.get_rect(center=rect.center))
        if enabled or running:
            self.hot.append((rect, callback))

    def tabs(self, surface, x, y, w, tabs, selected, on_select, height=34, size=17):
        """[(key, label)] side by side, the selected one underlined; returns the y below."""
        tab_w = w // len(tabs)
        for i, (key, label) in enumerate(tabs):
            rect = pygame.Rect(x + i * tab_w, y, tab_w, height)
            on = selected == key
            if not on and rect.collidepoint(self.mouse):
                pygame.draw.rect(surface, HOVER, rect, border_radius=6)
            ts = font(size, bold=on).render(label, True, TITLE if on else LABEL)
            surface.blit(ts, ts.get_rect(center=rect.center))
            if on:
                pygame.draw.line(surface, ACCENT, (rect.x + 10, rect.bottom - 2), (rect.right - 10, rect.bottom - 2), 3)
            self.hot.append((rect, lambda key=key: (self.commit_edit(), on_select(key))))
        pygame.draw.line(surface, DIVIDER, (x, y + height), (x + w, y + height))
        return y + height + 14

    def section(self, surface, title, x, y, w):
        ts = font(13, bold=True).render(title, True, SECTION)
        surface.blit(ts, (x, y))
        pygame.draw.line(surface, DIVIDER, (x + ts.get_width() + 10, y + ts.get_height() // 2),
                         (x + w, y + ts.get_height() // 2))
        return y + ts.get_height() + 6

    def text_row(self, surface, label, value, x, y, w, color=VALUE):
        ls = font(16).render(label, True, LABEL)
        surface.blit(ls, ls.get_rect(midleft=(x, y + ROW_H // 2)))
        f = font(16)
        vs = f.render(clip_text(value, f, w - ls.get_width() - 16), True, color)
        surface.blit(vs, vs.get_rect(midright=(x + w, y + ROW_H // 2)))
        return y + ROW_H

    def field_row(self, surface, key, label, x, y, w, ok=True, locked=False):
        ls = font(16).render(label, True, LABEL)
        surface.blit(ls, ls.get_rect(midleft=(x, y + ROW_H // 2)))
        self.value_box(surface, key, pygame.Rect(x + w - 130, y + 3, 130, ROW_H - 6), ok, locked=locked)
        return y + ROW_H

    def text_field_row(self, surface, key, label, placeholder, x, y, w):
        ls = font(16).render(label, True, LABEL)
        surface.blit(ls, ls.get_rect(midleft=(x, y + ROW_H // 2)))
        box = pygame.Rect(x + 70, y + 3, w - 70, ROW_H - 6)
        self.value_box(surface, key, box, True, placeholder=placeholder, align="left")
        return y + ROW_H

    def range_row(self, surface, label, low_key, high_key, x, y, w, ok=True, dim=False):
        """low – high: two values to type."""
        ls = font(16).render(label, True, LABEL)
        surface.blit(ls, ls.get_rect(midleft=(x, y + ROW_H // 2)))
        box_w = 84
        high = pygame.Rect(x + w - box_w, y + 3, box_w, ROW_H - 6)
        low = high.move(-box_w - 18, 0)
        self.value_box(surface, low_key, low, ok, dim=dim or self.field_value(low_key) is None)
        dash = font(16).render("–", True, LABEL)
        surface.blit(dash, dash.get_rect(center=((low.right + high.x) // 2, low.centery)))
        self.value_box(surface, high_key, high, ok, dim=dim or self.field_value(high_key) is None)
        return y + ROW_H

    def value_box(self, surface, key, box, ok, dim=False, placeholder="", align="right", locked=False):
        """A value to click and type into: the text being typed, or the value
        (amber while it's on its way to the device). ok False: no value to
        show ("—"); locked: shown, dimmed, but not to be changed now."""
        if locked:
            ok, dim = False, True
        f = font(17 if align == "right" else 16)
        clip = surface.get_clip()
        if self.editing == key:
            pygame.draw.rect(surface, (24, 24, 30), box, border_radius=5)
            pygame.draw.rect(surface, ACCENT, box, width=2, border_radius=5)
            ts = f.render(self.text, True, TITLE)
            surface.set_clip(box.inflate(-6, 0))
            if align == "right" or ts.get_width() > box.width - 20:
                text_rect = ts.get_rect(midright=(box.right - 12, box.centery))
            else:
                text_rect = ts.get_rect(midleft=(box.x + 8, box.centery))
            if self.fresh and self.text:                # selected: typing replaces it
                pygame.draw.rect(surface, shade(ACCENT, 0.45), text_rect.inflate(4, 2), border_radius=3)
            surface.blit(ts, text_rect)
            surface.set_clip(clip)
            if int(time.monotonic() * 2) % 2 == 0:
                cx = text_rect.right + 2
                pygame.draw.line(surface, TITLE, (cx, box.y + 6), (cx, box.bottom - 7), 2)
        else:
            if ok and box.collidepoint(self.mouse):
                pygame.draw.rect(surface, HOVER, box, border_radius=5)
            elif align == "left":
                pygame.draw.rect(surface, (44, 44, 54), box, border_radius=5)
            pending = self.sent.get(key)
            value = pending[0] if pending else self.field_value(key)
            text = self.format_value(key, value) if ok or locked else "—"
            color = PENDING if pending else LABEL if dim else VALUE
            if not text and placeholder:
                text, color = placeholder, PLACEHOLDER
            ts = f.render(clip_text(text, f, box.width - 16), True, color)
            if align == "right":
                surface.blit(ts, ts.get_rect(midright=(box.right - 8, box.centery)))
            else:
                surface.blit(ts, ts.get_rect(midleft=(box.x + 8, box.centery)))
            if ok:
                self.hot.append((box, lambda: self.start_edit(key)))

    def toggle_row(self, surface, label, on, pending, callback, x, y, w, ok=True, hint=""):
        ls = font(16).render(label, True, LABEL)
        surface.blit(ls, ls.get_rect(midleft=(x, y + ROW_H // 2)))
        track = pygame.Rect(x + w - 46, y + ROW_H // 2 - 11, 46, 22)
        if hint:                                        # its key, faintly
            hs = font(13).render(hint, True, SECTION)
            surface.blit(hs, hs.get_rect(midright=(track.x - 10, track.centery)))
        color = GO if on and ok else (70, 70, 88) if ok else (55, 55, 64)
        if pending:
            color = shade(PENDING, 0.7)
        pygame.draw.rect(surface, color, track, border_radius=11)
        knob_x = track.right - 11 if on else track.x + 11
        pygame.draw.circle(surface, (230, 230, 236) if ok else (120, 120, 130), (knob_x, track.centery), 8)
        if ok:
            self.hot.append((track.inflate(8, 8), callback))
        return y + ROW_H

    def choice_row(self, surface, label, choices, selected, on_select, x, y, w, ok=True, seg_w=None):
        """label, then [(key, text)] as joined segments — the selected one lit."""
        ls = font(16).render(label, True, LABEL)
        surface.blit(ls, ls.get_rect(midleft=(x, y + ROW_H // 2)))
        f = font(15)
        seg_w = seg_w or max(f.size(t)[0] for _, t in choices) + 20
        right = x + w
        for i, (key, text) in enumerate(reversed(choices)):
            rect = pygame.Rect(right - (i + 1) * seg_w, y + 3, seg_w, ROW_H - 6)
            on = key == selected
            fill = shade(ACCENT, 0.45) if on else HOVER if ok and rect.collidepoint(self.mouse) else (44, 44, 54)
            pygame.draw.rect(surface, fill, rect, border_radius=5)
            ts = f.render(clip_text(text, f, seg_w - 8), True, TITLE if on else LABEL if ok else (110, 110, 120))
            surface.blit(ts, ts.get_rect(center=rect.center))
            if ok and not on:
                self.hot.append((rect, lambda key=key: on_select(key)))
        return y + ROW_H

    def slider(self, surface, x, y, w, t, set_t):
        """A track with a knob at t (0-1); dragging it calls set_t(t). Returns the y below."""
        track = pygame.Rect(x + 8, y + 10, w - 16, 6)
        knob = (track.x + round(min(1.0, max(0.0, t)) * track.width), track.centery)
        pygame.draw.rect(surface, (55, 55, 66), track, border_radius=3)
        pygame.draw.rect(surface, ACCENT, (track.x, track.y, knob[0] - track.x, track.height), border_radius=3)
        hot = track.inflate(16, 22)
        r = 10 if hot.collidepoint(self.mouse) else 9
        pygame.draw.circle(surface, (230, 230, 236), knob, r)

        def follow(mx):
            set_t(min(1.0, max(0.0, (mx - track.x) / max(1, track.width))))

        def grab():
            self.dragging = follow
            follow(self.mouse[0])
        self.hot.append((hot, grab))
        return y + 26

    # --- The status bar and the question --------------------------------------------------
    def draw_status_bar(self, surface, bar):
        pygame.draw.rect(surface, (30, 30, 37), bar)
        pygame.draw.line(surface, DIVIDER, bar.topleft, bar.topright)
        f = font(15)
        text, color, right_text = self.status_line()
        if self.note and time.monotonic() - self.note[2] < NOTE_SECONDS:
            text, color = self.note[0], self.note[1]
        right = f.render(clip_text(right_text, f, bar.width // 2), True, LABEL) if right_text else None
        room = bar.width - 2 * PAD - (right.get_width() + 24 if right else 0)
        if text:
            ts = f.render(clip_text(text, f, room), True, color)
            surface.blit(ts, ts.get_rect(midleft=(bar.x + PAD, bar.centery)))
        if right:
            surface.blit(right, right.get_rect(midright=(bar.right - PAD, bar.centery)))

    def draw_modal(self, surface):
        title, text, ok_label, on_ok = self.modal
        shade_layer = pygame.Surface(surface.get_size(), pygame.SRCALPHA)
        shade_layer.fill((0, 0, 0, 140))
        surface.blit(shade_layer, (0, 0))
        box = pygame.Rect(0, 0, 440, 190)
        box.center = surface.get_rect().center
        pygame.draw.rect(surface, PANEL_BG, box, border_radius=10)
        pygame.draw.rect(surface, PANEL_BORDER, box, width=1, border_radius=10)
        ts = font(20).render(title, True, TITLE)
        surface.blit(ts, (box.x + 20, box.y + 18))
        f, line, y = font(16), "", box.y + 56
        for word in text.split():                               # wrap the text
            if f.size(f"{line} {word}".strip())[0] > box.width - 40:
                surface.blit(f.render(line, True, LABEL), (box.x + 20, y))
                line, y = word, y + 22
            else:
                line = f"{line} {word}".strip()
        surface.blit(f.render(line, True, LABEL), (box.x + 20, y))

        def ok():
            self.modal = None
            on_ok()

        def cancel():
            self.modal = None
        self.button(surface, pygame.Rect(box.right - 250, box.bottom - 52, 110, 36), "Cancel", cancel)
        self.button(surface, pygame.Rect(box.right - 130, box.bottom - 52, 110, 36), ok_label, ok, style="go")


# ---- A plot ------------------------------------------------------------------------------
class Plot:
    """An x-y plot of a few series on an instrument's dark screen.

        plot = Plot("position (mm)", "power (µW)", y_log=True, y_fmt=lambda v: f"{v:.4g} µW")
        plot.draw(surface, screen_rect, [Series(x, y, color=CURVE)], app.mouse)
        plot.handle(event, app.mouse)          # in the app's on_event: True if it took it

    The mouse, as on the spectrometer's screen: drag a band across it to zoom
    into that x range (y fits what's inside), a box to zoom into it in y too;
    the wheel zooms around the mouse, right-drag pans while zoomed, a
    double-click shows it all. Hovering reads off the nearest point (else the
    place under the mouse). Log axes leave out values <= 0."""

    def __init__(self, x_label, y_label, x_log=False, y_log=False, x_fmt=None, y_fmt=None):
        self.x_label, self.y_label = x_label, y_label
        self.x_log, self.y_log = x_log, y_log
        self.x_fmt = x_fmt or plotting.format_tick
        self.y_fmt = y_fmt or plotting.format_tick
        self.zoom = None                # ((xlo, xhi), (ylo, yhi) or None: y fits): plot space
        self.full = None                # ((xlo, xhi), (ylo, yhi)) showing all of it, as last drawn
        self.rect = None                # the plot area as last drawn
        self.view = None                # ((xlo, xhi), (ylo, yhi)) as last drawn, plot space
        self.box_from = None            # where a drag-to-zoom started (screen px)
        self.pan_from = None            # (mouse, view) where a right-drag pan started
        self.last_down = (0.0, (0, 0))  # (when, where) of the last click: double-clicks

    def set_log(self, x_log=None, y_log=None):
        if x_log is not None and x_log != self.x_log:
            self.x_log, self.zoom = x_log, None
        if y_log is not None and y_log != self.y_log:
            self.y_log, self.zoom = y_log, None

    # --- Plot space (log10 on a log axis) ---------------------------------------------------
    @staticmethod
    def _space(values, log):
        v = np.asarray(values, float)
        if not log:
            return v
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.where(v > 0, np.log10(np.where(v > 0, v, 1.0)), np.nan)

    def _auto(self, series, x_range=None):
        """((xlo, xhi), (ylo, yhi)) fitting every series (within x_range, if given)."""
        xs = [self._space(s.x, self.x_log) for s in series]
        ys = [self._space(s.y, self.y_log) for s in series]
        allx = np.concatenate(xs) if xs else np.array([])
        ally = np.concatenate(ys) if ys else np.array([])
        if x_range is not None and len(allx):
            inside = (allx >= x_range[0]) & (allx <= x_range[1])
            ally = ally[inside]
        xr = x_range or (plotting.data_range(allx, log=self.x_log) if len(allx) else None)
        yr = plotting.data_range(ally, log=self.y_log, pad=0.08) if len(ally) else None
        return xr or (0.0, 1.0), yr or (0.0, 1.0)

    def ranges(self, series):
        if self.zoom is None:
            xr, yr = self._auto(series)
        else:
            xr, yr = self.zoom
            yr = yr if yr is not None else self._auto(series, xr)[1]
        clamp = lambda r, log: tuple(min(300.0, max(-300.0, v)) for v in r) if log else r    # noqa: E731
        return clamp(xr, self.x_log), clamp(yr, self.y_log)    # a log axis past 1e±300: no such numbers

    def _from_screen(self, px, py):
        (xlo, xhi), (ylo, yhi) = self.view
        r = self.rect
        return (xlo + (px - r.x) / max(1, r.width - 1) * (xhi - xlo),
                yhi - (py - r.y) / max(1, r.height - 1) * (yhi - ylo))

    def _value(self, v, log):
        return 10 ** v if log else v

    def x_px(self, value):
        """Where x = value is on screen, as last drawn (None before a draw, or off a log axis)."""
        if self.rect is None:
            return None
        v = self._space([value], self.x_log)[0]
        if not np.isfinite(v):
            return None
        (xlo, xhi), _ = self.view
        return self.rect.x + (v - xlo) / (xhi - xlo) * (self.rect.width - 1)

    # --- Drawing -------------------------------------------------------------------------
    def draw(self, surface, screen, series, mouse, empty_text=""):
        """Draw onto `screen` (the instrument's display, already filled)."""
        plot = pygame.Rect(screen.x + 74, screen.y + 18, screen.width - 74 - 22, screen.height - 18 - 54)
        if plot.width < plotting.MIN_PLOT_PX or plot.height < 40:
            self.rect = None
            return
        self.full = self._auto(series)
        (xlo, xhi), (ylo, yhi) = self.ranges(series)
        self.rect, self.view = plot, ((xlo, xhi), (ylo, yhi))
        to_x = lambda v: plot.x + (v - xlo) / (xhi - xlo) * (plot.width - 1)          # noqa: E731
        to_y = lambda v: plot.y + (yhi - v) / (yhi - ylo) * (plot.height - 1)         # noqa: E731

        f = font(14)
        x_ticks = (plotting.log_ticks if self.x_log else plotting.linear_ticks)(xlo, xhi, max(3, plot.width // 90))
        y_ticks = (plotting.log_ticks if self.y_log else plotting.linear_ticks)(ylo, yhi, max(2, plot.height // 60))
        for pos, v in x_ticks:
            x = round(to_x(pos))
            pygame.draw.line(surface, GRID, (x, plot.y), (x, plot.bottom - 1))
            ts = f.render(plotting.format_tick(v), True, AXIS_TEXT)
            surface.blit(ts, ts.get_rect(midtop=(x, plot.bottom + 6)))
        for pos, v in y_ticks:
            y = round(to_y(pos))
            pygame.draw.line(surface, GRID, (plot.x, y), (plot.right - 1, y))
            ts = f.render(plotting.format_tick(v), True, AXIS_TEXT)
            surface.blit(ts, ts.get_rect(midright=(plot.x - 8, y)))
        pygame.draw.rect(surface, shade(GRID, 1.4), plot, width=1)
        xl = f.render(self.x_label + ("  (log)" if self.x_log else ""), True, AXIS_TEXT)
        surface.blit(xl, xl.get_rect(topright=(plot.right, plot.bottom + 28)))
        yl = f.render(self.y_label + ("  (log)" if self.y_log else ""), True, AXIS_TEXT)
        surface.blit(yl, yl.get_rect(bottomleft=(plot.x, plot.y - 2)))
        if self.zoom is not None:
            zs = f.render("zoomed  ·  double-click: all", True, AXIS_TEXT)
            surface.blit(zs, zs.get_rect(topleft=(plot.x, plot.bottom + 28)))

        if not any(len(s.x) for s in series):
            if empty_text:
                ts = font(20).render(empty_text, True, (80, 88, 104))
                surface.blit(ts, ts.get_rect(center=plot.center))
            return

        hidden = sum(int(np.count_nonzero(~(np.isfinite(self._space(s.x, self.x_log))
                                            & np.isfinite(self._space(s.y, self.y_log))))) for s in series)
        if hidden:                                      # say so: a log axis has no place for <= 0
            hs = f.render(f"{hidden} point{'s' if hidden != 1 else ''} at or below 0 not shown (log axis)",
                          True, (220, 150, 90))
            surface.blit(hs, hs.get_rect(topright=(plot.right - 6, plot.y + 6)))
        clip = surface.get_clip()
        surface.set_clip(plot.clip(clip))
        points = []                                     # (screen x, screen y, x, y, series) for the cursor
        for s in series:
            px, py = self._space(s.x, self.x_log), self._space(s.y, self.y_log)
            ok = np.isfinite(px) & np.isfinite(py)
            sx = np.clip(np.array([to_x(v) for v in px]), -1e5, 1e5) if len(px) else px
            sy = np.clip(np.array([to_y(v) for v in py]), -1e5, 1e5) if len(py) else py
            if s.err is not None:                       # error bars: y ± err
                for i in np.flatnonzero(ok):
                    e = s.err[i]
                    if not e > 0:
                        continue
                    lo_v, hi_v = s.y[i] - e, s.y[i] + e
                    lo_p = self._space([lo_v], self.y_log)[0]
                    hi_p = self._space([hi_v], self.y_log)[0]
                    top = to_y(hi_p)
                    bottom = to_y(lo_p) if np.isfinite(lo_p) else plot.bottom
                    pygame.draw.line(surface, shade(s.color, 0.6), (sx[i], top), (sx[i], bottom))
            if s.lines:
                run = []
                for i in range(len(px)):
                    if ok[i]:
                        run.append((sx[i], sy[i]))
                    elif len(run) > 1:
                        pygame.draw.aalines(surface, shade(s.color, 0.8), False, run)
                        run = []
                    else:
                        run = []
                if len(run) > 1:
                    pygame.draw.aalines(surface, shade(s.color, 0.8), False, run)
            for i in np.flatnonzero(ok):
                last = s.mark_last and i == len(px) - 1
                if s.markers or last:
                    pygame.draw.circle(surface, s.color, (round(sx[i]), round(sy[i])), 6 if last else 4)
                if last:
                    pygame.draw.circle(surface, TITLE, (round(sx[i]), round(sy[i])), 9, width=2)
                points.append((sx[i], sy[i], float(s.x[i]), float(s.y[i]), s))
        surface.set_clip(clip)

        mx, my = mouse
        if self.box_from is not None:                   # dragging out a zoom: the box (or the band)
            x0, x1 = sorted(min(max(v, plot.x), plot.right - 1) for v in (self.box_from[0], mx))
            y0, y1 = sorted(min(max(v, plot.y), plot.bottom - 1) for v in (self.box_from[1], my))
            if y1 - y0 < 3 * DRAG_PX:
                y0, y1 = plot.y, plot.bottom - 1
            if x1 - x0 >= DRAG_PX:
                box = pygame.Rect(x0, y0, x1 - x0, y1 - y0)
                tint = pygame.Surface(box.size, pygame.SRCALPHA)
                tint.fill((255, 255, 255, 22))
                surface.blit(tint, box.topleft)
                pygame.draw.rect(surface, (200, 206, 220), box, width=1)
        elif plot.collidepoint(mouse):
            self._draw_cursor(surface, plot, points, mouse)

    def _draw_cursor(self, surface, plot, points, mouse):
        """The nearest point (within reach): ringed, with its values; else the place under the mouse."""
        near = min(points, key=lambda p: math.hypot(p[0] - mouse[0], p[1] - mouse[1]), default=None)
        if near is not None and math.hypot(near[0] - mouse[0], near[1] - mouse[1]) <= 14:
            x, y = round(near[0]), round(near[1])
            pygame.draw.circle(surface, TITLE, (x, y), 8, width=2)
            text = f"{self.x_fmt(near[2])}   {self.y_fmt(near[3])}"
            if near[4].label:
                text = f"{near[4].label}:  {text}"
        else:
            x, y = mouse
            vx, vy = self._from_screen(*mouse)
            text = f"{self.x_fmt(self._value(vx, self.x_log))}   {self.y_fmt(self._value(vy, self.y_log))}"
            pygame.draw.line(surface, (60, 66, 82), (x, plot.y), (x, plot.bottom - 1))
            pygame.draw.line(surface, (60, 66, 82), (plot.x, y), (plot.right - 1, y))
        ts = font(15).render(text, True, TITLE)
        box = ts.get_rect().inflate(14, 8)
        box.bottomleft = (x + 12, y - 10)
        if box.right > plot.right - 4:
            box.right = x - 12
        if box.top < plot.y + 4:
            box.top = y + 12
        pygame.draw.rect(surface, (22, 26, 34), box, border_radius=5)
        pygame.draw.rect(surface, (70, 78, 96), box, width=1, border_radius=5)
        surface.blit(ts, ts.get_rect(center=box.center))

    # --- The mouse -----------------------------------------------------------------------
    def on_plot(self, pos):
        return self.rect is not None and self.rect.collidepoint(pos)

    def handle(self, event, mouse):
        """An event from the app's on_event; True if the plot took it."""
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and self.on_plot(event.pos):
            when, where = self.last_down
            now = time.monotonic()
            if now - when < DOUBLE_CLICK_S and math.dist(where, event.pos) < DRAG_PX:
                self.zoom, self.last_down = None, (0.0, (0, 0))
            else:
                self.box_from, self.last_down = event.pos, (now, event.pos)
            return True
        if event.type == pygame.MOUSEBUTTONUP and event.button == 1 and self.box_from is not None:
            self._finish_box(event.pos)
            return True
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 3 and self.on_plot(event.pos):
            if self.zoom is not None:
                self.pan_from = (event.pos, self.view)
            return True
        if event.type == pygame.MOUSEBUTTONUP and event.button == 3:
            self.pan_from = None
            return False
        if event.type == pygame.MOUSEMOTION and self.pan_from is not None and self.rect is not None:
            (x0, y0), ((xlo, xhi), (ylo, yhi)) = self.pan_from
            dx = (x0 - event.pos[0]) / max(1, self.rect.width - 1) * (xhi - xlo)
            dy = (event.pos[1] - y0) / max(1, self.rect.height - 1) * (yhi - ylo)
            y_fixed = self.zoom[1] is not None
            self.zoom = ((xlo + dx, xhi + dx), (ylo + dy, yhi + dy) if y_fixed else None)
            return True
        if event.type == pygame.MOUSEWHEEL and self.on_plot(mouse) and event.y and self.view is not None:
            (xlo, xhi), (ylo, yhi) = self.view
            ax, ay = self._from_screen(*mouse)
            k = ZOOM_STEP ** event.y
            y_fixed = self.zoom is not None and self.zoom[1] is not None
            self.set_zoom((ax - (ax - xlo) * k, ax + (xhi - ax) * k),
                          (ay - (ay - ylo) * k, ay + (yhi - ay) * k) if y_fixed else None)
            return True
        return False

    def set_zoom(self, xr, yr=None):
        """Zoom to xr (and yr; None: y fits). Never further out than all of it
        (a log axis zoomed out without end runs out of numbers): that's no zoom."""
        full_x, full_y = self.full or ((-math.inf, math.inf), (-math.inf, math.inf))
        covers = lambda r, f: r[0] <= f[0] and r[1] >= f[1]                    # noqa: E731
        if covers(xr, full_x) and (yr is None or covers(yr, full_y)):
            self.zoom = None
            return
        width = full_x[1] - full_x[0]
        if xr[1] - xr[0] < width * 1e-6:                # zoomed in as far as it goes
            return
        if xr[1] - xr[0] > width:                       # wider than all of it: all of it, in x
            xr = full_x
        if yr is not None and yr[1] - yr[0] > full_y[1] - full_y[0]:
            yr = full_y
        self.zoom = (xr, yr)

    def _finish_box(self, pos):
        start, self.box_from = self.box_from, None
        if self.rect is None:
            return
        r = self.rect
        x0, x1 = sorted(min(max(x, r.x), r.right - 1) for x in (start[0], pos[0]))
        y0, y1 = sorted(min(max(y, r.y), r.bottom - 1) for y in (start[1], pos[1]))
        if x1 - x0 < DRAG_PX:
            return
        (a, _), (b, _) = self._from_screen(x0, 0), self._from_screen(x1, 0)
        yr = None
        if y1 - y0 >= 3 * DRAG_PX:
            (_, top), (_, bottom) = self._from_screen(0, y0), self._from_screen(0, y1)
            yr = (bottom, top)
        self.set_zoom((a, b), yr)


class Series:
    """One set of points on a Plot: x, y (and optional ± err on y), in their
    own units (a log axis takes the log itself)."""

    def __init__(self, x, y, color=CURVE, err=None, label="", lines=True, mark_last=False, markers=True):
        self.x, self.y = np.asarray(x, float), np.asarray(y, float)
        self.err = None if err is None else np.asarray(err, float)
        self.color, self.label, self.lines, self.mark_last = color, label, lines, mark_last
        self.markers = markers          # a dot on every point (False: just the line — a spectrum)
