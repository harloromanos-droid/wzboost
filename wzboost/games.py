"""Jeux pris en charge : noms de processus, objectifs de FPS et conseils propres à chacun.

Cette liste est figée dans le code : aucune option, aucun fichier ni argument ne la modifie.
Pour ajouter un jeu, ajouter un `Game` à `GAMES` puis recompiler.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Game:
    key: str
    label: str
    processes: frozenset[str]          # processus qui affichent le jeu
    fps_goal: int                      # moyenne visée
    fps_low_goal: int                  # « 1 % bas » visé
    goal_note: str                     # d'où vient cet objectif
    gpu_tip: str                       # que faire quand la carte graphique limite
    cpu_tip: str                       # que faire quand le processeur limite
    launchers: frozenset[str] = frozenset()  # lanceurs, protégés mais sans activer les effets


VODKA = Game(
    key="vodka",
    label="Vodka RDNA",
    # vodka-znver5.exe : version pour Ryzen 9000, choisie par le lanceur.
    processes=frozenset({"vodka.exe", "vodka-znver5.exe"}),
    launchers=frozenset({"vodka-launcher.exe"}),
    fps_goal=30,
    fps_low_goal=25,
    goal_note="30 FPS est la cadence d'origine du jeu.",
    gpu_tip="Dans le menu F10 : mode FSR « balanced » ou « performance ». Dans le lanceur : préréglage graphique "
            "plus bas, ou profil Series S.",
    cpu_tip="Pour plus de FPS : moins d'applis en arrière-plan et HVCI désactivé. Baisser la résolution aidera peu.",
)

LMB = Game(
    key="lmb",
    label="LARP More Better",
    # larp-znver5.exe : version pour Ryzen 9000 des paquets antérieurs à la 0.9.
    processes=frozenset({"larp.exe", "larp-znver5.exe"}),
    # Les « baker » préparent textures et shaders : les couper abîmerait la préparation du jeu.
    launchers=frozenset({"larp-launcher.exe", "larp-baker.exe", "larp-shader-baker.exe", "larp-convert.exe"}),
    fps_goal=30,
    fps_low_goal=25,
    goal_note="30 FPS est la cadence d'origine du jeu.",
    gpu_tip="Dans le menu F10 ou le lanceur : « Upscaling quality » sur « perf », ou préréglage Series S.",
    cpu_tip="Pour plus de FPS : moins d'applis en arrière-plan et HVCI désactivé. Baisser la résolution aidera peu.",
)

WARZONE = Game(
    key="warzone",
    label="Warzone",
    processes=frozenset({"cod.exe"}),
    fps_goal=100,
    fps_low_goal=80,
    goal_note="",
    gpu_tip="Garde Anti-Lag 2 activé, baisse les réglages qui chargent le GPU, ou limite les FPS ~5 % sous ta moyenne.",
    cpu_tip="Pour plus de FPS : moins d'applis en arrière-plan, HVCI désactivé, réglages processeur du jeu plus bas.",
)

GAMES: tuple[Game, ...] = (VODKA, LMB, WARZONE)

# Noms pour les textes de l'interface : « A, B ou C ».
NAMES_OR = ", ".join(g.label for g in GAMES[:-1]) + " ou " + GAMES[-1].label


def by_process(name: str) -> Game | None:
    name = name.lower()
    return next((g for g in GAMES if name in g.processes), None)
