"""Onglet « Ultra-Low Latency » : réglages par catégorie, profils, daemons temps réel,
interruptions PCIe, démarrage et checklist manuelle."""
from __future__ import annotations

import time

import psutil
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
    QPlainTextEdit, QPushButton, QRadioButton, QScrollArea, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from . import catalog as C
from . import APP_NAME, daemons, pcie, startup, syscore
from .games import NAMES_OR
from .store import settings

# Badges (fond, texte) et couleurs d'état du thème Luna, lisibles sur fond blanc.
RISK_COLORS = {C.SAFE: ("#c9f0c0", "#1d5c12"), C.ADV: ("#c7dcff", "#0b3a8f"),
               C.EXPERT: ("#ffe1a8", "#7a4700"), C.DANGER: ("#ffc4b8", "#8a1b0b")}
REBOOT_BADGE = ("#e6dcff", "#4a2a8f")
STATE_TEXT = {"on": ("● Actif", "#1d7a12"), "off": ("○ Inactif", "#666666"), "partial": ("◐ Partiel", "#9a6200"),
              "na": ("— Non applicable", "#8a8a8a"), "?": ("…", "#8a8a8a")}

CHECKLIST = {
    "BIOS": ["XMP / EXPO activé (RAM à sa vitesse nominale)", "Above 4G Decoding + Resizable BAR activés",
             "Global C-States désactivés (plus de chauffe au repos)", "Spread Spectrum désactivé",
             "fTPM et Secure Boot : NE PAS désactiver — Call of Duty (Ricochet) les exige",
             "Slot PCIe de la carte graphique à sa génération maximale", "HPET du BIOS désactivé (si l'option existe)"],
    "Vodka RDNA": ["Upscaler sur FSR (menu F10) : les options DLSS ne servent à rien sur une carte AMD",
                   "Pour la réactivité : génération d'images désactivée, puis Anti-Lag 2 activé (menu F10)",
                   "Pour la fluidité : génération d'images 2x, Anti-Lag 2 laissé désactivé",
                   "V-Sync désactivée et « Allow tearing » activé dans le lanceur",
                   "Laisser finir la compilation des shaders au premier lancement (10 à 25 min)",
                   "Si les FPS sont bas : FSR « balanced » / « performance », puis préréglage graphique plus bas"],
    "LARP More Better": ["Upscaler sur FSR ou XeSS : DLSS et Reflex ne marchent que sur NVIDIA",
                         "Pour la réactivité : génération d'images sur « off »",
                         "V-Sync désactivée et « Disable tearing » désactivé",
                         "Laisser finir la préparation des textures et des shaders avant de jouer",
                         "Si les FPS sont bas : « Upscaling quality » sur « perf », puis préréglage Series S"],
    "Warzone": ["V-Sync désactivée", "AMD Anti-Lag 2 activé (NVIDIA : Reflex Activé + Boost)",
                "Génération d'images (FSR / DLSS FG) désactivée",
                "Limite de FPS ~5 % sous la moyenne si le GPU est à 99 % (vérifier avec « Mesurer en jeu »)",
                "Tester « Plein écran » contre « Plein écran fenêtré » avec la mesure PresentMon",
                "Souris à 1000 Hz minimum dans G HUB"],
}


def _badge(text: str, colors: tuple[str, str]) -> QLabel:
    bg, fg = colors
    b = QLabel(text)
    b.setStyleSheet(f"background:{bg};color:{fg};border-radius:3px;padding:1px 7px;font-weight:bold;")
    return b


class TweakRow(QFrame):
    def __init__(self, panel: "UltraPanel", t: C.UTweak):
        super().__init__()
        self.panel, self.t = panel, t
        self.setObjectName("tweakrow")
        lay = QGridLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        head = QHBoxLayout()
        title = QLabel(t.label)
        title.setStyleSheet("font-weight:bold;")
        title.setWordWrap(True)
        head.addWidget(title, 1)
        head.addWidget(_badge(t.risk, RISK_COLORS[t.risk]))
        if t.reboot:
            head.addWidget(_badge("↻ redémarrage", REBOOT_BADGE))
        if t.irreversible:
            head.addWidget(_badge("irréversible", RISK_COLORS[C.DANGER]))
        lay.addLayout(head, 0, 0, 1, 3)
        desc = QLabel(t.description)
        desc.setWordWrap(True)
        desc.setObjectName("note")
        lay.addWidget(desc, 1, 0, 1, 3)
        self.combo = None
        if t.options:
            self.combo = QComboBox()
            for label, key in t.options.items():
                self.combo.addItem(label, key)
            cur = C.applied_option(t) or t.default
            idx = self.combo.findData(cur)
            self.combo.setCurrentIndex(max(idx, 0))
            lay.addWidget(self.combo, 2, 0)
        self.state = QLabel("…")
        lay.addWidget(self.state, 2, 1, Qt.AlignRight)
        self.btn = QPushButton("Appliquer")
        self.btn.setMinimumWidth(110)
        self.btn.clicked.connect(self._clicked)
        lay.addWidget(self.btn, 2, 2)
        lay.setColumnStretch(0, 1)

    def option(self) -> str | None:
        return self.combo.currentData() if self.combo else None

    def set_state(self, st: str) -> None:
        text, color = STATE_TEXT.get(st, STATE_TEXT["?"])
        backed = C.is_backed_up(self.t)
        if backed:
            text += " (modifié par l'application)"
        self.state.setText(text)
        self.state.setStyleSheet(f"color:{color};")
        same_opt = not self.combo or C.applied_option(self.t) == self.option()
        self.btn.setText("Restaurer" if backed and same_opt else "Appliquer")
        self.btn.setEnabled(st != "na" or backed)

    def _clicked(self) -> None:
        if self.btn.text() == "Restaurer":
            self.panel.run_job(lambda: C.revert(self.t), f"Restauration : {self.t.label}", [self])
        else:
            if not self.panel.confirm([self.t]):
                return
            opt = self.option()
            self.panel.run_job(lambda: C.apply(self.t, opt), f"Application : {self.t.label}", [self],
                               reboot=self.t.reboot)


class UltraPanel(QWidget):
    def __init__(self, main) -> None:
        super().__init__()
        self.main = main
        self.catalog: list[C.UTweak] = []
        self.rows: list[TweakRow] = []
        self.busy = False
        self.reboot_needed = False
        self.game_mode = False
        self.timer = daemons.TimerResolution()
        self.cleaner = daemons.StandbyCleaner()
        self.booster = daemons.GameBooster()
        self._was_running = False
        self._last_throttle = 0.0
        self._load_daemon_settings()

        root = QVBoxLayout(self)
        root.addWidget(self._build_header())
        self.sub = QTabWidget()
        root.addWidget(self.sub, 1)
        self.loading = QLabel("Lecture de l'état réel du système (registre, services, tâches, alimentation)…")
        self.sub.addTab(self.loading, "Chargement")
        self.sub.addTab(self._build_daemons_page(), "Daemons (Mode Jeu Actif)")
        self.sub.addTab(self._build_checklist_page(), "Checklist BIOS && jeu")
        self.privileges = syscore.enable_privileges()
        main._run(self._load, self._loaded, lambda e: self.loading.setText(f"Erreur de lecture : {e}"))

    # ----- En-tête -----
    def _build_header(self) -> QWidget:
        box = QGroupBox("Ultra-Low Input Lag && Kernel Latency")
        lay = QVBoxLayout(box)
        info = QHBoxLayout()
        self.admin_label = QLabel("Administrateur : " + ("oui" if syscore.is_admin() else "NON — relance l'application"))
        info.addWidget(self.admin_label)
        self.reboot_label = _badge("↻ Redémarrage requis pour certains réglages", REBOOT_BADGE)
        self.reboot_label.setVisible(False)
        info.addWidget(self.reboot_label)
        info.addStretch(1)
        rp = QPushButton("Créer un point de restauration")
        rp.clicked.connect(lambda: self.run_job(lambda: [] if syscore.create_restore_point()[0] else
                                                ["Point de restauration impossible (voir le journal)."],
                                                "Point de restauration Windows"))
        info.addWidget(rp)
        lay.addLayout(info)
        prof = QHBoxLayout()
        b1 = QPushButton("Compétitif (Sûr)")
        b1.clicked.connect(lambda: self._profile({C.SAFE}, "Compétitif (Sûr)"))
        b2 = QPushButton("Extrême (Max Perf)")
        b2.clicked.connect(lambda: self._profile({C.SAFE, C.ADV, C.EXPERT} | ({C.DANGER} if self.inc_danger.isChecked()
                                                                              else set()), "Extrême (Max Perf)"))
        self.inc_danger = QCheckBox("inclure les réglages Danger")
        self.game_btn = QPushButton("Mode Jeu Actif : OFF")
        self.game_btn.setCheckable(True)
        self.game_btn.toggled.connect(self._toggle_game_mode)
        b4 = QPushButton("Tout restaurer par défaut")
        b4.setObjectName("danger")
        b4.clicked.connect(self._restore_all)
        for w in (b1, b2, self.inc_danger, self.game_btn):
            prof.addWidget(w)
        prof.addStretch(1)
        prof.addWidget(b4)
        lay.addLayout(prof)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setObjectName("note")
        lay.addWidget(self.status)
        return box

    # ----- Chargement -----
    def _load(self):
        cat = C.build_catalog()
        devices = pcie.list_devices()
        dev_tweaks = pcie.build_device_tweaks(devices)
        entries = startup.list_entries()
        states = {t.id: C.state(t) for t in cat + dev_tweaks}
        return cat, devices, dev_tweaks, entries, states

    def _loaded(self, res) -> None:
        cat, devices, dev_tweaks, entries, states = res
        self.catalog, self.dev_tweaks, self.entries = cat, dev_tweaks, entries
        self.sub.removeTab(self.sub.indexOf(self.loading))
        pos = 0
        for cat_name in C.CATEGORIES:
            items = [t for t in cat if t.category == cat_name]
            if items:
                self.sub.insertTab(pos, self._page(items, cat_name), cat_name.split(" · ")[0] + " · " +
                                   cat_name.split(" · ")[1].split(",")[0].split(" &")[0])
                pos += 1
        self.sub.insertTab(pos, self._pcie_page(devices), "D · Interruptions")
        self.sub.insertTab(pos + 1, self._startup_page(), "Démarrage")
        for r in self.rows:
            r.set_state(states.get(r.t.id, "?"))
        self.sub.setCurrentIndex(0)
        n = sum(1 for k in C.state_store.keys() if k.startswith("t:"))
        self.status.setText(f"{len(cat) + len(dev_tweaks)} réglages lus. {n} modifiés par l'application (sauvegardés dans "
                            "backup_state.json). Journal : %LOCALAPPDATA%\\WZBoost\\wzboost.log")

    def _page(self, items: list[C.UTweak], title: str, intro: str = "") -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        if intro:
            n = QLabel(intro)
            n.setWordWrap(True)
            n.setObjectName("note")
            lay.addWidget(n)
        if title == C.CAT_H:
            n = QLabel("Ces réglages ne sont dans aucun profil : à n'utiliser que si le test réseau montre un problème. "
                       "Nagle ne concerne que le TCP, alors que les jeux en ligne utilisent l'UDP.")
            n.setWordWrap(True)
            n.setObjectName("note")
            lay.addWidget(n)
        for t in items:
            row = TweakRow(self, t)
            self.rows.append(row)
            lay.addWidget(row)
        lay.addStretch(1)
        scroll.setWidget(inner)
        return scroll

    def _pcie_page(self, devices) -> QWidget:
        phys, logical, smt = pcie.topology()
        intro = (f"Processeur : {phys} cœurs physiques, {logical} threads{' (SMT actif)' if smt else ''}. "
                 "Périphériques détectés : " + ", ".join(f"{d.name} [{d.kind}, MSI {d.msi_state()}]" for d in devices) +
                 ". Donne un cœur différent au GPU, à l'USB (souris) et à la carte réseau, en évitant le cœur 0. "
                 "Si un périphérique ne fonctionne plus après redémarrage : « Restaurer » sur sa ligne, ou point de "
                 "restauration.")
        return self._page(self.dev_tweaks, "PCIe", intro)

    def _startup_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        n = QLabel("Même mécanisme que le Gestionnaire des tâches > Démarrage. Réversible.")
        n.setObjectName("note")
        lay.addWidget(n)
        self.startup_rows: list[tuple[startup.StartupEntry, QLabel, QPushButton]] = []
        for e in self.entries:
            row = QFrame()
            row.setObjectName("tweakrow")
            rl = QHBoxLayout(row)
            txt = QLabel(f"<b>{e.name}</b><br><span style='color:#666666'>{e.source} — {e.command[:110]}</span>")
            txt.setWordWrap(True)
            st = QLabel()
            btn = QPushButton()
            btn.setMinimumWidth(110)
            btn.clicked.connect(lambda _=False, ent=e: self._toggle_startup(ent))
            rl.addWidget(txt, 1)
            rl.addWidget(st)
            rl.addWidget(btn)
            lay.addWidget(row)
            self.startup_rows.append((e, st, btn))
        lay.addStretch(1)
        scroll.setWidget(inner)
        self._refresh_startup()
        return scroll

    def _refresh_startup(self) -> None:
        for e, st, btn in self.startup_rows:
            on = e.enabled()
            t = startup.entry_tweak(e)
            st.setText("Activé" if on else "Désactivé")
            st.setStyleSheet(f"color:{'#1d7a12' if on else '#666666'};")
            btn.setText("Réactiver" if (not on and C.is_backed_up(t)) else ("Désactiver" if on else "—"))
            btn.setEnabled(on or C.is_backed_up(t))

    def _toggle_startup(self, e: startup.StartupEntry) -> None:
        t = startup.entry_tweak(e)
        job = (lambda: C.revert(t)) if C.is_backed_up(t) else (lambda: C.apply(t))
        self.run_job(job, f"Démarrage : {e.name}", after=self._refresh_startup)

    # ----- Exécution -----
    def confirm(self, tweaks: list[C.UTweak]) -> bool:
        danger = [t for t in tweaks if t.risk == C.DANGER]
        irrev = [t for t in tweaks if t.irreversible]
        if not danger and not irrev and len(tweaks) == 1:
            return True
        lines = [f"Appliquer {len(tweaks)} réglage(s) ?"]
        if danger:
            lines.append("\nRÉGLAGES DANGER (sécurité / stabilité) :\n" + "\n".join("  • " + t.label for t in danger))
        if irrev:
            lines.append("\nIRRÉVERSIBLES (réinstallation via le Microsoft Store) :\n" +
                         "\n".join("  • " + t.label for t in irrev))
        if any(t.reboot for t in tweaks):
            lines.append("\nCertains réglages ne prennent effet qu'après redémarrage.")
        return QMessageBox.question(self, APP_NAME, "\n".join(lines)) == QMessageBox.Yes

    def run_job(self, fn, title: str, rows: list[TweakRow] | None = None, reboot: bool = False, after=None) -> None:
        if self.busy:
            self.status.setText("Une opération est déjà en cours…")
            return
        self.busy = True
        self.status.setText(title + "…")

        def job():
            errors = []
            if not settings.get("restore_point_done"):
                ok, msg = syscore.create_restore_point()
                errors.append(msg) if not ok else None
                settings.set("restore_point_done", True)
            errors += fn() or []
            states = {r.t.id: C.state(r.t, r.option()) for r in (rows if rows is not None else self.rows)}
            return errors, states

        def done(res):
            self.busy = False
            errors, states = res
            for r in self.rows:
                if r.t.id in states:
                    r.set_state(states[r.t.id])
            if reboot and not errors:
                self.reboot_needed = True
                self.reboot_label.setVisible(True)
            self.status.setText(title + (" : terminé." if not errors else " : terminé avec erreurs :\n• " +
                                         "\n• ".join(errors[:8])))
            if after:
                after()

        def fail(e):
            self.busy = False
            self.status.setText(f"{title} : erreur {e}")

        self.main._run(job, done, fail)

    def _profile(self, risks: set[str], name: str) -> None:
        if not self.catalog:
            return
        sel = C.profile_selection(self.catalog, risks)
        if not self.confirm(sel):
            return
        reboot = any(t.reboot for t in sel)
        options = {r.t.id: r.option() for r in self.rows}

        def job():
            errs = []
            for t in sel:
                errs += C.apply(t, options.get(t.id))
            return errs

        self.run_job(job, f"Profil {name} ({len(sel)} réglages)", reboot=reboot)

    def _restore_all(self) -> None:
        if QMessageBox.question(self, APP_NAME, "Restaurer TOUS les réglages du module Ultra-Low Latency à leur "
                                "état d'origine (registre, services, tâches, alimentation, bcdedit, réseau) ?") \
                != QMessageBox.Yes:
            return
        self.game_btn.setChecked(False)
        self.run_job(self.restore_everything, "Restauration complète", reboot=True,
                     after=self._refresh_startup if hasattr(self, "startup_rows") else None)

    def restore_everything(self) -> list[str]:
        self.stop_daemons()
        n, errors = C.revert_all()
        syscore.log.info("Restauration complète : %d réglages", n)
        return errors

    # ----- Daemons -----
    def _load_daemon_settings(self) -> None:
        d = settings.get("daemons", {})
        self.timer_ms = float(d.get("timer_ms", 0.5))
        self.cleaner.standby_limit_mb = int(d.get("standby_mb", 1024))
        self.cleaner.free_limit_mb = int(d.get("free_mb", 2048))
        self.booster.mode = d.get("mode", "close")
        self.booster.throttle_background = bool(d.get("throttle", True))
        self.booster.blacklist = d.get("blacklist", self.booster.blacklist)
        self.booster.whitelist = d.get("whitelist", self.booster.whitelist)
        self.booster.background_priority = (psutil.IDLE_PRIORITY_CLASS if d.get("idle")
                                            else psutil.BELOW_NORMAL_PRIORITY_CLASS)
        self.use_timer = bool(d.get("use_timer", True))
        self.use_cleaner = bool(d.get("use_cleaner", True))
        self.use_booster = bool(d.get("use_booster", True))

    def _save_daemon_settings(self) -> None:
        self.booster.blacklist = [l.strip().lower() for l in self.black_edit.toPlainText().splitlines() if l.strip()]
        self.booster.whitelist = [l.strip().lower() for l in self.white_edit.toPlainText().splitlines() if l.strip()]
        self.timer_ms = self.timer_spin.value()
        self.cleaner.standby_limit_mb = self.standby_spin.value()
        self.cleaner.free_limit_mb = self.free_spin.value()
        self.booster.mode = "suspend" if self.suspend_radio.isChecked() else "close"
        self.booster.throttle_background = self.throttle_cb.isChecked()
        self.booster.background_priority = (psutil.IDLE_PRIORITY_CLASS if self.idle_cb.isChecked()
                                            else psutil.BELOW_NORMAL_PRIORITY_CLASS)
        self.use_timer, self.use_cleaner = self.timer_cb.isChecked(), self.cleaner_cb.isChecked()
        self.use_booster = self.booster_cb.isChecked()
        settings.set("daemons", {"timer_ms": self.timer_ms, "standby_mb": self.cleaner.standby_limit_mb,
                                 "free_mb": self.cleaner.free_limit_mb, "mode": self.booster.mode,
                                 "throttle": self.booster.throttle_background, "blacklist": self.booster.blacklist,
                                 "whitelist": self.booster.whitelist, "idle": self.idle_cb.isChecked(),
                                 "use_timer": self.use_timer, "use_cleaner": self.use_cleaner,
                                 "use_booster": self.use_booster})

    def _build_daemons_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        n = QLabel("Ces services ne tournent que si « Mode Jeu Actif » est ON et qu'un jeu pris en charge "
                   f"({NAMES_OR}) est lancé. Ils s'arrêtent "
                   "et remettent tout comme avant à la fermeture du jeu ou de l'application. Gains non démontrés par des "
                   "mesures indépendantes pour le timer et la Standby List : vérifie avec « Mesurer en jeu ».")
        n.setWordWrap(True)
        n.setObjectName("note")
        lay.addWidget(n)

        g1 = QGroupBox("Timer Resolution")
        l1 = QGridLayout(g1)
        self.timer_cb = QCheckBox("Forcer la résolution du timer")
        self.timer_cb.setChecked(self.use_timer)
        self.timer_spin = QDoubleSpinBox()
        self.timer_spin.setRange(0.5, 15.6)
        self.timer_spin.setSingleStep(0.1)
        self.timer_spin.setSuffix(" ms")
        self.timer_spin.setValue(self.timer_ms)
        self.timer_live = QLabel()
        l1.addWidget(self.timer_cb, 0, 0)
        l1.addWidget(self.timer_spin, 0, 1)
        l1.addWidget(self.timer_live, 1, 0, 1, 2)
        l1.addWidget(QLabel("Sous Windows 11, applique aussi « Résolution du timer globale » (onglet C) pour un effet "
                            "système."), 2, 0, 1, 2)
        lay.addWidget(g1)

        g2 = QGroupBox("Standby List Cleaner")
        l2 = QGridLayout(g2)
        self.cleaner_cb = QCheckBox("Purger automatiquement la Standby List")
        self.cleaner_cb.setChecked(self.use_cleaner)
        self.standby_spin = QSpinBox()
        self.standby_spin.setRange(256, 65536)
        self.standby_spin.setSuffix(" Mo")
        self.standby_spin.setValue(self.cleaner.standby_limit_mb)
        self.free_spin = QSpinBox()
        self.free_spin.setRange(256, 65536)
        self.free_spin.setSuffix(" Mo")
        self.free_spin.setValue(self.cleaner.free_limit_mb)
        self.mem_live = QLabel()
        l2.addWidget(self.cleaner_cb, 0, 0, 1, 2)
        l2.addWidget(QLabel("Quand la Standby List dépasse"), 1, 0)
        l2.addWidget(self.standby_spin, 1, 1)
        l2.addWidget(QLabel("et que la RAM libre passe sous"), 2, 0)
        l2.addWidget(self.free_spin, 2, 1)
        purge = QPushButton("Purger maintenant")
        purge.clicked.connect(lambda: self.status.setText("Standby List purgée." if daemons.purge_standby()
                                                          else "Purge refusée (droits administrateur ?)."))
        l2.addWidget(purge, 3, 0)
        l2.addWidget(self.mem_live, 3, 1)
        lay.addWidget(g2)

        g3 = QGroupBox("Game Booster")
        l3 = QGridLayout(g3)
        self.booster_cb = QCheckBox("Au lancement du jeu, appliquer la liste noire")
        self.booster_cb.setChecked(self.use_booster)
        self.close_radio = QRadioButton("Fermer")
        self.suspend_radio = QRadioButton("Suspendre")
        (self.suspend_radio if self.booster.mode == "suspend" else self.close_radio).setChecked(True)
        self.throttle_cb = QCheckBox("Brider le reste de l'arrière-plan pendant la partie (priorité basse + EcoQoS)")
        self.throttle_cb.setChecked(self.booster.throttle_background)
        self.idle_cb = QCheckBox("Priorité « Inactive » au lieu de « Sous la normale »")
        self.idle_cb.setChecked(self.booster.background_priority == psutil.IDLE_PRIORITY_CLASS)
        self.black_edit = QPlainTextEdit("\n".join(self.booster.blacklist))
        self.white_edit = QPlainTextEdit("\n".join(self.booster.whitelist))
        for e in (self.black_edit, self.white_edit):
            e.setMinimumHeight(150)
        l3.addWidget(self.booster_cb, 0, 0, 1, 2)
        modes = QHBoxLayout()
        modes.addWidget(self.close_radio)
        modes.addWidget(self.suspend_radio)
        modes.addStretch(1)
        l3.addLayout(modes, 1, 0, 1, 2)
        l3.addWidget(self.throttle_cb, 2, 0, 1, 2)
        l3.addWidget(self.idle_cb, 3, 0, 1, 2)
        l3.addWidget(QLabel("Liste noire (fermées / suspendues)"), 4, 0)
        l3.addWidget(QLabel("Liste blanche (jamais touchées)"), 4, 1)
        l3.addWidget(self.black_edit, 5, 0)
        l3.addWidget(self.white_edit, 5, 1)
        btns = QHBoxLayout()
        boost = QPushButton("Booster maintenant (1 clic)")
        boost.clicked.connect(self._boost_now)
        relaunch = QPushButton("Relancer les applis fermées")
        relaunch.clicked.connect(lambda: self.status.setText("Relancées : " + (", ".join(
            daemons.GameBooster.relaunch_closed()) or "aucune")))
        save = QPushButton("Enregistrer les réglages")
        save.clicked.connect(lambda: (self._save_daemon_settings(), self.status.setText("Réglages des daemons enregistrés.")))
        for b in (boost, relaunch, save):
            btns.addWidget(b)
        btns.addStretch(1)
        l3.addLayout(btns, 6, 0, 1, 2)
        l3.addWidget(QLabel("Priorité haute du jeu : réglages « … en priorité haute (IFEO) » "
                            "(onglet C), appliqués par Windows sans que l'application ouvre le jeu."), 7, 0, 1, 2)
        l3.addWidget(QLabel("Toujours protégés (jamais fermés, suspendus ni bridés), quelles que soient les listes : les jeux, "
                            "leurs lanceurs, SteelSeries GG / Moments, OBS, Medal, ShadowPlay, AMD ReLive."),
                     8, 0, 1, 2)
        lay.addWidget(g3)
        lay.addStretch(1)
        scroll.setWidget(inner)
        return scroll

    def _boost_now(self) -> None:
        self._save_daemon_settings()
        rep = self.booster.boost_now()
        self.status.setText("Booster : " + (", ".join(rep) if rep else "rien à fermer."))

    def _toggle_game_mode(self, on: bool) -> None:
        self._save_daemon_settings()
        self.game_mode = on
        self.game_btn.setText(f"Mode Jeu Actif : {'ON' if on else 'OFF'}")
        if not on:
            self.stop_daemons()
        self.status.setText("Mode Jeu Actif activé : les daemons démarreront au lancement du jeu." if on
                            else "Mode Jeu Actif désactivé : daemons arrêtés, état d'origine remis.")

    def stop_daemons(self) -> None:
        self.timer.stop()
        self.cleaner.stop()
        self.booster.release()
        self._was_running = False

    def on_tick(self, st, table) -> None:
        """Appelé chaque seconde par la fenêtre principale."""
        coarse, fine, cur = daemons.query_timer()
        self.timer_live.setText(f"Résolution actuelle : {cur:.3f} ms (min possible {fine:.3f} ms, défaut {coarse:.3f} ms)"
                                + (" — forcée par l'application" if self.timer.active else ""))
        m = daemons.memory_lists()
        if m:
            self.mem_live.setText(f"Standby {m[0]:.0f} Mo · libre {m[1]:.0f} Mo · purges : {self.cleaner.purges}")
        if not self.game_mode:
            return
        if st.running and not self._was_running:
            self._was_running = True
            if self.use_timer:
                self.timer.start(int(round(self.timer_ms * 10000)))
            if self.use_cleaner:
                self.cleaner.start()
            if self.use_booster:
                rep = self.booster.boost_now(table)
                if rep:
                    self.status.setText("Booster : " + ", ".join(rep))
        elif not st.running and self._was_running:
            self.stop_daemons()
        if st.running and time.time() - self._last_throttle > 5:
            self._last_throttle = time.time()
            self.booster.throttle(table)

    # ----- Checklist -----
    def _build_checklist_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        saved = settings.get("checklist", {})
        for section, items in CHECKLIST.items():
            g = QGroupBox(section)
            gl = QVBoxLayout(g)
            for item in items:
                cb = QCheckBox(item)
                cb.setChecked(bool(saved.get(item)))
                cb.toggled.connect(lambda v, k=item: self._check_item(k, v))
                gl.addWidget(cb)
            lay.addWidget(g)
        lay.addStretch(1)
        scroll.setWidget(inner)
        return scroll

    @staticmethod
    def _check_item(key: str, value: bool) -> None:
        d = settings.get("checklist", {})
        d[key] = value
        settings.set("checklist", d)
