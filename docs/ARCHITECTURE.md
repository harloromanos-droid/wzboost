# Architecture de LARP More Better Boost

Python 3 + PySide6 (Qt), appels Windows natifs via `ctypes`, compilé en un seul `.exe` avec
PyInstaller. Chaque module commence par une docstring qui explique son rôle et ses limites.

## Point d'entrée
- `main.py` : relance en administrateur si besoin (UAC), instance unique (mutex), ouvre la fenêtre.

## Interface
- `wzboost/ui.py` : fenêtre principale, onglets, boucle `_tick()` d'une seconde qui détecte
  le jeu et active / désactive filtre, égaliseur, priorité et daemons. Les tâches lentes
  passent par `Task` (QThreadPool) pour ne jamais figer l'interface.
- `wzboost/ultra_ui.py` : onglet Ultra-Low Latency (lignes de réglages, profils, daemons,
  PCIe, démarrage, checklist).
- `wzboost/theme.py` : thème « Luna » inspiré de Windows XP, purement visuel : feuille de style
  Qt, icônes SVG originales, barre de titre bleue (fenêtre sans cadre Windows, déplacement et
  redimensionnement par le système), panneau de navigation bleu à gauche.

## Détection et verrou
- `wzboost/games.py` : jeux pris en charge (processus, lanceurs, objectifs de FPS, conseils). Pour
  ajouter un jeu : un `Game` de plus dans `GAMES`, et sa fonction d'analyse dans `_GAME_CHECKS`
  (`latency.py`).
- `wzboost/lock.py` : jeu lancé (`game_state()`), processus à ne jamais toucher
  (`protected_pids()`), liste des processus par
  instantané système (`CreateToolhelp32Snapshot`) et fenêtre au premier plan, **sans ouvrir de
  handle sur le jeu**.

## Image et son
- `wzboost/display.py` : courbe gamma (`SetDeviceGammaRamp`), préréglages, sauvegarde de la
  rampe d'origine sur disque pour la récupération après crash.
- `wzboost/amd_color.py` : saturation via la bibliothèque AMD ADL (`atiadlxx.dll`).
- `wzboost/audio.py` : écrit un fichier inclus par Equalizer APO (`wzboost.txt`).

## Mesure et diagnostic
- `wzboost/latency.py` : analyse du PC et des réglages du jeu lancé (lecture seule),
  fréquence souris (Raw Input), téléchargement et pilotage de PresentMon, analyse du CSV.
- `wzboost/diagnostics.py` : note du PC, surveillance continue pour l'analyse des freezes.
- `wzboost/gpuprocs.py` : utilisation GPU par processus (compteurs PDH `GPU Engine`).
- `wzboost/network.py` : ping ICMP natif (`IcmpSendEcho`), jitter, perte, diagnostic.

## Réglages système
- `wzboost/winopt.py` : réglages Windows de base (onglet PC), chacun sauvegardé et annulable.
- `wzboost/priority.py` : priorité basse / suspension des applis pendant la partie.
- `wzboost/profiles.py` : profils de l'onglet Profils.

### Module Ultra-Low Latency
```
actions.py  ─► actions atomiques : capture() / apply() / check() / restore(record)
     │          Reg, Service, Task, Power, Scheme, Bcd, Tcp, NicProp, WmiUsbPower, Appx
     ▼
catalog.py  ─► UTweak (catégorie, risque, options, redémarrage) + moteur :
                apply()  = capture de l'origine dans backup_state.json PUIS modification
                revert() = restauration depuis les enregistrements (indépendante du catalogue)
pcie.py     ─► UTweak générés par périphérique PCIe (MSI, affinité IRQ)
startup.py  ─► UTweak générés par entrée de démarrage (StartupApproved)
daemons.py  ─► TimerResolution, StandbyCleaner, GameBooster
syscore.py  ─► journal, privilèges du jeton, PowerShell, point de restauration, BitLocker
```
Règle centrale : **jamais de modification sans sauvegarde**. Si la capture de l'état
d'origine échoue, `catalog.apply()` s'arrête sans rien modifier.

## Persistance
- `wzboost/store.py` : `JsonStore` (écriture atomique) dans `%LOCALAPPDATA%\WZBoost`.

## Ajouter un réglage
Dans `catalog.build_catalog()`, ajouter un `UTweak` dont `build` retourne une liste
d'actions de `actions.py`. La sauvegarde, l'état, l'interface et la restauration sont
automatiques. Mettre `in_profiles=False` pour tout ce qui ne doit pas être appliqué en masse.
