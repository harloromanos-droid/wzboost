"""Interruptions matérielles : mode MSI et affinité des interruptions (GPU, contrôleurs USB xHCI,
carte réseau). Chaque réglage passe par le moteur du catalogue (sauvegarde + restauration)."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

import psutil

from . import actions as A
from .catalog import EXPERT, UTweak
from .syscore import ps

CAT_D = "D · Interruptions (MSI & affinité)"


@dataclass
class PciDevice:
    name: str
    kind: str  # "GPU" | "USB" | "Réseau"
    instance: str

    @property
    def base(self) -> str:
        return rf"SYSTEM\CurrentControlSet\Enum\{self.instance}\Device Parameters\Interrupt Management"

    @property
    def msi_path(self) -> str:
        return self.base + r"\MessageSignaledInterruptProperties"

    @property
    def affinity_path(self) -> str:
        return self.base + r"\Affinity Policy"

    @property
    def key(self) -> str:
        return hashlib.md5(self.instance.encode()).hexdigest()[:10]

    def msi_state(self) -> str:
        v = A.reg_get("HKLM", self.msi_path, "MSISupported")
        if v is None:
            return "non supporté" if not A.reg_key_exists("HKLM", self.msi_path) else "désactivé"
        return "activé" if v[0] == 1 else "désactivé"


def list_devices() -> list[PciDevice]:
    code, out = ps("Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like 'PCI\\*' -and "
                   "$_.Class -in @('Display','USB','Net') } | Select-Object FriendlyName, Class, InstanceId | "
                   "ConvertTo-Json -Compress")
    if code != 0 or not out.strip():
        return []
    try:
        data = json.loads(out.strip().splitlines()[-1])
    except ValueError:
        return []
    if isinstance(data, dict):
        data = [data]
    devs = []
    for d in data:
        name, cls = d.get("FriendlyName") or "?", d.get("Class")
        if cls == "USB" and not any(k in name.lower() for k in ("xhci", "extensible", "usb 3", "usb3")):
            continue
        kind = {"Display": "GPU", "USB": "USB", "Net": "Réseau"}[cls]
        devs.append(PciDevice(name, kind, d["InstanceId"]))
    order = {"GPU": 0, "USB": 1, "Réseau": 2}
    return sorted(devs, key=lambda d: order[d.kind])


def topology() -> tuple[int, int, bool]:
    phys = psutil.cpu_count(logical=False) or 1
    logical = psutil.cpu_count() or phys
    return phys, logical, logical > phys


def core_to_logical(core: int) -> int:
    _, _, smt = topology()
    return core * 2 if smt else core


def build_device_tweaks(devices: list[PciDevice]) -> list[UTweak]:
    phys, _, smt = topology()
    cores = list(range(1, phys)) or [0]
    options = {f"Cœur physique {c} (CPU logique {core_to_logical(c)})": str(c) for c in cores}
    tweaks: list[UTweak] = []
    for i, d in enumerate(devices):
        tweaks.append(UTweak(
            f"msi_{d.key}", CAT_D, f"MSI : {d.name} ({d.kind})",
            f"MSISupported = 1 et priorité d'interruption haute (DevicePriority = 3). État actuel : {d.msi_state()}. "
            "Appliqué seulement si le pilote déclare le support MSI.", EXPERT,
            (lambda dev: lambda _o: [A.Reg("HKLM", dev.msi_path, "MSISupported", 1, require_key=True),
                                     A.Reg("HKLM", dev.affinity_path, "DevicePriority", 3)])(d),
            reboot=True))
        default_core = str(cores[min(i + 1, len(cores) - 1)] if len(cores) > 1 else cores[0])
        tweaks.append(UTweak(
            f"aff_{d.key}", CAT_D, f"Affinité IRQ : {d.name} ({d.kind})",
            "Épingle les interruptions de ce périphérique sur un cœur physique dédié (le cœur 0 est évité). "
            "Donne un cœur différent à chaque périphérique." + (" SMT détecté : le CPU logique pair du cœur est utilisé."
                                                                   if smt else ""), EXPERT,
            (lambda dev: lambda opt: [
                A.Reg("HKLM", dev.affinity_path, "DevicePolicy", 4),
                A.Reg("HKLM", dev.affinity_path, "AssignmentSetOverride",
                      (1 << core_to_logical(int(opt))).to_bytes(8, "little"), "BINARY")])(d),
            options=options, default=default_core, reboot=True, in_profiles=False))
    return tweaks
