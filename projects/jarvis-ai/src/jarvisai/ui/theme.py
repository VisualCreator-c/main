"""Светлая и тёмная палитры для общих и локальных стилей Qt."""
from __future__ import annotations

# RGB-кортежи для графики и эффектов.
NAVY_DEEP = (1, 8, 26)
NAVY = (2, 20, 52)
BLUE = (20, 110, 255)
BLUE_BRIGHT = (40, 150, 255)
CYAN = (60, 200, 255)
CYAN_LIGHT = (155, 232, 255)
WHITE = (234, 248, 255)
EDGE = (90, 121, 158)
MUTED = (175, 195, 218)
ALERT = (255, 105, 120)     # используется только для состояния «Ошибка»
GOLD = (255, 200, 60)       # значок Pro

ICON_BLUE = (75, 135, 193)
WINTER_ACCENT = "#80CFFF"

# Qt palette brushes are shared by QSS and native Qt controls.
_ROLE_COLORS = {
    "Window": ("#11151c", "#c0cad5"),
    "Base": ("#141922", "#cbd4df"),
    "Button": ("#202632", "#c0cad5"),
    "AlternateBase": ("#2a3442", "#aebac7"),
    "Midlight": ("#1b222d", "#c4cfdb"),
    "Mid": ("#434f61", "#78899d"),
    "Dark": ("#a9b7ca", "#3d5269"),
    "WindowText": ("#eaf8ff", "#17263a"),
    "Link": ("#9be8ff", "#20588b"),
    "Highlight": ("#265fae", "#265fae"),
    "HighlightedText": ("#f7fbff", "#f7fbff"),
    "BrightText": ("#ffd25f", "#825008"),
}
_WINTER_COLORS = {
    "Window": ("#14252f", "#d1e2e4"),
    "Base": ("#172c34", "#e1eeed"),
    "Button": ("#24414a", "#cfe4e2"),
    "AlternateBase": ("#2b4e56", "#b3d2d2"),
    "Midlight": ("#1d383d", "#dfedeb"),
    "Mid": ("#54767a", "#769899"),
    "Dark": ("#abcacf", "#365a61"),
    "WindowText": ("#eef8ff", "#162b3d"),
    "Link": ("#b8ebea", "#194f57"),
    "Highlight": ("#285d5f", "#275758"),
    "BrightText": ("#f7d79e", "#754c0d"),
}
_ACCENTS = {
    "violet": ((169, 137, 244), "#dacbff", "#573b91", "#6443ac"),
    "teal": ((81, 199, 177), "#a1eedf", "#176356", "#1e7468"),
    "amber": ((221, 162, 85), "#ffd999", "#774714", "#845425"),
}
_PALETTE_TEXT = {
    WHITE: "palette(window-text)",
    MUTED: "palette(dark)",
    CYAN_LIGHT: "palette(link)",
    CYAN: "palette(link)",
    BLUE_BRIGHT: "palette(link)",
    ALERT: "#cf5368",
    GOLD: "palette(bright-text)",
}


def _rgb(code: str) -> tuple[int, int, int]:
    return tuple(int(code[i:i + 2], 16) for i in (1, 3, 5))


def _luminance(rgb: tuple[int, int, int]) -> float:
    channels = [value / 255 for value in rgb]
    linear = [channel / 12.92 if channel <= .04045 else ((channel + .055) / 1.055) ** 2.4
              for channel in channels]
    return .2126 * linear[0] + .7152 * linear[1] + .0722 * linear[2]


def background_brush(colors: tuple[str, ...], direction: str, width: int, height: int, mode: str):
    from PySide6.QtGui import QBrush, QColor, QLinearGradient

    light = mode == "light"
    surface = _rgb(_ROLE_COLORS["Window"][light])

    def readable(code: str) -> QColor:
        rgb = _rgb(code)
        if light:
            # Preserve the hue at each gradient stop while adapting its tone to dark text.
            hue, saturation, tone, _ = QColor(code).getHslF()
            return QColor.fromHslF(hue, saturation * .73, min(.77, max(.53, .42 + .39 * tone)))
        if _luminance(rgb) > .13:
            lower, upper = 0.0, 1.0
            for _ in range(9):
                weight = (lower + upper) / 2
                level = _luminance(mix(rgb, surface, weight))
                if level <= .13:
                    upper = weight
                else:
                    lower = weight
            rgb = mix(rgb, surface, upper)
        return QColor(*rgb)

    if len(colors) == 1:
        return QBrush(readable(colors[0]))
    gradient = QLinearGradient(0, 0, width if direction == "horizontal" else 0,
                               height if direction == "vertical" else 0)
    gradient.setStops([(index / (len(colors) - 1), readable(code)) for index, code in enumerate(colors)])
    return QBrush(gradient)


def apply(app, mode: str, opacity: float = 0.6, accent: str = "blue", custom_accent: str | None = None,
          winter: bool = False) -> None:
    from PySide6.QtGui import QColor, QPalette

    colors = QPalette()
    light = mode == "light"
    roles = {**_ROLE_COLORS, **_WINTER_COLORS} if winter else _ROLE_COLORS
    for role, pair in roles.items():
        colors.setColor(getattr(QPalette.ColorRole, role), QColor(pair[light]))
    if not winter and custom_accent:
        rgb = _rgb(custom_accent)
        link = mix(rgb, (15, 28, 48) if light else (234, 248, 255), .65)
        colors.setColor(QPalette.ColorRole.Link, QColor(*link))
        colors.setColor(QPalette.ColorRole.Highlight, QColor(*mix(rgb, (12, 20, 32), .57)))
    elif not winter and accent in _ACCENTS:
        _, dark_link, light_link, highlight = _ACCENTS[accent]
        colors.setColor(QPalette.ColorRole.Link, QColor(light_link if light else dark_link))
        colors.setColor(QPalette.ColorRole.Highlight, QColor(highlight))
    # Surface brushes used by local stylesheets. Keep opaque Base for inputs and popup menus.
    for role, rgb, base in (("Midlight", roles["Midlight"][light], 0.84),
                            ("Light", roles["Base"][light], 0.72),
                            ("Shadow", "#5488ba" if light else "#1e3046", 0.65)):
        fill = QColor(rgb)
        fill.setAlphaF(panel_alpha(base, opacity))
        colors.setColor(getattr(QPalette.ColorRole, role), fill)
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        colors.setColor(role, colors.color(QPalette.ColorRole.WindowText))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        colors.setColor(QPalette.ColorGroup.Disabled, role, QColor("#6a7e96" if light else "#8197af"))
    colors.setColor(QPalette.ColorRole.PlaceholderText, QColor("#4e6076" if light else "#93a9c3"))
    # Qt caches palette brushes referenced by QSS. Reinstall the sheet to repolish
    # existing widgets, including the transcript and any open dialogs.
    app.setStyleSheet("")
    app.setPalette(colors)
    app.setStyleSheet(app_stylesheet(accent, custom_accent, light=light, winter=winter))


def panel_color(role: str, alpha: float) -> str:
    from PySide6.QtGui import QPalette
    from PySide6.QtWidgets import QApplication

    color = QApplication.palette().color(getattr(QPalette.ColorRole, role))
    return css_rgba((color.red(), color.green(), color.blue()), alpha)


def text_color(rgb: tuple[int, int, int]) -> str:
    return _PALETTE_TEXT.get(rgb, css_rgba(rgb, 1))


FONT_FAMILIES = ["Segoe UI Variable Display", "Segoe UI", "Arial", "sans-serif"]


def css_rgba(rgb: tuple[int, int, int], alpha: float) -> str:
    return f"rgba({rgb[0]},{rgb[1]},{rgb[2]},{int(max(0.0, min(1.0, alpha)) * 255)})"


DEFAULT_PANEL_OPACITY = 0.6     # при нём панели выглядят как задумано; ползунок усиливает или ослабляет


def panel_alpha(base: float, opacity: float) -> float:
    """Прозрачность заливки панели: base — альфа при значении по умолчанию (0,6), opacity — ползунок 0…1."""
    value = max(0.0, min(1.0, opacity))
    if value <= DEFAULT_PANEL_OPACITY:
        return base * value / DEFAULT_PANEL_OPACITY
    return base + (1.0 - base) * (value - DEFAULT_PANEL_OPACITY) / (1.0 - DEFAULT_PANEL_OPACITY)


def mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (int(a[0] + (b[0] - a[0]) * t), int(a[1] + (b[1] - a[1]) * t),
            int(a[2] + (b[2] - a[2]) * t))


def app_stylesheet(accent: str = "blue", custom_accent: str | None = None, *, light: bool = False,
                   winter: bool = False) -> str:
    accent_rgb = _ACCENTS[accent][0] if accent in _ACCENTS else CYAN
    accent_fill = BLUE if accent == "blue" else accent_rgb
    primary_border = "#457bc2" if accent == "blue" else css_rgba(accent_rgb, .65)
    primary_hover = "#2d6abd" if accent == "blue" else css_rgba(accent_rgb, .46)
    primary_pressed = "#1c4c90" if accent == "blue" else css_rgba(accent_rgb, .25)
    if winter:
        accent_rgb = (139, 214, 211)
        accent_fill = (48, 110, 111)
        primary_border, primary_hover, primary_pressed = "#688e87", "#327776", "#1e5255"
    elif custom_accent:
        accent_rgb = accent_fill = _rgb(custom_accent)
        primary_border = css_rgba(accent_rgb, .70)
        primary_hover = css_rgba(mix(accent_rgb, (12, 20, 32), .49), 1)
        primary_pressed = css_rgba(mix(accent_rgb, (12, 20, 32), .66), 1)
    text, cyan, link = "palette(window-text)", css_rgba(accent_rgb, 1), "palette(link)"
    disabled_controls = """
QPushButton:disabled, QPushButton#primary:disabled, QLineEdit:disabled, QComboBox:disabled {
    color: #526176; background: #b1bac5; border: 1px dashed #728297;
}
QMenu::item:disabled, QLabel:disabled, QCheckBox:disabled { color: #526176; }
""" if light else ""
    return f"""
QWidget {{ color: {text}; selection-color: palette(highlighted-text); }}
QMenu {{ background: palette(base); border: 1px solid palette(mid); padding: 5px; }}
QMenu::item {{ padding: 7px 16px; border-radius: 5px; }}
QMenu::item:selected {{ background: palette(alternate-base); }}
QMenu::item:disabled {{ color: palette(dark); }}
QToolTip {{ background: palette(base); color: {text};
           border: 1px solid {css_rgba(accent_rgb, 0.6)}; padding: 4px 8px; }}
QLabel {{ background: transparent; }}
QToolButton#chatAttachImage, QToolButton#chatRemoveImage {{ padding: 0 9px; background: palette(button);
    border: 1px solid palette(mid); border-radius: 8px; }}
QToolButton#chatAttachImage:hover, QToolButton#chatAttachImage:focus {{ border-color: palette(link); }}
QToolButton#chatAttachImage:disabled, QToolButton#chatRemoveImage:disabled {{
    background: palette(midlight); border: 1px dashed palette(mid); color: palette(dark); }}
QToolButton#chatAttachImage::menu-indicator {{ image: none; width: 0; }}
QToolButton#chatFileAttachment {{ padding: 5px 7px; border: 1px solid palette(mid); border-radius: 7px; }}
QToolButton#chatFileAttachment:hover, QToolButton#chatFileAttachment:focus {{ border-color: palette(link); }}
QFrame#chatAttachment {{ background: palette(midlight); border: 1px solid palette(mid); border-radius: 8px; }}
QPushButton {{ background: palette(button); color: {text};
    border: 1px solid {css_rgba(EDGE, 0.48)}; border-radius: 8px; padding: 7px 12px; }}
QPushButton:hover {{ background: {css_rgba(accent_fill, 0.25)}; border-color: {css_rgba(accent_rgb, 0.45)}; }}
QPushButton:pressed {{ background: {css_rgba(accent_fill, 0.40)}; }}
QPushButton:focus {{ border-color: {link}; }}
QPushButton:disabled {{ color: palette(dark); border-color: {css_rgba(accent_rgb, 0.10)}; }}
QDialog {{ background: palette(window); }}
QPushButton#automationNav, QPushButton#automationBack {{
    background: palette(button); color: {text}; border: 1px solid palette(mid);
    border-radius: 10px; padding: 7px 13px; font-weight: 600; }}
QPushButton#automationNav:hover, QPushButton#automationBack:hover,
QPushButton#automationNav:checked {{ background: palette(alternate-base); border-color: palette(link); }}
QPushButton#automationNav:focus, QPushButton#automationBack:focus {{ border-color: {link}; }}
QPushButton#automationNav:pressed, QPushButton#automationBack:pressed {{ background: palette(alternate-base); }}
QPushButton#primary {{
    background: palette(highlight); border: 1px solid {primary_border};
    border-radius: 8px; padding: 8px 20px; color: palette(highlighted-text); font-weight: 600; }}
QPushButton#primary:hover {{ background: {primary_hover}; }}
QPushButton#primary:pressed {{ background: {primary_pressed}; }}
QPushButton#primary:focus {{ border: 1px solid {link}; }}
QPushButton#primary:disabled {{ background: palette(button);
    color: palette(dark); border-color: {css_rgba(accent_rgb, 0.12)}; }}
QLineEdit {{ background: palette(base); color: {text};
    border: 1px solid {css_rgba(EDGE, 0.6)}; border-radius: 10px; padding: 7px 10px;
    selection-background-color: palette(highlight); }}
QLineEdit:hover {{ border-color: {css_rgba(CYAN_LIGHT, 0.55)}; }}
QLineEdit:focus {{ border-color: {link}; }}
QLineEdit:disabled {{ color: palette(dark); }}
QPlainTextEdit {{ selection-background-color: palette(highlight); }}
QScrollBar::handle:vertical:hover {{ background: {css_rgba(accent_rgb, 0.6)}; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; }}
QScrollBar::handle:horizontal {{ background: palette(mid); border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}
QSlider::groove:horizontal {{ height: 5px; background: palette(mid); border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                stop:0 {css_rgba(BLUE_BRIGHT, 1)}, stop:1 {cyan}); border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {link}; width: 14px; height: 14px; margin: -5px 0;
                              border-radius: 7px; border: 2px solid palette(base); }}
QSlider::handle:horizontal:hover {{ background: {link}; width: 16px; height: 16px; margin: -6px 0;
                                    border-radius: 8px; border: 2px solid {css_rgba(accent_rgb, 0.9)}; }}
QSlider::handle:horizontal:pressed {{ background: {cyan}; }}
QSlider::groove:horizontal:disabled {{ background: rgba(120, 130, 145, 0.25); }}
QSlider::sub-page:horizontal:disabled {{ background: rgba(110, 120, 135, 0.55); }}
QSlider::handle:horizontal:disabled {{ background: rgb(105, 112, 124); }}
QLabel:disabled {{ color: palette(dark); }}
QCheckBox {{ spacing: 9px; min-height: 24px; }}
QCheckBox::indicator {{ width: 30px; height: 16px; background: palette(mid);
    border: 1px solid palette(mid); border-radius: 9px; }}
QCheckBox::indicator:checked {{ background: #286bc1; border-color: #648fcb; }}
QCheckBox::indicator:disabled {{ background: palette(button); border-color: palette(mid); }}
QCheckBox::indicator:focus {{ border-color: {link}; }}
QCheckBox:hover {{ color: {link}; }}
QCheckBox:disabled {{ color: palette(dark); }}
QComboBox {{ background: palette(button); border: 1px solid {css_rgba(EDGE, 0.6)};
            border-radius: 10px; padding: 6px 31px 6px 12px; min-width: 150px; }}
QComboBox:hover {{ border-color: {css_rgba(CYAN_LIGHT, 0.55)}; background: palette(base); }}
QComboBox:focus {{ border-color: {link}; }}
QComboBox:disabled {{ color: palette(dark); border-color: {css_rgba(accent_rgb, 0.14)}; }}
QComboBox::drop-down {{ background: transparent; border: none; width: 28px; }}
QComboBox::down-arrow {{ image: none; width: 0px; height: 0px; }}
QComboBox QAbstractItemView {{ background: palette(window); color: {text};
            selection-background-color: palette(highlight); border: 1px solid {css_rgba(accent_rgb, 0.5)}; }}
{disabled_controls}
QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 8px; }}
QScrollBar::handle:vertical {{ background: palette(mid); border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
"""
