"""Profils (préconfigurations) qui règlent tout d'un coup."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Profile:
    name: str
    description: str
    tweaks: list[str] = field(default_factory=list)   # réglages Windows à appliquer
    filter_enabled: bool | None = None
    filter_preset: str | None = None
    eq_enabled: bool | None = None
    eq_preset: str | None = None
    prio_enabled: bool | None = None
    prio_mode: str | None = None
    gpu_autoclose: bool | None = None
    gpu_threshold: int | None = None


ALL_PERF = ["power", "gamemode", "gamedvr", "hags", "mouseaccel", "usbsuspend"]

PROFILES: list[Profile] = [
    Profile(
        "Input lag minimum (performance max)",
        "Tout pour la réactivité et les FPS : tous les réglages Windows (dont HVCI coupé, redémarrage requis), "
        "applis cochées suspendues pendant la partie, fermeture automatique des programmes qui utilisent "
        "la carte graphique, couleurs neutres. Dans le jeu : génération d'images coupée, puis Anti-Lag 2 activé, V-Sync coupée.",
        tweaks=ALL_PERF + ["hvci"], filter_enabled=False, filter_preset="Neutre",
        prio_enabled=True, prio_mode="suspend", gpu_autoclose=True, gpu_threshold=2,
    ),
    Profile(
        "Compétitif",
        "Réglages Windows de performance (sans toucher à HVCI), applis en priorité basse, zones sombres "
        "relevées, légère vibrance et égaliseur « pas & mouvements ».",
        tweaks=ALL_PERF, filter_enabled=True, filter_preset="Ombres + (zones sombres)",
        eq_enabled=True, eq_preset="Tactique (pas, mouvements)", prio_enabled=True, prio_mode="low",
        gpu_autoclose=True, gpu_threshold=5,
    ),
    Profile(
        "Vibrant & lumineux",
        "Image lumineuse avec beaucoup de vibrance (saturation AMD 150, ombres relevées). "
        "Les réglages de performance ne sont pas modifiés.",
        filter_enabled=True, filter_preset="Vibrant + lumineux",
    ),
    Profile(
        "Ultra vibrant",
        "Couleurs très saturées (saturation AMD 175) et contraste renforcé. Les réglages de performance "
        "ne sont pas modifiés.",
        filter_enabled=True, filter_preset="Ultra vibrant",
    ),
    Profile(
        "Neutre (tout désactivé)",
        "Désactive filtre, égaliseur, priorité et fermeture automatique. Les réglages Windows restent : "
        "utilise « Tout remettre d'origine » pour les annuler.",
        filter_enabled=False, filter_preset="Neutre", eq_enabled=False, prio_enabled=False, gpu_autoclose=False,
    ),
]
