"""Interface PySide6 de LARP More Better Boost."""
from __future__ import annotations

import colorsys
import ctypes
import os
import time

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMainWindow, QMenuBar, QMessageBox, QPlainTextEdit, QPushButton,
    QRadioButton, QScrollArea, QSizeGrip, QSlider, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget,
    QToolButton, QVBoxLayout, QWidget,
)

from . import (APP_NAME, __version__, amd_color, audio, diagnostics, display, gpuprocs, latency, lock, network, priority,
               profiles, theme, winopt)
from .games import NAMES_OR
from .hotkey import MOD_CONTROL, MOD_SHIFT, VK_F9, VK_F10, GlobalHotkey
from .store import APP_DIR, settings

# Couleurs des états (✔ ! ✖ i), lisibles sur fond blanc.
STATUS_STYLE = {latency.OK: ("✔", "#1d7a12"), latency.WARN: ("!", "#9a6200"),
                latency.BAD: ("✖", "#c9361a"), latency.INFO: ("i", "#2a62c9")}

HOTKEY_TEXT = "Ctrl + Maj + F9"

# Nom de l'onglet -> (titre affiché, sous-titre de l'en-tête, icône du thème).
MODULES = {
    "Profils": ("Profils", "Préconfigurations qui règlent tout d'un coup.", "profils"),
    "Écran": ("Écran et vibrance", "Filtre couleur et saturation, appliqués seulement avec le jeu au premier plan. "
                                   "Le jeu n'est jamais modifié.", "ecran"),
    "Audio": ("Audio", "Égaliseur via Equalizer APO, actif seulement quand le jeu tourne.", "audio"),
    "Input lag": ("Input lag", "Analyse du PC et du jeu, test de la souris et mesure en jeu avec PresentMon.",
                  "latency"),
    "Ultra-Low Latency": ("Ultra-Low Latency", "Réglages système avancés, sauvegardés avant modification et "
                                               "réversibles.", "ultra"),
    "Carte graphique": ("Carte graphique", "Programmes qui utilisent la carte graphique.", "gpu"),
    "PC": ("PC et performances", "Note du PC et réglages Windows annulables.", "pc"),
    "Priorité": ("Priorité au jeu", "Applis bridées pendant les parties, remises comme avant ensuite.", "priorite"),
    "Freezes": ("Freezes", "Cause probable des freezes (Ctrl + Maj + F9 en jeu).", "freezes"),
    "Réseau": ("Réseau", "Ping, jitter et perte de paquets vers la box et Internet.", "reseau"),
}


# ---------- Tâches en arrière-plan ----------

class _Signals(QObject):
    done = Signal(object)
    error = Signal(str)


class Task(QRunnable):
    def __init__(self, fn, *args):
        super().__init__()
        self.fn, self.args, self.signals = fn, args, _Signals()

    def run(self):
        try:
            self.signals.done.emit(self.fn(*self.args))
        except Exception as e:  # noqa: BLE001 - remonté à l'interface
            self.signals.error.emit(str(e))


class _Bridge(QObject):
    hotkey = Signal()
    measure = Signal()


def _title(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("sectionTitle")  # style Luna : Trebuchet gras bleu (voir theme.py)
    return lbl


def _note(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    lbl.setObjectName("note")
    return lbl


# ---------- Fenêtre principale ----------

class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(980, 720)
        self.pool = QThreadPool.globalInstance()
        self._tasks: list[Task] = []

        self.display = display.DisplayFilter()
        self.amd = amd_color.AmdColor()
        self._gpu_scan_busy = False
        self._gpu_last_scan = 0.0
        self.eq = audio.EqualizerAPO()
        self.prio = priority.PriorityManager()
        self.monitor = diagnostics.FreezeMonitor()
        self.monitor.start()
        self._eq_written: bool | None = None
        self._last_state = lock.GameState(False, False, frozenset())

        self.filter_settings = display.FilterSettings.from_dict(settings.get("filter"))
        self.eq_gains: list[float] = list(settings.get("eq_gains", audio.PRESETS["Plat"]))
        self.prio_apps: dict[str, bool] = dict(settings.get("prio_apps", priority.DEFAULT_APPS))
        self.prio_mode: str = settings.get("prio_mode", priority.MODE_LOW)

        # Fenêtre sans cadre Windows : barre de titre, cadre et coins arrondis dessinés par le thème Luna.
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowIcon(theme.icon("app"))
        self.resize(1100, 760)
        self._history: list[int] = []
        self._history_pos = -1

        central = theme.XPFrame(self)
        root = QVBoxLayout(central)
        root.setContentsMargins(3, 0, 3, 3)
        root.setSpacing(0)
        self.title_bar = theme.XPTitleBar(self, APP_NAME)
        root.addWidget(self.title_bar)
        self._build_header()  # widgets de statut, placés ensuite dans le panneau et la barre d'état
        self.tabs = QTabWidget()
        self.tabs.setObjectName("mainTabs")
        self.tabs.addTab(self._build_display_tab(), "Écran")
        self.tabs.addTab(self._build_audio_tab(), "Audio")
        self.tabs.addTab(self._build_latency_tab(), "Input lag")
        from .ultra_ui import UltraPanel
        self.ultra = UltraPanel(self)
        self.tabs.addTab(self.ultra, "Ultra-Low Latency")
        self.tabs.addTab(self._build_gpu_tab(), "Carte graphique")
        self.tabs.addTab(self._build_pc_tab(), "PC")
        self.tabs.addTab(self._build_priority_tab(), "Priorité")
        self.tabs.addTab(self._build_freeze_tab(), "Freezes")
        self.tabs.addTab(self._build_network_tab(), "Réseau")
        self.tabs.insertTab(0, self._build_profiles_tab(), "Profils")
        self.tabs.setCurrentIndex(0)
        self.tabs.tabBar().hide()  # navigation par le panneau bleu de gauche
        root.addWidget(self._build_menu())
        root.addWidget(self._build_toolbar())
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._build_task_pane())
        content = QWidget()
        content.setObjectName("content")
        content.setAttribute(Qt.WA_StyledBackground, True)
        cl = QVBoxLayout(content)
        cl.setContentsMargins(16, 12, 16, 8)
        cl.setSpacing(10)
        cl.addWidget(self._build_page_header())
        cl.addWidget(self.tabs, 1)
        body.addWidget(content, 1)
        root.addLayout(body, 1)
        root.addWidget(self._build_status_bar())
        self.setCentralWidget(central)
        self.tabs.currentChanged.connect(self._page_changed)
        self._page_changed(0)

        self._bridge = _Bridge()
        self._bridge.hotkey.connect(self._freeze_snapshot)
        self._bridge.measure.connect(lambda: self._lat_measure(delay=0))
        self.hotkey = GlobalHotkey(MOD_CONTROL | MOD_SHIFT, VK_F9, self._bridge.hotkey.emit)
        if not self.hotkey.start():
            self.freeze_log.appendPlainText(f"Raccourci {HOTKEY_TEXT} indisponible (déjà pris par une autre appli).")
        self.hotkey_measure = GlobalHotkey(MOD_CONTROL | MOD_SHIFT, VK_F10, self._bridge.measure.emit)
        if not self.hotkey_measure.start():
            self.lat_status.setText("Raccourci Ctrl + Maj + F10 indisponible (déjà pris par une autre appli).")

        self._preview_timer = QTimer(self, singleShot=True, interval=120, timeout=self._filter_changed_apply)
        self.timer = QTimer(self, interval=1000, timeout=self._tick)
        self.timer.start()
        self._refresh_preview()
        self._refresh_tweaks()
        self._tick()

    # ----- Habillage Luna : statut, menu, barre d'outils, panneau, en-tête, barre d'état -----
    def _build_header(self) -> None:
        """Crée les libellés de statut mis à jour par _tick() (affichés dans le panneau gauche)."""
        self.game_label = QLabel()
        self.game_label.setObjectName("gamelabel")
        self.game_label.setWordWrap(True)
        self.effects_label = QLabel()
        self.effects_label.setWordWrap(True)

    def _go(self, index: int) -> None:
        self.tabs.setCurrentIndex(index)

    def _go_name(self, name: str) -> None:
        for i in range(self.tabs.count()):
            if self.tabs.tabText(i) == name:
                self.tabs.setCurrentIndex(i)
                return

    def _build_menu(self) -> QMenuBar:
        bar = QMenuBar()
        m = bar.addMenu("&Fichier")
        m.addAction("Quitter", self.close)
        m = bar.addMenu("&Affichage")
        for i in range(self.tabs.count()):
            m.addAction(theme.icon(MODULES[self.tabs.tabText(i)][2]), MODULES[self.tabs.tabText(i)][0],
                        lambda i=i: self._go(i))
        m = bar.addMenu("&Profils")
        for p in profiles.PROFILES:
            m.addAction(p.name, lambda p=p: (self._go_name("Profils"), self._apply_profile(p)))
        m = bar.addMenu("&Outils")
        m.addAction(theme.icon("log"), "Ouvrir le journal", self._open_log)
        m.addAction(theme.icon("folder"), "Ouvrir le dossier de l'application", lambda: os.startfile(str(APP_DIR)))
        m.addSeparator()
        m.addAction(theme.icon("restore"), "Tout remettre d'origine", self._restore_everything)
        m = bar.addMenu("&?")
        m.addAction(f"À propos de {APP_NAME}", self._about)
        return bar

    def _build_toolbar(self) -> QWidget:
        tb = QWidget()
        tb.setObjectName("xpToolbar")
        tb.setAttribute(Qt.WA_StyledBackground, True)
        lay = QHBoxLayout(tb)
        lay.setContentsMargins(6, 3, 8, 3)
        lay.setSpacing(2)

        def tool(text, icon_name, slot, show_text=True):
            b = QToolButton()
            b.setIcon(theme.icon(icon_name))
            b.setIconSize(QSize(22, 22))
            b.setText(text)
            b.setToolTip(text)
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if show_text else Qt.ToolButtonIconOnly)
            b.clicked.connect(slot)
            lay.addWidget(b)
            return b

        self.back_btn = tool("Précédent", "back", lambda: self._history_step(-1))
        self.fwd_btn = tool("Suivant", "forward", lambda: self._history_step(1), show_text=False)
        sep = QFrame()
        sep.setFrameShape(QFrame.VLine)
        sep.setStyleSheet("color: #c8c3ac;")
        lay.addWidget(sep)
        tool("Analyser", "analyze", lambda: (self._go_name("Input lag"), self._lat_analyze()))
        tool("Mesurer en jeu", "measure", lambda: (self._go_name("Input lag"), self._lat_measure(delay=5)))
        tool("Tout remettre d'origine", "restore", self._restore_everything)
        lay.addStretch(1)
        self.profile_box = QLabel()
        self.profile_box.setObjectName("profileBox")
        lay.addWidget(self.profile_box)
        return tb

    def _build_task_pane(self) -> QWidget:
        pane = QWidget()
        pane.setObjectName("taskPane")
        pane.setAttribute(Qt.WA_StyledBackground, True)
        pane.setFixedWidth(220)
        lay = QVBoxLayout(pane)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)
        box, body = theme.pane_group("Modules")
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        for i in range(self.tabs.count()):
            label, _, icon_name = MODULES[self.tabs.tabText(i)]
            b = theme.pane_link(label, icon_name, checkable=True)
            b.clicked.connect(lambda _=False, i=i: self._go(i))
            self.nav_group.addButton(b, i)
            body.addWidget(b)
        lay.addWidget(box)
        box, body = theme.pane_group("Statut")
        body.setSpacing(5)
        body.addWidget(self.game_label)
        body.addWidget(self.effects_label)
        body.addWidget(QLabel("Administrateur : " + ("oui" if ctypes.windll.shell32.IsUserAnAdmin() else "non")))
        lay.addWidget(box)
        box, body = theme.pane_group("Actions rapides")
        for text, ic, slot in (("Tout remettre d'origine", "restore", self._restore_everything),
                               ("Ouvrir le journal", "log", self._open_log),
                               ("Dossier de l'application", "folder", lambda: os.startfile(str(APP_DIR)))):
            b = theme.pane_link(text, ic)
            b.clicked.connect(slot)
            body.addWidget(b)
        lay.addWidget(box)
        lay.addStretch(1)
        return pane

    def _build_page_header(self) -> QWidget:
        head = QWidget()
        head.setObjectName("pageHeader")
        head.setAttribute(Qt.WA_StyledBackground, True)
        lay = QHBoxLayout(head)
        lay.setContentsMargins(0, 0, 0, 8)
        lay.setSpacing(12)
        self.page_icon = QLabel()
        lay.addWidget(self.page_icon)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.page_title = QLabel()
        self.page_title.setObjectName("pageTitle")
        self.page_sub = QLabel()
        self.page_sub.setObjectName("pageSub")
        self.page_sub.setWordWrap(True)
        texts.addWidget(self.page_title)
        texts.addWidget(self.page_sub)
        lay.addLayout(texts, 1)
        return head

    def _build_status_bar(self) -> QWidget:
        sb = QWidget()
        sb.setObjectName("statusBar")
        sb.setAttribute(Qt.WA_StyledBackground, True)
        lay = QHBoxLayout(sb)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.sb_game, self.sb_effects, self.sb_reboot = QLabel(), QLabel(), QLabel()
        lay.addWidget(self.sb_game)
        lay.addWidget(self.sb_effects)
        lay.addWidget(self.sb_reboot, 1)
        lay.addWidget(QLabel(f"{APP_NAME} {__version__}"))
        grip = QSizeGrip(sb)
        lay.addWidget(grip, 0, Qt.AlignBottom | Qt.AlignRight)
        return sb

    def _page_changed(self, index: int) -> None:
        label, sub, icon_name = MODULES.get(self.tabs.tabText(index), (self.tabs.tabText(index), "", "app"))
        self.page_title.setText(label)
        self.page_sub.setText(sub)
        self.page_icon.setPixmap(theme.pixmap(icon_name, 40))
        btn = self.nav_group.button(index)
        if btn:
            btn.setChecked(True)
        if not self._navigating_history:
            del self._history[self._history_pos + 1:]
            self._history.append(index)
            self._history_pos = len(self._history) - 1
        self.back_btn.setEnabled(self._history_pos > 0)
        self.fwd_btn.setEnabled(self._history_pos < len(self._history) - 1)

    _navigating_history = False

    def _history_step(self, step: int) -> None:
        pos = self._history_pos + step
        if 0 <= pos < len(self._history):
            self._history_pos = pos
            self._navigating_history = True
            self.tabs.setCurrentIndex(self._history[pos])
            self._navigating_history = False
            self.back_btn.setEnabled(self._history_pos > 0)
            self.fwd_btn.setEnabled(self._history_pos < len(self._history) - 1)

    def _open_log(self) -> None:
        log_file = APP_DIR / "wzboost.log"
        if log_file.exists():
            os.startfile(str(log_file))
        else:
            QMessageBox.information(self, APP_NAME, "Le journal est encore vide.")

    def _about(self) -> None:
        QMessageBox.about(self, f"À propos de {APP_NAME}",
                          f"<b>{APP_NAME} {__version__}</b><br>Optimiseur Windows pour {NAMES_OR}.<br>"
                          "Ne lit, ne modifie et n'injecte rien dans le jeu.<br><br>"
                          "<a href='https://github.com/harloromanos-droid/wzboost'>"
                          "github.com/harloromanos-droid/wzboost</a>")

    def _update_chrome(self, st) -> None:
        """Barre d'état et profil affiché, mis à jour chaque seconde."""
        self.sb_game.setText(f"{st.label} : " + ("au premier plan" if st.foreground else "lancé" if st.running
                                             else "non détecté"))
        self.sb_effects.setText(self.effects_label.text())
        self.sb_reboot.setText("Redémarrage requis : " + ("oui" if self.ultra.reboot_needed else "non"))
        self.profile_box.setText("Profil : " + settings.get("profile", "aucun"))

    # ----- Écran -----
    def _build_display_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(_title("Filtre couleur de l'écran"))
        lay.addWidget(_note(
            "Courbe fixe appliquée à tout l'écran par la carte graphique (comme le « Black eQualizer » "
            "des écrans gaming). Elle ne s'active que quand le jeu est au premier plan et disparaît "
            "dès que tu changes de fenêtre. Le jeu n'est pas modifié. Sans effet si le HDR Windows est activé."))

        top = QHBoxLayout()
        self.filter_enabled = QCheckBox("Activer le filtre en jeu")
        self.filter_enabled.setChecked(settings.get("filter_enabled", False))
        self.filter_enabled.toggled.connect(lambda v: (settings.set("filter_enabled", v), self._tick()))
        top.addWidget(self.filter_enabled)
        top.addStretch(1)
        top.addWidget(QLabel("Préréglage :"))
        self.filter_preset = QComboBox()
        self.filter_preset.addItems(list(display.PRESETS) + ["Personnalisé"])
        self.filter_preset.setCurrentText(settings.get("filter_preset", "Personnalisé"))
        self.filter_preset.textActivated.connect(self._filter_preset_chosen)
        top.addWidget(self.filter_preset)
        lay.addLayout(top)

        grid = QGridLayout()
        self.filter_sliders: dict[str, tuple[QSlider, QLabel, float]] = {}
        spec = [("saturation", "Saturation / vibrance (AMD)", 0, 200, 1),
                ("gamma", "Gamma", 0.6, 2.0, 100), ("shadows", "Ombres", 0.0, 1.0, 100),
                ("brightness", "Luminosité", -0.2, 0.2, 100), ("contrast", "Contraste", 0.7, 1.5, 100),
                ("red", "Rouge", 0.8, 1.2, 100), ("green", "Vert", 0.8, 1.2, 100), ("blue", "Bleu", 0.8, 1.2, 100)]
        for row, (key, label, lo, hi, scale) in enumerate(spec):
            s = QSlider(Qt.Horizontal)
            s.setRange(int(lo * scale), int(hi * scale))
            s.setValue(int(round(getattr(self.filter_settings, key) * scale)))
            val = QLabel()
            val.setMinimumWidth(48)
            s.valueChanged.connect(lambda v, k=key, lbl=val, sc=scale: self._filter_slider(k, v, lbl, sc))
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(s, row, 1)
            grid.addWidget(val, row, 2)
            val.setText(f"{s.value() / scale:.2f}" if scale != 1 else str(s.value()))
            self.filter_sliders[key] = (s, val, scale)
        sat_slider = self.filter_sliders["saturation"][0]
        if not self.amd.available:
            sat_slider.setEnabled(False)
            sat_slider.setToolTip("Disponible uniquement avec une carte graphique AMD.")
        lay.addLayout(grid)
        lay.addWidget(_note("Saturation : 100 = neutre. Les guides Warzone conseillent une vibrance d'environ "
                            "+5 à +60 % (NVIDIA 52 à 80 %), soit 125 à 175 ici. Aucun coût en FPS ni en latence : "
                            "c'est la carte graphique qui l'applique à l'affichage."))

        lay.addWidget(QLabel("Aperçu (haut : original, bas : avec filtre) :"))
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.preview)
        self.filter_status = _note("")
        lay.addWidget(self.filter_status)
        btns = QHBoxLayout()
        reset = QPushButton("Secours : remettre l'écran en couleurs neutres")
        reset.clicked.connect(self._filter_reset_linear)
        btns.addWidget(reset)
        btns.addStretch(1)
        lay.addLayout(btns)
        lay.addStretch(1)
        return w

    def _filter_slider(self, key: str, value: int, lbl: QLabel, scale: int) -> None:
        setattr(self.filter_settings, key, value / scale)
        lbl.setText(f"{value / scale:.2f}" if scale != 1 else str(value))
        if not getattr(self, "_loading_preset", False):
            self.filter_preset.setCurrentText("Personnalisé")
            settings.set("filter_preset", "Personnalisé")
        self._preview_timer.start()

    def _filter_preset_chosen(self, name: str) -> None:
        if name not in display.PRESETS:
            return
        preset = display.PRESETS[name]
        self._loading_preset = True
        for key, (slider, _, scale) in self.filter_sliders.items():
            slider.setValue(int(round(getattr(preset, key) * scale)))
        self._loading_preset = False
        self.filter_preset.setCurrentText(name)
        settings.set("filter_preset", name)
        self._preview_timer.start()

    def _filter_changed_apply(self) -> None:
        settings.set("filter", self.filter_settings.to_dict())
        self._refresh_preview()
        if self.display.active:
            self._apply_filter_now()

    def _apply_filter_now(self) -> None:
        ok, msg = self.display.apply(self.filter_settings)
        if self.amd.available:
            if not self.amd.apply(int(self.filter_settings.saturation)):
                msg += " Saturation AMD refusée par le pilote."
        self.filter_status.setText(msg)

    def _remove_filter(self) -> None:
        self.display.restore()
        self.amd.restore()

    def _refresh_preview(self) -> None:
        w, band = 640, 36
        lut = display.lut8(self.filter_settings)
        rows: list[bytes] = []
        gray = bytearray()
        for x in range(w):
            v = int(x / (w - 1) * 255) // 16 * 17  # 16 paliers de gris
            gray += bytes((v, v, v))
        color_rows = []
        for y in range(band):
            line = bytearray()
            val = 0.08 + 0.55 * y / (band - 1)  # couleurs sombres à moyennes
            for x in range(w):
                r, g, b = colorsys.hsv_to_rgb(x / w, 0.6, val)
                line += bytes((int(r * 255), int(g * 255), int(b * 255)))
            color_rows.append(bytes(line))

        def filt(row: bytes) -> bytes:
            out = bytearray(len(row))
            out[0::3] = bytes(lut[0][c] for c in row[0::3])
            out[1::3] = bytes(lut[1][c] for c in row[1::3])
            out[2::3] = bytes(lut[2][c] for c in row[2::3])
            return bytes(out)

        gray_b = bytes(gray)
        rows += [gray_b] * band + [filt(gray_b)] * band
        rows += color_rows + [filt(r) for r in color_rows]
        data = b"".join(rows)
        img = QImage(data, w, len(rows), w * 3, QImage.Format_RGB888).copy()
        self.preview.setPixmap(QPixmap.fromImage(img))

    def _filter_reset_linear(self) -> None:
        self.display.reset_linear()
        self.filter_status.setText("Écran remis en couleurs neutres (courbe linéaire).")

    # ----- Audio -----
    def _build_audio_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(_title("Égaliseur audio"))
        lay.addWidget(_note(
            "Égaliseur appliqué au son de ton casque par Equalizer APO (gratuit). Il s'active seulement "
            "quand le jeu est lancé et revient à plat ensuite. Le jeu n'est pas modifié."))
        self.eq_status = _note("")
        lay.addWidget(self.eq_status)
        recheck = QPushButton("Re-vérifier Equalizer APO")
        recheck.clicked.connect(self._eq_recheck)
        lay.addWidget(recheck, 0, Qt.AlignLeft)

        top = QHBoxLayout()
        self.eq_enabled = QCheckBox("Activer l'égaliseur en jeu")
        self.eq_enabled.setChecked(settings.get("eq_enabled", False))
        self.eq_enabled.toggled.connect(lambda v: (settings.set("eq_enabled", v), self._tick()))
        top.addWidget(self.eq_enabled)
        top.addStretch(1)
        top.addWidget(QLabel("Préréglage :"))
        self.eq_preset = QComboBox()
        self.eq_preset.addItems(list(audio.PRESETS) + ["Personnalisé"])
        self.eq_preset.setCurrentText(settings.get("eq_preset", "Plat"))
        self.eq_preset.textActivated.connect(self._eq_preset_chosen)
        top.addWidget(self.eq_preset)
        lay.addLayout(top)

        bands = QHBoxLayout()
        self.eq_sliders: list[QSlider] = []
        self.eq_value_labels: list[QLabel] = []
        for i, f in enumerate(audio.BANDS):
            col = QVBoxLayout()
            val = QLabel()
            val.setAlignment(Qt.AlignCenter)
            s = QSlider(Qt.Vertical)
            s.setRange(-12, 12)
            s.setValue(int(self.eq_gains[i]))
            s.setMinimumHeight(220)
            s.valueChanged.connect(lambda v, idx=i: self._eq_slider(idx, v))
            name = QLabel(f"{f // 1000}k" if f >= 1000 else str(f))
            name.setAlignment(Qt.AlignCenter)
            col.addWidget(val)
            col.addWidget(s, 1, Qt.AlignHCenter)
            col.addWidget(name)
            bands.addLayout(col)
            self.eq_sliders.append(s)
            self.eq_value_labels.append(val)
        lay.addLayout(bands)
        self.eq_preamp = _note("")
        lay.addWidget(self.eq_preamp)
        lay.addStretch(1)
        self._eq_refresh_labels()
        self._eq_recheck()
        return w

    def _eq_recheck(self) -> None:
        self.eq = audio.EqualizerAPO()
        self._eq_written = None
        if self.eq.available:
            self.eq_status.setText(f"Equalizer APO détecté ({self.eq.config_dir}). Vérifie dans son "
                                   "Configurator que ton casque est bien coché.")
        else:
            self.eq_status.setText("Equalizer APO n'est pas installé. Télécharge-le sur son site officiel "
                                   "(sourceforge.net/projects/equalizerapo), installe-le, coche ton casque, "
                                   "redémarre, puis clique sur « Re-vérifier ».")

    def _eq_slider(self, idx: int, value: int) -> None:
        self.eq_gains[idx] = float(value)
        if not getattr(self, "_loading_preset", False):
            self.eq_preset.setCurrentText("Personnalisé")
            settings.set("eq_preset", "Personnalisé")
        settings.set("eq_gains", self.eq_gains)
        self._eq_refresh_labels()
        if self._eq_written:
            self.eq.write(self.eq_gains, True)

    def _eq_preset_chosen(self, name: str) -> None:
        if name not in audio.PRESETS:
            return
        self._loading_preset = True
        for s, g in zip(self.eq_sliders, audio.PRESETS[name]):
            s.setValue(int(g))
        self._loading_preset = False
        settings.set("eq_preset", name)

    def _eq_refresh_labels(self) -> None:
        for lbl, g in zip(self.eq_value_labels, self.eq_gains):
            lbl.setText(f"{g:+.0f}")
        pre = -max(0.0, max(self.eq_gains))
        self.eq_preamp.setText(f"Pré-amplification automatique : {pre:+.0f} dB (évite la saturation).")

    # ----- PC -----
    def _build_pc_tab(self) -> QWidget:
        w = QWidget()
        outer = QVBoxLayout(w)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        lay = QVBoxLayout(inner)

        lay.addWidget(_title("Note du PC"))
        row = QHBoxLayout()
        self.analyze_btn = QPushButton("Analyser le PC")
        self.analyze_btn.clicked.connect(self._analyze)
        row.addWidget(self.analyze_btn)
        self.score_label = QLabel("—/100")
        self.score_label.setObjectName("score")  # grande note, style dans theme.py
        row.addWidget(self.score_label)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(_note("Note estimée à partir de règles simples (RAM, pilotes, réglages Windows, charge "
                            "en arrière-plan). Ce n'est pas un benchmark."))
        self.pc_text = QPlainTextEdit(readOnly=True)
        self.pc_text.setMinimumHeight(190)
        lay.addWidget(self.pc_text)

        lay.addWidget(_title("Optimisations Windows"))
        lay.addWidget(_note("Chaque réglage est sauvegardé avant d'être modifié et peut être annulé seul, "
                            "ou avec « Tout remettre d'origine »."))
        self.tweak_rows: dict[str, tuple[QLabel, QPushButton]] = {}
        for t in winopt.TWEAKS:
            box = QGroupBox(t.label)
            bl = QHBoxLayout(box)
            desc = _note(t.description)
            state = QLabel()
            state.setMinimumWidth(90)
            btn = QPushButton()
            btn.setMinimumWidth(100)
            btn.clicked.connect(lambda _=False, tw=t: self._toggle_tweak(tw))
            bl.addWidget(desc, 1)
            bl.addWidget(state)
            bl.addWidget(btn)
            lay.addWidget(box)
            self.tweak_rows[t.id] = (state, btn)
        lay.addStretch(1)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        return w

    def _analyze(self) -> None:
        self.analyze_btn.setEnabled(False)
        self.pc_text.setPlainText("Analyse en cours…")
        self._run(diagnostics.analyze, self._analyze_done, self._analyze_error)

    def _analyze_done(self, rep: diagnostics.PcReport) -> None:
        self.analyze_btn.setEnabled(True)
        self.score_label.setText(f"{rep.score}/100")
        lines = [f"{k} : {v}" for k, v in rep.specs]
        lines.append("")
        if rep.issues:
            lines.append("Ce qui ralentit ton PC :")
            for i in rep.issues:
                lines.append(f"  -{i.penalty:>2} pts  {i.text}")
                lines.append(f"           → {i.fix}")
        else:
            lines.append("Rien à signaler.")
        self.pc_text.setPlainText("\n".join(lines))

    def _analyze_error(self, err: str) -> None:
        self.analyze_btn.setEnabled(True)
        self.pc_text.setPlainText(f"Erreur pendant l'analyse : {err}")

    def _refresh_tweaks(self) -> None:
        for t in winopt.TWEAKS:
            state, btn = self.tweak_rows[t.id]
            try:
                applied = t.is_applied()
            except OSError:
                applied = False
            state.setText("Activé" if applied else "Désactivé")
            btn.setText("Annuler" if applied else "Appliquer")

    def _toggle_tweak(self, t: winopt.Tweak) -> None:
        try:
            if t.is_applied():
                if not t.revert():
                    QMessageBox.information(self, APP_NAME, "Ce réglage était déjà actif avant l'application : "
                                            "rien à annuler.")
            else:
                t.apply()
                if t.needs_reboot:
                    QMessageBox.information(self, APP_NAME, "Réglage appliqué. Redémarre le PC pour qu'il prenne effet.")
        except (OSError, RuntimeError) as e:
            QMessageBox.warning(self, APP_NAME, str(e))
        self._refresh_tweaks()

    # ----- Réseau -----
    def _build_network_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(_title("Diagnostic réseau"))
        lay.addWidget(_note("Mesure la latence, le jitter (variation) et la perte de paquets vers ta box et "
                            "vers Internet, puis indique d'où vient le lag."))
        self.net_btn = QPushButton("Lancer le test (≈ 5 s)")
        self.net_btn.clicked.connect(self._net_test)
        lay.addWidget(self.net_btn, 0, Qt.AlignLeft)
        self.net_conn = QLabel("")
        lay.addWidget(self.net_conn)
        self.net_table = QTableWidget(0, 6)
        self.net_table.setHorizontalHeaderLabels(["Cible", "Adresse", "Moyenne", "Min / Max", "Jitter", "Perte"])
        self.net_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.net_table.verticalHeader().setVisible(False)
        self.net_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.net_table.setMaximumHeight(160)
        lay.addWidget(self.net_table)
        self.net_diag = _note("")
        lay.addWidget(self.net_diag)
        lay.addStretch(1)
        return w

    def _net_test(self) -> None:
        self.net_btn.setEnabled(False)
        self.net_diag.setText("Test en cours…")
        self._run(network.run_test, self._net_done, self._net_error)

    def _net_done(self, rep: network.NetworkReport) -> None:
        self.net_btn.setEnabled(True)
        self.net_conn.setText(f"Connexion : {rep.connection}")
        self.net_table.setRowCount(len(rep.results))
        for r, s in enumerate(rep.results):
            cells = [s.label, s.target,
                     f"{s.avg:.0f} ms" if s.avg is not None else "—",
                     f"{s.min:.0f} / {s.max:.0f} ms" if s.min is not None else "—",
                     f"{s.jitter:.1f} ms" if s.jitter is not None else "—",
                     f"{s.loss:.0f} %"]
            for c, text in enumerate(cells):
                self.net_table.setItem(r, c, QTableWidgetItem(text))
        self.net_diag.setText("\n".join("• " + m for m in rep.diagnosis))

    def _net_error(self, err: str) -> None:
        self.net_btn.setEnabled(True)
        self.net_diag.setText(f"Erreur : {err}")

    # ----- Priorité -----
    def _build_priority_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(_title("Priorité au jeu"))
        lay.addWidget(_note("Pendant que le jeu tourne, les applis cochées sont bridées, puis remises comme "
                            "avant quand le jeu se ferme. Le processus du jeu n'est jamais touché."))
        self.prio_enabled = QCheckBox("Activer la priorité au jeu")
        self.prio_enabled.setChecked(settings.get("prio_enabled", False))
        self.prio_enabled.toggled.connect(lambda v: (settings.set("prio_enabled", v), self._tick()))
        lay.addWidget(self.prio_enabled)

        modes = QHBoxLayout()
        self.mode_low = QRadioButton("Priorité basse (recommandé)")
        self.mode_suspend = QRadioButton("Suspendre complètement")
        grp = QButtonGroup(w)
        grp.addButton(self.mode_low)
        grp.addButton(self.mode_suspend)
        (self.mode_suspend if self.prio_mode == priority.MODE_SUSPEND else self.mode_low).setChecked(True)
        self.mode_low.toggled.connect(self._prio_mode_changed)
        modes.addWidget(self.mode_low)
        modes.addWidget(self.mode_suspend)
        modes.addStretch(1)
        lay.addLayout(modes)

        self.prio_list = QVBoxLayout()
        self.prio_checks: dict[str, QCheckBox] = {}
        for name, on in self.prio_apps.items():
            self._add_prio_check(name, on)
        lay.addLayout(self.prio_list)
        add = QHBoxLayout()
        self.prio_new = QLineEdit(placeholderText="Ajouter un programme (ex. : obs64.exe)")
        add_btn = QPushButton("Ajouter")
        add_btn.clicked.connect(self._prio_add)
        add.addWidget(self.prio_new)
        add.addWidget(add_btn)
        lay.addLayout(add)
        self.prio_status = _note("")
        lay.addWidget(self.prio_status)
        lay.addStretch(1)
        return w

    def _add_prio_check(self, name: str, on: bool) -> None:
        cb = QCheckBox(name + ("  (coupe le vocal si suspendu)" if name == "discord.exe" else ""))
        cb.setChecked(on)
        cb.toggled.connect(lambda v, n=name: self._prio_toggle(n, v))
        self.prio_list.addWidget(cb)
        self.prio_checks[name] = cb

    def _prio_toggle(self, name: str, on: bool) -> None:
        self.prio_apps[name] = on
        settings.set("prio_apps", self.prio_apps)
        if not on:
            self.prio.release()  # sera ré-appliqué au prochain tick pour les applis encore cochées

    def _prio_add(self) -> None:
        name = self.prio_new.text().strip().lower()
        if not name:
            return
        if not name.endswith(".exe"):
            name += ".exe"
        if name in lock.TARGET_PROCESSES or name in lock.LAUNCHERS or name in self.prio_checks:
            return
        self.prio_apps[name] = True
        settings.set("prio_apps", self.prio_apps)
        self._add_prio_check(name, True)
        self.prio_new.clear()

    def _prio_mode_changed(self) -> None:
        self.prio_mode = priority.MODE_LOW if self.mode_low.isChecked() else priority.MODE_SUSPEND
        settings.set("prio_mode", self.prio_mode)
        self.prio.release()

    # ----- Freezes -----
    def _build_freeze_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(_title("Freezes expliqués"))
        lay.addWidget(_note(f"Quand le jeu freeze, appuie sur {HOTKEY_TEXT} : l'application analyse les 10 dernières "
                            "secondes (processeur, RAM, disque, programmes en arrière-plan) et note la cause "
                            "probable ici et dans freezes.log."))
        btn = QPushButton("Analyser maintenant")
        btn.clicked.connect(self._freeze_snapshot)
        lay.addWidget(btn, 0, Qt.AlignLeft)
        self.freeze_log = QPlainTextEdit(readOnly=True)
        lay.addWidget(self.freeze_log, 1)
        return w

    def _freeze_snapshot(self) -> None:
        self._run(self.monitor.snapshot, self.freeze_log.appendPlainText,
                  lambda e: self.freeze_log.appendPlainText(f"Erreur : {e}"))

    # ----- Profils -----
    def _build_profiles_tab(self) -> QWidget:
        w = QWidget()
        outer = QVBoxLayout(w)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.addWidget(_title("Profils"))
        lay.addWidget(_note("Un profil règle tout d'un coup (Windows, écran, son, priorité, carte graphique). "
                            "Tu peux ensuite ajuster chaque onglet. Tout reste annulable avec « Tout remettre d'origine »."))
        for p in profiles.PROFILES:
            box = QGroupBox(p.name.replace("&", "&&"))  # « & » seul = raccourci clavier souligné
            bl = QHBoxLayout(box)
            bl.addWidget(_note(p.description), 1)
            btn = QPushButton("Appliquer")
            btn.setMinimumWidth(110)
            btn.clicked.connect(lambda _=False, pr=p: self._apply_profile(pr))
            bl.addWidget(btn)
            lay.addWidget(box)
        self.profile_status = _note("")
        lay.addWidget(self.profile_status)
        lay.addStretch(1)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        return w

    def _apply_profile(self, p: profiles.Profile) -> None:
        tweaks = {t.id: t for t in winopt.TWEAKS}
        todo = [tweaks[i] for i in p.tweaks if i in tweaks and not tweaks[i].is_applied()]
        lines = [f"Appliquer le profil « {p.name} » ?"]
        if todo:
            lines.append("\nRéglages Windows modifiés :\n" + "\n".join("  • " + t.label for t in todo))
        if p.gpu_autoclose:
            lines.append(f"\nPendant les parties, les programmes qui utilisent plus de {p.gpu_threshold} % de la carte "
                         "graphique seront fermés automatiquement (travail non enregistré perdu).")
        if p.prio_mode == priority.MODE_SUSPEND and p.prio_enabled:
            lines.append("\nLes applis cochées dans « Priorité » seront suspendues pendant les parties.")
        if QMessageBox.question(self, APP_NAME, "\n".join(lines)) != QMessageBox.Yes:
            return
        errors, reboot = [], False
        for t in todo:
            try:
                t.apply()
                reboot = reboot or t.needs_reboot
            except (OSError, RuntimeError) as e:
                errors.append(f"{t.label} : {e}")
        if p.filter_preset:
            self._filter_preset_chosen(p.filter_preset)
        if p.filter_enabled is not None:
            self.filter_enabled.setChecked(p.filter_enabled)
        if p.eq_preset:
            self.eq_preset.setCurrentText(p.eq_preset)
            self._eq_preset_chosen(p.eq_preset)
        if p.eq_enabled is not None:
            self.eq_enabled.setChecked(p.eq_enabled)
        if p.prio_mode:
            (self.mode_suspend if p.prio_mode == priority.MODE_SUSPEND else self.mode_low).setChecked(True)
        if p.prio_enabled is not None:
            self.prio_enabled.setChecked(p.prio_enabled)
        if p.gpu_threshold is not None:
            self.gpu_threshold.setValue(p.gpu_threshold)
        if p.gpu_autoclose is not None:
            self.gpu_auto.setChecked(p.gpu_autoclose)
        settings.set("profile", p.name)
        self._refresh_tweaks()
        msg = f"Profil « {p.name} » appliqué."
        if reboot:
            msg += " Redémarre le PC pour que tous les réglages prennent effet."
        if errors:
            msg += "\nNon appliqué : " + " ; ".join(errors)
        self.profile_status.setText(msg)
        self._tick()

    # ----- Input lag -----
    def _build_latency_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(_title("Input lag"))
        lay.addWidget(_note(
            "1) « Analyser » vérifie Windows, l'écran, les surcouches et les réglages du jeu lancé "
            "(lus, jamais modifiés). "
            "2) « Tester la souris » mesure sa fréquence réelle : bouge-la en cercles rapides pendant 4 s. "
            "3) « Mesurer en jeu » enregistre 20 s de partie avec PresentMon (Intel) : FPS, latence de la carte "
            "graphique, mode d'affichage et input lag. Raccourci en partie : Ctrl + Maj + F10."))
        row = QHBoxLayout()
        self.lat_btn = QPushButton("Analyser le PC et le jeu")
        self.lat_btn.clicked.connect(self._lat_analyze)
        self.mouse_btn = QPushButton("Tester la souris (4 s)")
        self.mouse_btn.clicked.connect(self._lat_mouse)
        self.measure_btn = QPushButton("Mesurer en jeu (20 s)")
        self.measure_btn.clicked.connect(lambda: self._lat_measure(delay=5))
        self.pm_btn = QPushButton(f"Installer PresentMon {latency.PRESENTMON_VERSION} (Intel, 0,9 Mo)")
        self.pm_btn.clicked.connect(self._lat_download_pm)
        for b in (self.lat_btn, self.mouse_btn, self.measure_btn, self.pm_btn):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.lat_status = _note("")
        lay.addWidget(self.lat_status)
        self.lat_table = QTableWidget(0, 4)
        self.lat_table.setHorizontalHeaderLabels(["", "Élément", "État", "Que faire"])
        hh = self.lat_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.Interactive)
        hh.setSectionResizeMode(3, QHeaderView.Stretch)
        self.lat_table.setColumnWidth(2, 260)
        self.lat_table.verticalHeader().setVisible(False)
        self.lat_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.lat_table.setWordWrap(True)
        lay.addWidget(self.lat_table, 1)
        self._lat_sections: dict[str, list[latency.Check]] = {}
        self._refresh_pm_button()
        return w

    def _refresh_pm_button(self) -> None:
        found = latency.find_presentmon()
        self.pm_btn.setVisible(found is None)

    def _lat_render(self) -> None:
        rows: list[latency.Check] = []
        for name in ("mesure", "souris", "analyse"):
            if name in self._lat_sections:
                header = {"mesure": "— Mesure en jeu —", "souris": "— Souris —", "analyse": "— PC et réglages —"}[name]
                rows.append(latency.Check(header, "", "", ""))
                rows += self._lat_sections[name]
        self.lat_table.setRowCount(len(rows))
        for r, c in enumerate(rows):
            sym, color = STATUS_STYLE.get(c.status, ("", "#e6e8eb"))
            items = [QTableWidgetItem(sym), QTableWidgetItem(c.title), QTableWidgetItem(c.detail), QTableWidgetItem(c.fix)]
            items[0].setForeground(QColor(color))
            if not c.status:
                f = items[1].font()
                f.setBold(True)
                items[1].setFont(f)
            for col, it in enumerate(items):
                self.lat_table.setItem(r, col, it)
        self.lat_table.resizeRowsToContents()

    def _lat_analyze(self) -> None:
        self.lat_btn.setEnabled(False)
        self.lat_status.setText("Analyse en cours…")

        def done(checks):
            self.lat_btn.setEnabled(True)
            self.lat_status.setText("")
            self._lat_sections["analyse"] = checks
            self._lat_render()

        def fail(e):
            self.lat_btn.setEnabled(True)
            self.lat_status.setText(f"Erreur : {e}")

        self._run(latency.full_analysis, done, fail)

    def _lat_mouse(self) -> None:
        self.mouse_btn.setEnabled(False)
        self.lat_status.setText("Bouge la souris en cercles rapides pendant 4 secondes…")

        def done(res):
            self.mouse_btn.setEnabled(True)
            hz, n = res
            self.lat_status.setText(f"{n} mouvements reçus.")
            self._lat_sections["souris"] = [latency.polling_verdict(hz)]
            self._lat_render()

        def fail(e):
            self.mouse_btn.setEnabled(True)
            self.lat_status.setText(f"Erreur : {e}")

        self._run(latency.measure_mouse_polling, done, fail)

    def _lat_measure(self, delay: int = 0) -> None:
        if not self.measure_btn.isEnabled():
            return
        if latency.find_presentmon() is None:
            self.lat_status.setText("Installe d'abord PresentMon avec le bouton ci-dessus.")
            return
        if not self._last_state.running:
            self.lat_status.setText(f"Lance {NAMES_OR} et entre en jeu avant de mesurer.")
            return
        self.measure_btn.setEnabled(False)
        self.lat_status.setText((f"Retourne en partie : la mesure commence dans {delay} s et dure 20 s. "
                                 if delay else "Mesure en cours (20 s). ")
                                + "Joue normalement en bougeant la souris.")

        def job():
            if delay:
                time.sleep(delay)
            return latency.capture_in_game(20)

        def done(stats):
            self.measure_btn.setEnabled(True)
            self.lat_status.setText(f"Mesure terminée : {stats.frames} images analysées.")
            self._lat_sections["mesure"] = stats.verdict
            self._lat_render()
            self.tabs.setCurrentWidget(self.lat_table.parentWidget())

        def fail(e):
            self.measure_btn.setEnabled(True)
            self.lat_status.setText(f"Mesure impossible : {e}")

        self._run(job, done, fail)

    def _lat_download_pm(self) -> None:
        if QMessageBox.question(
                self, APP_NAME,
                f"Télécharger PresentMon {latency.PRESENTMON_VERSION} (outil open source d'Intel, 0,9 Mo) depuis "
                "github.com/GameTechDev/PresentMon ?\nIl lit les statistiques d'affichage de Windows, sans toucher au jeu.") \
                != QMessageBox.Yes:
            return
        self.pm_btn.setEnabled(False)
        self.lat_status.setText("Téléchargement de PresentMon…")

        def done(path):
            self.pm_btn.setEnabled(True)
            self.lat_status.setText(f"PresentMon installé : {path}")
            self._refresh_pm_button()

        def fail(e):
            self.pm_btn.setEnabled(True)
            self.lat_status.setText(f"Téléchargement impossible : {e}")

        self._run(latency.download_presentmon, done, fail)

    # ----- Carte graphique -----
    def _build_gpu_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(_title("Programmes qui utilisent la carte graphique"))
        lay.addWidget(_note("Mesure l'utilisation GPU de chaque programme (comme le Gestionnaire des tâches). "
                            "Le jeu, son lanceur, Windows, le pilote graphique, Discord "
                            "et les logiciels de clip sont protégés et ne sont jamais fermés."))
        row = QHBoxLayout()
        self.gpu_scan_btn = QPushButton("Analyser l'utilisation GPU")
        self.gpu_scan_btn.clicked.connect(self._gpu_scan)
        self.gpu_close_btn = QPushButton("Fermer la sélection")
        self.gpu_close_btn.setObjectName("danger")
        self.gpu_close_btn.clicked.connect(self._gpu_close_selected)
        row.addWidget(self.gpu_scan_btn)
        row.addWidget(self.gpu_close_btn)
        row.addStretch(1)
        lay.addLayout(row)
        self.gpu_table = QTableWidget(0, 4)
        self.gpu_table.setHorizontalHeaderLabels(["Programme", "PID", "GPU", "Statut"])
        self.gpu_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.gpu_table.verticalHeader().setVisible(False)
        self.gpu_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.gpu_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.gpu_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        lay.addWidget(self.gpu_table, 1)

        auto = QHBoxLayout()
        self.gpu_auto = QCheckBox("Pendant que le jeu tourne, fermer automatiquement les programmes qui utilisent plus de")
        self.gpu_auto.setChecked(settings.get("gpu_auto", False))
        self.gpu_auto.toggled.connect(lambda v: settings.set("gpu_auto", v))
        self.gpu_threshold = QSpinBox()
        self.gpu_threshold.setRange(1, 50)
        self.gpu_threshold.setSuffix(" % du GPU")
        self.gpu_threshold.setValue(int(settings.get("gpu_threshold", 5)))
        self.gpu_threshold.valueChanged.connect(lambda v: settings.set("gpu_threshold", v))
        auto.addWidget(self.gpu_auto)
        auto.addWidget(self.gpu_threshold)
        auto.addStretch(1)
        lay.addLayout(auto)
        lay.addWidget(_note("Attention : un programme fermé perd son travail non enregistré (onglets, fichiers ouverts)."))
        self.gpu_log = QPlainTextEdit(readOnly=True)
        self.gpu_log.setMaximumHeight(120)
        lay.addWidget(self.gpu_log)
        self._gpu_rows: list[gpuprocs.GpuProc] = []
        return w

    def _gpu_scan(self) -> None:
        self.gpu_scan_btn.setEnabled(False)

        def done(procs):
            self.gpu_scan_btn.setEnabled(True)
            self._gpu_rows = procs
            self.gpu_table.setRowCount(len(procs))
            for r, p in enumerate(procs):
                cells = [p.name, str(p.pid), f"{p.gpu:.1f} %", "Protégé" if p.protected else "Peut être fermé"]
                for c, text in enumerate(cells):
                    it = QTableWidgetItem(text)
                    if p.protected:
                        it.setForeground(QColor("#7b828c"))
                    self.gpu_table.setItem(r, c, it)
            if not procs:
                self.gpu_log.appendPlainText("Aucun programme n'utilise la carte graphique en ce moment.")

        def fail(e):
            self.gpu_scan_btn.setEnabled(True)
            self.gpu_log.appendPlainText(f"Erreur : {e}")

        self._run(gpuprocs.sample_gpu, done, fail)

    def _gpu_close_selected(self) -> None:
        rows = sorted({i.row() for i in self.gpu_table.selectedItems()})
        targets = [self._gpu_rows[r] for r in rows if r < len(self._gpu_rows) and not self._gpu_rows[r].protected]
        if not targets:
            self.gpu_log.appendPlainText("Sélectionne au moins un programme non protégé.")
            return
        names = "\n".join(f"  • {p.name} (PID {p.pid}, {p.gpu:.1f} %)" for p in targets)
        if QMessageBox.question(self, APP_NAME, f"Fermer ces programmes ?\n{names}\n\nLeur travail non enregistré "
                                "sera perdu.") != QMessageBox.Yes:
            return
        for p in targets:
            self.gpu_log.appendPlainText(gpuprocs.close_process(p.pid))
        self._gpu_scan()

    def _gpu_auto_done(self, procs) -> None:
        self._gpu_scan_busy = False
        if not (self.gpu_auto.isChecked() and self._last_state.running):
            return
        limit = self.gpu_threshold.value()
        for p in procs:
            if not p.protected and p.gpu >= limit:
                msg = gpuprocs.close_process(p.pid)
                self.gpu_log.appendPlainText(f"[{time.strftime('%H:%M:%S')}] Auto ({p.gpu:.0f} % GPU) : {msg}")

    # ----- Boucle principale -----
    def _tick(self) -> None:
        table = lock.process_table()
        st = lock.game_state(table)
        self._last_state = st

        # Filtre écran : seulement jeu au premier plan.
        want_filter = self.filter_enabled.isChecked() and st.foreground
        if want_filter and not self.display.active:
            self._apply_filter_now()
        elif not want_filter and self.display.active:
            self._remove_filter()
            self.filter_status.setText("Filtre retiré (le jeu n'est pas au premier plan).")
        elif self.display.active:
            self.display.reassert()

        # Fermeture auto des programmes gourmands en GPU : seulement jeu lancé, scan toutes les 15 s.
        if (st.running and self.gpu_auto.isChecked() and not self._gpu_scan_busy
                and time.time() - self._gpu_last_scan > 15):
            self._gpu_scan_busy = True
            self._gpu_last_scan = time.time()
            self._run(gpuprocs.sample_gpu, self._gpu_auto_done, lambda e: setattr(self, "_gpu_scan_busy", False))

        # Égaliseur : seulement jeu lancé.
        want_eq = self.eq_enabled.isChecked() and st.running
        if self.eq.available and want_eq != self._eq_written and (self.eq_enabled.isChecked() or self._eq_written):
            try:
                self.eq.write(self.eq_gains, want_eq)
                self._eq_written = want_eq
            except OSError as e:
                self.eq_status.setText(f"Impossible d'écrire la config Equalizer APO : {e}")

        # Module Ultra-Low Latency : daemons du Mode Jeu Actif.
        try:
            self.ultra.on_tick(st, table)
        except Exception as e:  # noqa: BLE001 - un daemon ne doit jamais bloquer la boucle
            from .syscore import log
            log.error("Daemons : %s", e)

        # Priorité : seulement jeu lancé.
        apps = {n for n, on in self.prio_apps.items() if on}
        self.prio.update(table, self.prio_enabled.isChecked() and st.running, apps, self.prio_mode)
        self.prio_status.setText(self.prio.summary())

        if st.foreground:
            self.game_label.setText(f"● {st.label} au premier plan")
            self.game_label.setProperty("state", "fg")
        elif st.running:
            self.game_label.setText(f"● {st.label} lancé (en arrière-plan)")
            self.game_label.setProperty("state", "bg")
        else:
            self.game_label.setText("○ Aucun jeu détecté — rien n'est appliqué")
            self.game_label.setProperty("state", "off")
        self.game_label.style().unpolish(self.game_label)
        self.game_label.style().polish(self.game_label)
        actifs = [n for n, on in (("filtre", self.display.active), ("vibrance", self.amd.active),
                                  ("égaliseur", bool(self._eq_written)),
                                  ("priorité", bool(self.prio.touched))) if on]
        self.effects_label.setText("Actifs : " + (", ".join(actifs) if actifs else "aucun"))
        self._update_chrome(st)

    def _run(self, fn, on_done, on_error) -> None:
        task = Task(fn)
        task.setAutoDelete(False)
        self._tasks.append(task)

        def finish(cb):
            def inner(v):
                if task in self._tasks:
                    self._tasks.remove(task)
                cb(v)
            return inner

        task.signals.done.connect(finish(on_done))
        task.signals.error.connect(finish(on_error))
        self.pool.start(task)

    def _restore_everything(self) -> None:
        if QMessageBox.question(self, APP_NAME, "Remettre tous les réglages modifiés par l'application comme "
                                "avant (Windows, écran, son, priorités) ?") != QMessageBox.Yes:
            return
        self.filter_enabled.setChecked(False)
        self.eq_enabled.setChecked(False)
        self.prio_enabled.setChecked(False)
        self.gpu_auto.setChecked(False)
        self._remove_filter()
        display.restore_gamma_range()
        self.prio.release()
        try:
            self.eq.uninstall()
        except OSError:
            pass
        self._eq_written = None
        self.ultra.game_btn.setChecked(False)
        ultra_errors = self.ultra.restore_everything()
        reverted = winopt.revert_all()
        self._refresh_tweaks()
        msg = "Tout est remis d'origine."
        if reverted:
            msg += "\nRéglages Windows restaurés : " + ", ".join(reverted)
        msg += "\nModule Ultra-Low Latency restauré."
        if ultra_errors:
            msg += "\nErreurs : " + " ; ".join(ultra_errors[:5])
        QMessageBox.information(self, APP_NAME, msg)

    def closeEvent(self, event) -> None:  # noqa: N802
        self.timer.stop()
        self._remove_filter()
        if self.eq.available and self._eq_written:
            try:
                self.eq.write(self.eq_gains, False)
            except OSError:
                pass
        self.prio.release()
        self.monitor.stop()
        self.hotkey.stop()
        self.hotkey_measure.stop()
        self.ultra.stop_daemons()
        super().closeEvent(event)


# Feuille de style de l'application : thème Luna (Windows XP), défini dans theme.py.
STYLE = theme.stylesheet()
