"""Menu widgets and their drawing: one list of rows per screen. Keyboard (arrows, Enter, Esc,
typing), gamepad (D-pad/stick, A, B) and mouse (hover, click, wheel) all drive the same
actions: up / down / left / right / select / back."""
import pygame

TEXT = (210, 214, 206)
DIM = (130, 134, 128)
ACCENT = (240, 220, 150)
SELECT_BG = (52, 56, 62)
BG = (18, 19, 21)


class Item:
    selectable = True
    height = 1.0

    def __init__(self, label, help_text=""):
        self.label = label
        self.help = help_text

    def value_text(self):
        return ""

    def on(self, action, menu):
        return None


class Button(Item):
    def __init__(self, label, action, help_text=""):
        super().__init__(label, help_text)
        self.action = action

    def on(self, action, menu):
        if action == "select":
            return self.action()
        return None


class Choice(Item):
    """options: list of (value, text)."""

    def __init__(self, label, options, get, set_, help_text=""):
        super().__init__(label, help_text)
        self.options, self.get, self.set = options, get, set_

    def _index(self):
        values = [v for v, _ in self.options]
        return values.index(self.get()) if self.get() in values else 0

    def value_text(self):
        return self.options[self._index()][1]

    def on(self, action, menu):
        if action in ("left", "right", "select") and len(self.options) > 1:
            step = -1 if action == "left" else 1
            self.set(self.options[(self._index() + step) % len(self.options)][0])
            return "changed"
        return None


class Toggle(Choice):
    def __init__(self, label, get, set_, help_text=""):
        super().__init__(label, [(False, "Off"), (True, "On")], get, set_, help_text)


class Number(Item):
    def __init__(self, label, get, set_, lo, hi, step=1, fmt="{}", help_text=""):
        super().__init__(label, help_text)
        self.get, self.set, self.lo, self.hi, self.step, self.fmt = get, set_, lo, hi, step, fmt

    def value_text(self):
        return self.fmt.format(self.get())

    def on(self, action, menu):
        if action in ("left", "right"):
            v = self.get() + (self.step if action == "right" else -self.step)
            v = max(self.lo, min(self.hi, round(v, 3)))
            if v != self.get():
                self.set(v)
                return "changed"
        return None


class TextField(Item):
    def __init__(self, label, get, set_, maxlen=16, allowed=None, empty_text="",
                 help_text=""):
        super().__init__(label, help_text)
        self.get, self.set, self.maxlen = get, set_, maxlen
        self.allowed, self.empty_text = allowed, empty_text

    def value_text(self):
        return self.get() or self.empty_text

    def on(self, action, menu):
        if isinstance(action, tuple) and action[0] == "char":
            ch = action[1]
            if (self.allowed is None and ch.isprintable()) or (self.allowed and ch in self.allowed):
                if len(self.get()) < self.maxlen:
                    self.set(self.get() + ch)
                    return "changed"
        elif action == "backspace":
            self.set(self.get()[:-1])
            return "changed"
        return None


class Label(Item):
    selectable = False

    def __init__(self, label, color=DIM, value_fn=None):
        super().__init__(label)
        self.color = color
        self.value_fn = value_fn

    def value_text(self):
        return self.value_fn() if self.value_fn else ""


class TableHeader(Item):
    """Column titles above a set of Rows; columns are fractions of the menu width."""
    selectable = False
    height = 0.8

    def __init__(self, label, titles, columns):
        super().__init__(label)
        self.titles, self.columns = titles, columns


class Row(Item):
    """One table line with several cells (Number / Choice / Label). Left/right change the
    focused cell; Enter / A moves the focus to the next cell that can change."""

    def __init__(self, label, cells, columns, help_text=""):
        self.cells, self.columns = cells, columns
        super().__init__(label, help_text)
        editable = self.editable()
        self.col = editable[0] if editable else 0
        self.cell_rects = []                # (rect, cell index) from the last draw

    def editable(self):
        return [i for i, c in enumerate(self.cells)
                if isinstance(c, Number) or (isinstance(c, Choice) and len(c.options) > 1)]

    @property
    def help(self):
        cell = self.cells[self.col] if self.cells else None
        text = (cell.help if cell is not None and cell.help else "") or self._help
        if len(self.editable()) > 1:
            text += "  Enter: next column."
        return text

    @help.setter
    def help(self, text):
        self._help = text

    def on(self, action, menu):
        editable = self.editable()
        if not editable:
            return None
        if self.col not in editable:
            self.col = editable[0]
        if action == "select":
            if len(editable) > 1:
                self.col = editable[(editable.index(self.col) + 1) % len(editable)]
                return "moved"
            return None
        if action in ("left", "right"):
            return self.cells[self.col].on(action, menu)
        return None


class Spacer(Item):
    selectable = False
    height = 0.6

    def __init__(self):
        super().__init__("")


class Menu:
    def __init__(self, title, items, back=None, subtitle=""):
        self.title = title
        self.subtitle = subtitle
        self.items = items
        self.back = back
        self.index = next((i for i, it in enumerate(items) if it.selectable), 0)
        self.rows = []                      # (rect, index) from the last draw, for the mouse
        self.value_x = 0

    @property
    def current(self):
        return self.items[self.index] if self.items else None

    def _move(self, step):
        n = len(self.items)
        i = self.index
        for _ in range(n):
            i = (i + step) % n
            if self.items[i].selectable:
                self.index = i
                return

    def handle(self, action):
        """Returns what happened: None, 'moved', 'changed', 'back', or an item's result."""
        if action == "up":
            self._move(-1)
            return "moved"
        if action == "down":
            self._move(1)
            return "moved"
        if action == "back":
            return self.back() if self.back else "back"
        item = self.current
        if item is None:
            return None
        return item.on(action, self)

    def mouse(self, event):
        """Hover selects; left click activates (on a value: the "<" end steps down, the rest
        steps up); right click goes back; the wheel moves."""
        if event.type == pygame.MOUSEMOTION:
            for rect, i in self.rows:
                if rect.collidepoint(event.pos) and self.items[i].selectable:
                    self.index = i
            return None
        if event.type != pygame.MOUSEBUTTONDOWN:
            return None
        if event.button == 3:
            return self.handle("back")
        if event.button in (4, 5):
            return self.handle("up" if event.button == 4 else "down")
        if event.button != 1:
            return None
        for rect, i in self.rows:
            if rect.collidepoint(event.pos) and self.items[i].selectable:
                self.index = i
                item = self.items[i]
                if isinstance(item, Row):
                    for cell_rect, c in item.cell_rects:
                        if cell_rect.collidepoint(event.pos) and c in item.editable():
                            item.col = c
                            left = event.pos[0] < cell_rect.x + 40
                            return item.cells[c].on("left" if left else "right", self)
                    return None
                if isinstance(item, (Choice, Number)):
                    left = event.pos[0] < self.value_x + 40
                    return self.handle("left" if left else "right")
                return self.handle("select")
        return None


def draw_menu(surf, menu, fonts, area=None, footer=""):
    """Draw a menu; area is the rect to use (default: centered column)."""
    sw, sh = surf.get_size()
    font, big, small = fonts["normal"], fonts["big"], fonts["small"]
    area = pygame.Rect(area) if area else pygame.Rect(sw * 0.22, sh * 0.08, sw * 0.5, sh * 0.84)
    y = area.y
    img = big.render(menu.title, True, ACCENT)
    surf.blit(img, (area.x, y))
    y += img.get_height() + 4
    if menu.subtitle:
        img = small.render(menu.subtitle, True, DIM)
        surf.blit(img, (area.x, y))
        y += img.get_height()
    y += font.get_linesize() // 2
    lh = int(font.get_linesize() * 1.45)
    menu.rows = []
    value_x = area.x + area.w * 0.55
    menu.value_x = value_x
    for i, it in enumerate(menu.items):
        h = int(lh * it.height)
        rect = pygame.Rect(area.x - 12, y, area.w + 24, h)
        selected = i == menu.index and it.selectable
        if selected:
            pygame.draw.rect(surf, SELECT_BG, rect, border_radius=4)
            pygame.draw.rect(surf, ACCENT, (rect.x, rect.y, 3, rect.h))
        if it.label:
            color = getattr(it, "color", None) or (ACCENT if selected else TEXT)
            if not it.selectable and not isinstance(it, Label):
                color = DIM
            img = font.render(it.label, True, color)
            surf.blit(img, (area.x, y + (h - img.get_height()) / 2))
        if isinstance(it, TableHeader):
            for title, frac in zip(it.titles, it.columns):
                img = small.render(title, True, DIM)
                surf.blit(img, (area.x + area.w * frac, y + h - img.get_height()))
        if isinstance(it, Row):
            it.cell_rects = []
            for c, (cell, frac) in enumerate(zip(it.cells, it.columns)):
                x = area.x + area.w * frac
                focused = selected and c == it.col and c in it.editable()
                text = cell.value_text()
                if focused:
                    text = f"<  {text}  >"
                img = font.render(text, True, ACCENT if focused else
                                  (DIM if isinstance(cell, Label) else TEXT))
                surf.blit(img, (x, y + (h - img.get_height()) / 2))
                it.cell_rects.append((pygame.Rect(x - 6, y, img.get_width() + 12, h), c))
        value = it.value_text()
        if value:
            arrows = isinstance(it, (Choice, Number)) and selected
            text = f"<  {value}  >" if arrows else value
            if isinstance(it, TextField) and selected:
                text = value + ("_" if pygame.time.get_ticks() // 400 % 2 else " ")
            img = font.render(text, True, ACCENT if selected else TEXT)
            surf.blit(img, (value_x, y + (h - img.get_height()) / 2))
        menu.rows.append((rect, i))
        y += h
    help_text = getattr(menu.current, "help", "") if menu.current else ""
    y += lh // 2
    if help_text:
        img = small.render(help_text, True, DIM)
        surf.blit(img, (area.x, y))
        y += img.get_height()
    if footer:
        img = small.render(footer, True, DIM)
        surf.blit(img, (area.x, sh - img.get_height() * 2))
