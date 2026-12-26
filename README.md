# LARP More Better Boost

*(auparavant Vodka RDNA Boost, puis WZBoost)*

Optimiseur Windows pour **[LARP More Better](https://github.com/larp-more-better/larp-more-better)**,
**[Vodka RDNA](https://github.com/VGLALALA/vodka-rdna)** et **Call of Duty: Warzone** : filtre couleur et vibrance de l'écran,
égaliseur audio, réduction de l'input lag, diagnostic du PC et réglages système avancés,
tous **réversibles**.

> LARP More Better Boost n'est **pas** un cheat. Il ne lit, ne modifie et n'injecte rien dans le jeu, et
> n'ouvre jamais le processus du jeu. Il agit uniquement sur Windows, l'affichage, le son et
> les programmes en arrière-plan. Aucun outil tiers n'est garanti « sans risque » vis-à-vis
> d'un anti-triche : utilise-le à tes risques, en connaissance de cause.

Projet indépendant, sans lien avec les auteurs de LARP More Better et de Vodka RDNA, Activision, Microsoft, AMD, NVIDIA ou Intel.
Interface au style « Luna » inspiré de Windows XP (icônes et visuels originaux).

---

## Sommaire
- [Fonctionnalités](#fonctionnalités)
- [Jeux pris en charge](#jeux-pris-en-charge)
- [Ce qui n'est jamais fermé](#ce-qui-nest-jamais-fermé)
- [Sécurité et retour arrière](#sécurité-et-retour-arrière)
- [Installation](#installation)
- [Compiler l'exécutable](#compiler-lexécutable)
- [Guide rapide : le moins d'input lag possible](#guide-rapide--le-moins-dinput-lag-possible)
- [Ce qui est volontairement exclu](#ce-qui-est-volontairement-exclu)
- [Architecture du code](#architecture-du-code)
- [Fichiers créés sur le PC](#fichiers-créés-sur-le-pc)

## Fonctionnalités

| Onglet | Ce qu'il fait |
|---|---|
| **Profils** | Préconfigurations : « Input lag minimum (performance max) », « Compétitif », « Vibrant & lumineux », « Ultra vibrant », « Neutre ». |
| **Écran** | Courbe couleur fixe (gamma, ombres, luminosité, contraste, R/V/B) via la rampe gamma Windows + **saturation / vibrance** via le pilote AMD (ADL). Actif seulement quand le jeu est au premier plan. |
| **Audio** | Égaliseur 10 bandes via [Equalizer APO](https://sourceforge.net/projects/equalizerapo/) (à installer soi-même). Actif seulement quand le jeu tourne. |
| **Input lag** | Analyse du PC et des réglages du jeu lancé (lus, jamais modifiés), test de fréquence de la souris (Raw Input), mesure en jeu avec [PresentMon](https://github.com/GameTechDev/PresentMon) d'Intel : FPS, 1 % bas, latence carte graphique, mode d'affichage, input lag total. |
| **Ultra-Low Latency** | Plus de 80 réglages système (catégories A à H, MSI / affinité IRQ, démarrage) avec badges de risque, profils, daemons temps réel, checklist BIOS. Détails plus bas. |
| **Carte graphique** | Utilisation GPU par programme, fermeture manuelle ou automatique pendant les parties. |
| **PC** | Note sur 100 (heuristique, pas un benchmark) et réglages Windows annulables. |
| **Priorité** | Applis choisies en priorité basse ou suspendues pendant la partie. |
| **Freezes** | `Ctrl + Maj + F9` pendant un freeze → cause probable (CPU, RAM, disque, programmes connus). |
| **Réseau** | Ping, jitter et perte vers la box et Internet, avec diagnostic. |

### Module Ultra-Low Latency
- **Catégories** : A · arrière-plan et debloat · B · services, tâches, ETW · C · noyau, CPU,
  mémoire, alimentation, `bcdedit` · D · interruptions (MSI, affinité) · E · GPU, DWM ·
  F · périphériques, audio · G · stockage, NTFS · H · réseau (optionnel).
- **Badges de risque** : `Sûr`, `Avancé`, `Expert`, `Danger` ; indicateur de redémarrage ;
  état réel lu au démarrage (Actif / Inactif / Partiel / Non applicable).
- **Profils** : Compétitif (Sûr), Extrême (Max Perf, option Danger), Mode Jeu Actif, Restaurer.
- **Daemons** (seulement avec « Mode Jeu Actif » ON **et** jeu lancé) :
  Timer Resolution (`NtSetTimerResolution`), Standby List Cleaner (`NtSetSystemInformation`),
  Game Booster (liste noire / blanche, fermer ou suspendre, priorité basse + EcoQoS).

## Jeux pris en charge
Le filtre, la vibrance, l'égaliseur, la priorité et les daemons ne s'activent que pour ces
processus. L'application reconnaît seule le jeu lancé et adapte ses conseils.

| Jeu | Processus | Réglages lus | Objectif de FPS |
|---|---|---|---|
| **LARP More Better** (vérifié avec la 0.9.1) | `larp.exe`, `larp-znver5.exe` | `lmb.toml` | 30 (cadence d'origine du jeu) |
| **Vodka RDNA** | `vodka.exe`, `vodka-znver5.exe` | `settings.ini` (menu F10) et `launcher-config.json` | 30 (cadence d'origine du jeu) |
| **Warzone** | `cod.exe` | fichier de réglages de Call of Duty | 100 |

La liste est **figée dans le code** ([`wzboost/games.py`](wzboost/games.py)) : aucune option ne
la modifie dans l'exécutable compilé. `cod.exe` sert aussi aux autres modes de Call of Duty HQ.

## Ce qui n'est jamais fermé
Quelles que soient les listes et les options, l'application ne ferme, ne suspend et ne bride jamais :
- les jeux, leurs lanceurs (`larp-launcher.exe`, `vodka-launcher.exe`), les outils de préparation
  de LARP More Better (`larp-baker.exe`…) et tout ce qu'ils ont démarré ;
- ce qui a démarré le jeu (terminal qui exécute `play.ps1`, Playnite…) ;
- les logiciels de clip (SteelSeries GG / Moments, OBS, Medal, ShadowPlay, AMD ReLive).

Voir `protected_pids()` dans [`wzboost/lock.py`](wzboost/lock.py).

## Sécurité et retour arrière
- **Point de restauration Windows** créé avant la première modification du module Ultra.
- **Sauvegarde exacte** de chaque valeur avant de la modifier (registre, services, tâches,
  `powercfg`, `bcdedit`, pile TCP, carte réseau, alimentation USB) dans `backup_state.json`.
- **« Tout restaurer par défaut »** relit ce fichier : la restauration ne dépend pas du
  catalogue, elle marche même après une mise à jour de l'app.
- **Récupération après crash** : la rampe gamma, la saturation, les processus suspendus et
  les priorités sont remis d'origine au lancement suivant.
- `bcdedit` refuse de modifier si **BitLocker** est actif (risque d'écran de clé de récupération).
- Journal détaillé : `%LOCALAPPDATA%\WZBoost\wzboost.log`.

## Installation
Prérequis : Windows 10/11 64 bits, Python 3.11 ou plus récent.

```powershell
git clone https://github.com/harloromanos-droid/wzboost.git
cd wzboost
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```
L'application demande les droits administrateur (nécessaires pour le registre machine,
`powercfg`, `bcdedit`, les services…).

## Compiler l'exécutable
```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```
Produit `dist\LARP More Better Boost.exe` (un seul fichier, manifeste UAC administrateur). L'exe n'est pas
signé : Windows SmartScreen peut afficher un avertissement au premier lancement.

## Guide rapide : le moins d'input lag possible
1. **Input lag** → installer PresentMon, tester la souris (≈ 1000 Hz), puis en partie
   `Ctrl + Maj + F10` pour une mesure de référence.
2. Fermer les surcouches inutiles (surcouches GPU, widgets Xbox Game Bar, fonds d'écran
   animés). Les logiciels de clip (SteelSeries GG / Moments, OBS, Medal, ShadowPlay,
   AMD ReLive) sont **toujours protégés**. Garder le clip a un léger
   coût GPU (encodage vidéo), c'est un choix.
3. **Ultra-Low Latency** → **Extrême (Max Perf)** sans les réglages Danger. Option : ligne
   « Désactiver VBS et HVCI » si tu acceptes la baisse de sécurité.
4. Désactiver au démarrage ce qui ne sert pas (sous-onglet Démarrage), puis **redémarrer**.
5. Daemons → réglages, puis **Mode Jeu Actif : ON**. Ne pas cumuler avec les onglets
   Priorité / Carte graphique (fermeture auto), qui font le même travail.
6. Dans LARP More Better (menu F10) : FSR ou XeSS sur AMD, génération d'images sur « off », V-Sync
   désactivée. Reflex ne marche que sur NVIDIA.
   Dans Vodka RDNA (menu F10) : FSR, génération d'images désactivée, puis Anti-Lag 2 activé.
   Avec la génération d'images, l'image est plus fluide mais la latence augmente, et Vodka
   n'utilise pas Anti-Lag 2.
   Dans Warzone : Anti-Lag 2 (AMD) ou Reflex (NVIDIA) activé, V-Sync et génération d'images
   désactivées.
7. Mesurer de nouveau et comparer ; restaurer ce qui n'aide pas.

## Ce qui est volontairement exclu
- **Des profils** : désactivation du CPU Idle, `nx AlwaysOff`, bridage thermique AMD,
  `DefenderApiLogger`, `useplatformtick`, debloat UWP (irréversible), réseau, `wisvc`.
  Ils restent disponibles ligne par ligne.
- **Ouvrir le processus du jeu** : la priorité haute du jeu passe par IFEO
  (`CpuPriorityClass = 3`, appliquée par Windows au lancement) ; pas d'affinité CPU du jeu.
- **IFEO** : `CpuPriorityClass = 4` correspond à « Temps réel », et `IoPriority` au-dessus de
  « Normal » est ignoré ; l'application utilise donc 3 (Haute) et ne touche pas `IoPriority`.
- Plusieurs réglages (timer 0,5 ms, Standby List, autologgers ETW, certains `bcdedit`) n'ont
  **pas** de gain démontré par des mesures indépendantes : mesure avant / après.

## Architecture du code
Voir [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Fichiers créés sur le PC
Dans `%LOCALAPPDATA%\WZBoost\` (dossier gardé de WZBoost, pour retrouver tes réglages et les
valeurs d'origine déjà sauvegardées ; les deux applis ne peuvent donc pas tourner en même temps) :

| Fichier | Rôle |
|---|---|
| `settings.json` | Préférences (filtre, égaliseur, profils, daemons, checklist). |
| `backup.json` | Valeurs d'origine des fonctions de base (rampe gamma, saturation, réglages PC, processus bridés). |
| `backup_state.json` | Valeurs d'origine du module Ultra-Low Latency. |
| `wzboost.log` | Journal détaillé. |
| `freezes.log` | Historique des analyses de freeze. |
| `tools\PresentMon-*.exe` | PresentMon, téléchargé seulement si tu cliques sur « Installer PresentMon ». |
