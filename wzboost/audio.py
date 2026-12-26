"""Égaliseur audio système via Equalizer APO (gratuit, open source).

Equalizer APO s'insère dans la chaîne audio de Windows pour le périphérique choisi
(casque, enceintes). L'application écrit seulement un fichier de réglages
(wzboost.txt) qu'Equalizer APO recharge à chaud. Le jeu n'est pas touché.

Prérequis : installer Equalizer APO et cocher ton casque dans son Configurator.
"""
from __future__ import annotations

import os
import shutil
import winreg
from pathlib import Path

BANDS = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]

PRESETS: dict[str, list[float]] = {
    "Plat": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    "Tactique (pas, mouvements)": [-5, -4, -2, 0, 0, 1, 3, 5, 3, 0],
    "Atténuer explosions": [-7, -6, -4, -1, 0, 0, 1, 2, 1, 0],
    "Clarté (aigus)": [-2, -1, 0, 0, 0, 1, 2, 3, 4, 2],
    "Voix (comms)": [-4, -3, -1, 0, 2, 3, 3, 1, 0, -1],
}

INCLUDE_FILE = "wzboost.txt"
INCLUDE_LINE = f"Include: {INCLUDE_FILE}"


def find_config_dir() -> Path | None:
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\EqualizerAPO", 0,
                                winreg.KEY_READ | view) as k:
                path, _ = winreg.QueryValueEx(k, "ConfigPath")
                if path and Path(path).is_dir():
                    return Path(path)
        except OSError:
            continue
    default = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "EqualizerAPO" / "config"
    return default if default.is_dir() else None


def render(gains: list[float], active: bool) -> str:
    if not active:
        return "# Vodka RDNA Boost : égaliseur inactif (jeu non lancé)\n"
    # Pré-amplification négative = gain max, pour ne jamais saturer le son.
    preamp = -max(0.0, max(gains))
    pairs = "; ".join(f"{f} {g:g}" for f, g in zip(BANDS, gains))
    return ("# Vodka RDNA Boost : égaliseur actif (jeu lancé)\n"
            f"Preamp: {preamp:g} dB\n"
            f"GraphicEQ: {pairs}\n")


class EqualizerAPO:
    def __init__(self, config_dir: Path | None = None) -> None:
        self.config_dir = config_dir if config_dir is not None else find_config_dir()

    @property
    def available(self) -> bool:
        return self.config_dir is not None

    @property
    def main_config(self) -> Path:
        assert self.config_dir is not None
        return self.config_dir / "config.txt"

    def install_include(self) -> None:
        """Ajoute « Include: wzboost.txt » à la fin de config.txt (une sauvegarde est faite)."""
        cfg = self.main_config
        text = cfg.read_text(encoding="utf-8", errors="replace") if cfg.exists() else ""
        if INCLUDE_LINE in text.splitlines():
            return
        if cfg.exists():
            backup_file = cfg.with_name("config.txt.wzboost-backup")
            if not backup_file.exists():
                shutil.copy2(cfg, backup_file)
        if text and not text.endswith("\n"):
            text += "\n"
        cfg.write_text(text + INCLUDE_LINE + "\n", encoding="utf-8")

    def write(self, gains: list[float], active: bool) -> None:
        if not self.available:
            return
        self.install_include()
        (self.config_dir / INCLUDE_FILE).write_text(render(gains, active), encoding="utf-8")

    def uninstall(self) -> None:
        """Retire la ligne d'inclusion et le fichier : Equalizer APO revient à ses réglages d'avant."""
        if not self.available:
            return
        cfg = self.main_config
        if cfg.exists():
            lines = cfg.read_text(encoding="utf-8", errors="replace").splitlines()
            kept = [line for line in lines if line.strip() != INCLUDE_LINE]
            cfg.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
        inc = self.config_dir / INCLUDE_FILE
        if inc.exists():
            inc.unlink()
