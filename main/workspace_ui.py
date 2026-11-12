"""Reusable presentation components; no network access or credential storage."""
from PyQt6.QtCore import Qt, QObject, QEvent, QVariantAnimation, QEasingCurve, QPointF, QRectF
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (QWidget, QLabel, QVBoxLayout, QHBoxLayout,
                            QPushButton, QToolButton, QProgressBar, QFrame)


class ButtonOverlay(QWidget):
    """Paint-only feedback: never intercept clicks or change button geometry."""
    def __init__(self, button, effects):
        super().__init__(button)
        self.effects = effects
        self.setObjectName('buttonFeedback')
        self.hover = 0.0
        self.ripple = 1.0
        self.origin = QPointF()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAutoFillBackground(False)
        self.hover_animation = QVariantAnimation(self)
        self.hover_animation.setDuration(180)
        self.hover_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.hover_animation.valueChanged.connect(self.set_hover)
        self.ripple_animation = QVariantAnimation(self)
        self.ripple_animation.setDuration(420)
        self.ripple_animation.setStartValue(0.0)
        self.ripple_animation.setEndValue(1.0)
        self.ripple_animation.valueChanged.connect(self.set_ripple)
        self.setGeometry(button.rect())
        self.show()

    def set_hover(self, value):
        self.hover = float(value); self.update()

    def set_ripple(self, value):
        self.ripple = float(value); self.update()

    def animate_hover(self, active):
        self.hover_animation.stop()
        self.hover_animation.setStartValue(self.hover)
        self.hover_animation.setEndValue(1.0 if active else 0.0)
        self.hover_animation.start()

    def pulse(self, origin):
        self.origin = origin
        self.ripple_animation.stop(); self.ripple_animation.start()

    def paintEvent(self, event):
        if not self.parentWidget().isEnabled():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bounds = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath(); path.addRoundedRect(bounds, 7, 7)
        painter.setClipPath(path)
        color = QColor(self.effects.accent)
        color.setAlpha(round(18 * self.hover))
        painter.fillPath(path, color)
        color.setAlpha(round(150 * self.hover))
        painter.setPen(QPen(color, 1.4)); painter.drawPath(path)
        if self.ripple < 1.0:
            color.setAlpha(round(55 * (1.0 - self.ripple)))
            painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(color)
            radius = (self.width() ** 2 + self.height() ** 2) ** 0.5 * self.ripple
            painter.drawEllipse(self.origin, radius, radius)


class ButtonEffects(QObject):
    def __init__(self, app, accent):
        super().__init__(app); self.accent = accent

    def eventFilter(self, button, event):
        if isinstance(button, (QPushButton, QToolButton)):
            kind = event.type()
            if kind == QEvent.Type.Polish:
                button.setCursor(Qt.CursorShape.PointingHandCursor)
            overlay = getattr(button, '_argus_overlay', None)
            if kind in (QEvent.Type.Enter, QEvent.Type.MouseButtonPress) and button.isEnabled():
                if overlay is None:
                    overlay = ButtonOverlay(button, self)
                    button._argus_overlay = overlay
                overlay.raise_()
                if kind == QEvent.Type.Enter:
                    overlay.animate_hover(True)
                elif event.button() == Qt.MouseButton.LeftButton:
                    overlay.pulse(event.position())
            elif overlay is not None:
                if kind in (QEvent.Type.Leave, QEvent.Type.Hide, QEvent.Type.EnabledChange):
                    overlay.animate_hover(False)
                elif kind == QEvent.Type.Resize:
                    overlay.setGeometry(button.rect())
                elif kind == QEvent.Type.KeyPress and button.isEnabled():
                    if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                        overlay.pulse(QPointF(button.rect().center()))
        return False


def safe_font_size(settings):
    try:
        return max(8, min(20, int(settings.value('font_size', 11))))
    except (TypeError, ValueError):
        return 11


def format_bytes(size):
    value = max(0, size)
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB'):
        if value < 1024 or unit == 'TiB':
            return f'{value:.0f} {unit}' if unit == 'B' else f'{value:.1f} {unit}'
        value /= 1024


class WelcomePage(QWidget):
    def __init__(self, add_host, connect_host):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(50, 36, 50, 36)
        layout.addStretch()
        eyebrow = QLabel('ARGUS  /  REMOTE WORKSPACE'); eyebrow.setObjectName('sectionTitle')
        layout.addWidget(eyebrow)
        title = QLabel('Your servers.\nOne focused workspace.'); title.setObjectName('heroTitle')
        layout.addWidget(title)
        description = QLabel('Secure shell, remote files and Python workflows — together.\nSelect a saved host to connect, or add your first server.')
        description.setObjectName('muted'); description.setWordWrap(True); layout.addWidget(description)
        layout.addSpacing(20)
        actions = QHBoxLayout()
        add = QPushButton('+  Add a host'); add.setProperty('role', 'primary'); add.clicked.connect(add_host)
        connect = QPushButton('Connect selected host  →'); connect.clicked.connect(connect_host)
        actions.addWidget(add); actions.addWidget(connect); actions.addStretch(); layout.addLayout(actions)
        layout.addSpacing(36)
        cards = QHBoxLayout()
        for number, heading, text in [
            ('01', 'SECURE BY DESIGN', 'Verified server keys.\nSecrets in your system keyring.'),
            ('02', 'FILES & TERMINAL', 'An SSH shell and SFTP\ninside the same workspace.'),
            ('03', 'PYTHON OPERATIONS', 'Run scripts, inspect processes\nand monitor server resources.')]:
            card = QFrame(); card.setObjectName('featureCard'); box = QVBoxLayout(card)
            badge = QLabel(number); badge.setObjectName('sectionTitle'); box.addWidget(badge)
            label = QLabel(heading); label.setObjectName('cardTitle'); box.addWidget(label)
            body = QLabel(text); body.setWordWrap(True); body.setObjectName('muted'); box.addWidget(body)
            cards.addWidget(card)
        layout.addLayout(cards)
        layout.addStretch()
        note = QLabel('LOCAL-FIRST  •  No cloud account  •  No passwords in hosts.json')
        note.setObjectName('muted'); layout.addWidget(note)


class ResourceCard(QFrame):
    def __init__(self):
        super().__init__(); self.setObjectName('resourceCard')
        layout = QVBoxLayout(self); layout.setContentsMargins(10, 6, 10, 6); layout.setSpacing(3)
        row = QHBoxLayout(); row.setSpacing(8); layout.addLayout(row)
        self.bars = {}; self.animations = {}
        for name in ('CPU', 'RAM', 'DISK /'):
            label = QLabel(name); row.addWidget(label)
            bar = QProgressBar(); bar.setRange(0, 1000); bar.setValue(0); bar.setFormat('—')
            row.addWidget(bar, 1); self.bars[name] = bar
            animation = QVariantAnimation(self); animation.setDuration(550)
            animation.setEasingCurve(QEasingCurve.Type.OutCubic)
            animation.valueChanged.connect(lambda value, target=bar: target.setValue(int(value)))
            self.animations[name] = animation
        self.note = QLabel('Waiting for connection…'); self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setObjectName('resourceNote'); layout.addWidget(self.note)

    def setText(self, text):
        # Compatibility with the session's status/error updates.
        self.note.setText(text)
        for name, bar in self.bars.items():
            self.animations[name].stop()
            bar.setValue(0); bar.setFormat('—')

    def update_stats(self, result):
        for label, key in [('CPU', 'cpu'), ('RAM', 'ram'), ('DISK /', 'disk')]:
            value = max(0.0, min(100.0, float(result[key])))
            bar = self.bars[label]; animation = self.animations[label]
            animation.stop(); animation.setStartValue(bar.value()); animation.setEndValue(round(value * 10))
            bar.setFormat(f'{value:.1f}%'); animation.start()
        self.note.setText('Live · updates every ~5s')


def apply_appearance(app, theme):
    palettes = {
        'Midnight': ('#0c101b', '#141b2b', '#1d283e', '#e6edf8', '#70e1c5', '#2b3952', '#98a9c3'),
        'Ocean': ('#081b26', '#102a38', '#183e50', '#e4faff', '#5bd9ee', '#285165', '#9bbdcb'),
        'Light': ('#f1f4f9', '#ffffff', '#e7eef6', '#1b2b43', '#087c70', '#cdd8e6', '#546780'),
    }
    bg, panel, control, text, accent, border, muted = palettes.get(theme, palettes['Midnight'])
    if not hasattr(app, '_argus_button_effects'):
        app._argus_button_effects = ButtonEffects(app, accent)
        app.installEventFilter(app._argus_button_effects)
    else:
        app._argus_button_effects.accent = accent
    app.setStyleSheet(f'''
        QWidget {{ background:{bg}; color:{text}; }}
        QWidget#buttonFeedback {{ background:transparent; border:0; }}
        QDialog {{ min-width:380px; }}
        QLabel {{ background:transparent; }}
        QLabel#brand {{ color:{accent}; font-size:18px; font-weight:800; padding:6px 20px 6px 6px; }}
        QLabel#heroTitle {{ font-size:38px; font-weight:800; padding:12px 0; }}
        QLabel#muted {{ color:{muted}; padding:4px 0; }}
        QLabel#sectionTitle {{ color:{accent}; font-size:10px; font-weight:700; letter-spacing:2px; padding:6px 0; }}
        QLabel#cardTitle {{ font-size:11px; font-weight:700; padding:8px 0; }}
        QLabel#aboutTitle {{ color:{accent}; font-size:24px; font-weight:800; }}
        QFrame#featureCard {{ background:{panel}; border:1px solid {border}; border-radius:12px; padding:12px; }}
        QFrame#resourceCard {{ background:{panel}; border:1px solid {border}; border-radius:8px; }}
        QFrame#resourceCard QLabel {{ font-size:10px; }}
        QLabel#resourceNote {{ color:{muted}; padding:0; }}
        QFrame#resourceCard QProgressBar {{ min-height:14px; max-height:14px; }}
        QWidget#sidebar {{ background:{panel}; border-right:1px solid {border}; }}
        QLabel#connectionStatus {{ background:{panel}; border:1px solid {border}; border-left:3px solid {accent}; border-radius:8px; padding:10px 14px; }}
        QToolBar {{ background:{panel}; border:0; border-bottom:1px solid {border}; spacing:8px; padding:10px; }}
        QToolButton, QPushButton {{ background:{control}; border:1px solid {border}; border-radius:7px; padding:8px 12px; font-weight:600; }}
        QToolButton:hover:enabled, QPushButton:hover:enabled {{ border-color:{accent}; color:{accent}; }}
        QPushButton:pressed:enabled, QToolButton:pressed:enabled {{ background:{border}; border-color:{accent}; }}
        QPushButton[role="primary"] {{ background:{accent}; color:{bg}; border-color:{accent}; }}
        QPushButton[role="primary"]:hover:enabled {{ background:{accent}; color:{bg}; border-color:{text}; }}
        QPushButton[role="primary"]:pressed:enabled {{ background:{control}; color:{text}; border-color:{accent}; }}
        QPushButton:focus, QToolButton:focus {{ border-color:{accent}; }}
        QPushButton[role="danger"] {{ color:#ef7c8b; }}
        QPushButton[role="accent"] {{ color:{accent}; }}
        QPushButton:disabled, QToolButton:disabled {{ color:{muted}; background:{panel}; }}
        QLineEdit, QPlainTextEdit, QListWidget, QTableWidget, QComboBox, QSpinBox {{ background:{panel}; border:1px solid {border}; border-radius:7px; padding:7px; selection-background-color:{border}; }}
        QLineEdit:focus {{ border-color:{accent}; }}
        QPlainTextEdit#terminal {{ background:#090e18; color:#dfe8f5; border:1px solid {border}; border-radius:10px; padding:8px; }}
        QListWidget::item {{ padding:13px 8px; border-radius:6px; margin:2px 0; }}
        QListWidget::item:selected, QTableWidget::item:selected {{ background:{control}; color:{accent}; }}
        QTableWidget {{ alternate-background-color:{control}; gridline-color:{border}; }}
        QHeaderView::section {{ background:{control}; color:{muted}; padding:9px; border:0; font-weight:600; }}
        QTabWidget::pane {{ border:0; }}
        QTabBar::tab {{ background:{panel}; color:{muted}; border-bottom:2px solid transparent; padding:12px 18px; margin-right:2px; }}
        QTabBar::tab:selected {{ color:{accent}; border-bottom:2px solid {accent}; }}
        QProgressBar {{ background:{control}; border:0; border-radius:4px; text-align:center; min-height:16px; font-size:10px; }}
        QProgressBar::chunk {{ background:{accent}; border-radius:4px; }}
        QSplitter::handle {{ background:{border}; width:1px; }}
        QScrollBar:vertical {{ background:{panel}; width:9px; margin:0; }}
        QScrollBar::handle:vertical {{ background:{border}; min-height:24px; border-radius:4px; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0; }}
        QStatusBar {{ background:{panel}; color:{muted}; border-top:1px solid {border}; }}
        QToolTip {{ background:{control}; color:{text}; border:1px solid {border}; padding:6px; }}
    ''')