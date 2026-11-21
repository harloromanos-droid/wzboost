"""Actions système atomiques et réversibles.

Chaque action sait :
- capture() : lire l'état d'origine exact (enregistré dans backup_state.json AVANT toute modification) ;
- apply()   : appliquer le réglage ;
- check()   : dire si le réglage est actif (None = non applicable sur ce PC) ;
- restore(record) : remettre l'état d'origine à partir de l'enregistrement.

Aucune action ne fait planter l'application : les erreurs sont journalisées et remontées en texte.
"""
from __future__ import annotations

import json
import re
import winreg
from dataclasses import dataclass

from .syscore import bitlocker_on, log, ps, run

ROOTS = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}
TYPES = {"DWORD": winreg.REG_DWORD, "SZ": winreg.REG_SZ, "BINARY": winreg.REG_BINARY,
         "QWORD": winreg.REG_QWORD, "MULTI_SZ": winreg.REG_MULTI_SZ, "EXPAND_SZ": winreg.REG_EXPAND_SZ}
TYPE_NAMES = {v: k for k, v in TYPES.items()}


class ActionError(Exception):
    pass


# Cache court des lectures lentes (PowerShell) ; vidé après chaque modification.
import time as _time

_CACHE: dict[str, tuple[float, object]] = {}


def cached(key: str, ttl: float, fn):
    hit = _CACHE.get(key)
    if hit and _time.time() - hit[0] < ttl:
        return hit[1]
    val = fn()
    _CACHE[key] = (_time.time(), val)
    return val


def invalidate() -> None:
    _CACHE.clear()


def reg_get(root: str, path: str, name: str):
    """(valeur, type_nom) ou None."""
    try:
        with winreg.OpenKey(ROOTS[root], path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            val, t = winreg.QueryValueEx(k, name)
            return val, TYPE_NAMES.get(t, "SZ")
    except OSError:
        return None


def reg_key_exists(root: str, path: str) -> bool:
    try:
        with winreg.OpenKey(ROOTS[root], path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY):
            return True
    except OSError:
        return False


def reg_set(root: str, path: str, name: str, value, vtype: str) -> None:
    try:
        with winreg.CreateKeyEx(ROOTS[root], path, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
            winreg.SetValueEx(k, name, 0, TYPES[vtype], value)
    except OSError as e:
        raise ActionError(f"Registre {root}\\{path}\\{name} : {e}") from e


def reg_del(root: str, path: str, name: str) -> None:
    try:
        with winreg.OpenKey(ROOTS[root], path, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
            winreg.DeleteValue(k, name)
    except FileNotFoundError:
        pass
    except OSError as e:
        raise ActionError(f"Registre {root}\\{path}\\{name} : {e}") from e


def _encode(value, vtype: str):
    return value.hex() if vtype == "BINARY" and isinstance(value, (bytes, bytearray)) else value


def _decode(value, vtype: str):
    return bytes.fromhex(value) if vtype == "BINARY" and isinstance(value, str) else value


class Action:
    kind = "base"

    def describe(self) -> str:
        raise NotImplementedError

    def capture(self) -> dict:
        raise NotImplementedError

    def apply(self) -> None:
        raise NotImplementedError

    def check(self) -> bool | None:
        raise NotImplementedError


# ---------- Registre ----------

@dataclass
class Reg(Action):
    root: str
    path: str
    name: str
    value: object
    vtype: str = "DWORD"
    require_key: bool = False  # ne rien faire si la clé parente n'existe pas (ex. périphérique absent)
    kind = "reg"

    def describe(self) -> str:
        v = self.value.hex() if isinstance(self.value, bytes) else self.value
        return f"{self.root}\\{self.path}\\{self.name} = {v}"

    def applicable(self) -> bool:
        return not self.require_key or reg_key_exists(self.root, self.path)

    def capture(self) -> dict:
        cur = reg_get(self.root, self.path, self.name)
        return {"kind": "reg", "root": self.root, "path": self.path, "name": self.name,
                "existed": cur is not None,
                "value": _encode(cur[0], cur[1]) if cur else None, "vtype": cur[1] if cur else None}

    def apply(self) -> None:
        if not self.applicable():
            return
        reg_set(self.root, self.path, self.name, self.value, self.vtype)

    def check(self) -> bool | None:
        if not self.applicable():
            return None
        cur = reg_get(self.root, self.path, self.name)
        if cur is None:
            return False
        a, b = cur[0], self.value
        if isinstance(a, str) and isinstance(b, str):
            return a.strip().lower() == b.strip().lower()
        return a == b


def _restore_reg(r: dict) -> None:
    if r["existed"]:
        reg_set(r["root"], r["path"], r["name"], _decode(r["value"], r["vtype"]), r["vtype"])
    else:
        reg_del(r["root"], r["path"], r["name"])


# ---------- Services ----------

_START = {"auto": 2, "demand": 3, "disabled": 4}


@dataclass
class Service(Action):
    name: str
    start: str  # "demand" | "disabled"
    kind = "svc"

    @property
    def _path(self) -> str:
        return rf"SYSTEM\CurrentControlSet\Services\{self.name}"

    def describe(self) -> str:
        return f"Service {self.name} → {'Manuel' if self.start == 'demand' else 'Désactivé'}"

    def capture(self) -> dict:
        s = reg_get("HKLM", self._path, "Start")
        d = reg_get("HKLM", self._path, "DelayedAutostart")
        return {"kind": "svc", "name": self.name, "start": s[0] if s else None, "delayed": d[0] if d else 0}

    def apply(self) -> None:
        if reg_get("HKLM", self._path, "Start") is None:
            return
        code, out = run(["sc.exe", "config", self.name, "start=", self.start])
        if code != 0:
            raise ActionError(f"Service {self.name} : {out.strip()[-200:]}")

    def check(self) -> bool | None:
        s = reg_get("HKLM", self._path, "Start")
        if s is None:
            return None
        return s[0] == _START[self.start] or (self.start == "demand" and s[0] == 4)


def _restore_svc(r: dict) -> None:
    if r["start"] is None:
        return
    start = {2: "delayed-auto" if r.get("delayed") else "auto", 3: "demand", 4: "disabled"}.get(r["start"])
    if start:
        code, out = run(["sc.exe", "config", r["name"], "start=", start])
        if code != 0:
            raise ActionError(f"Service {r['name']} : {out.strip()[-200:]}")
    else:  # boot/system : écriture directe
        reg_set("HKLM", rf"SYSTEM\CurrentControlSet\Services\{r['name']}", "Start", r["start"], "DWORD")


# ---------- Tâches planifiées ----------

def _split_task(full: str) -> tuple[str, str]:
    i = full.rfind("\\")
    return full[: i + 1] or "\\", full[i + 1:]


def _all_tasks() -> dict[str, str]:
    code, out = ps("Get-ScheduledTask | ForEach-Object { $_.TaskPath + $_.TaskName + '|' + $_.State }", 120)
    tasks = {}
    for line in out.splitlines() if code == 0 else []:
        if "|" in line:
            k, v = line.rsplit("|", 1)
            tasks[k.strip().lower()] = v.strip()
    return tasks


def task_state(full: str) -> str | None:
    return cached("tasks", 30, _all_tasks).get(full.lower())


@dataclass
class Task(Action):
    full: str
    kind = "task"

    def describe(self) -> str:
        return f"Tâche {self.full} → désactivée"

    def capture(self) -> dict:
        return {"kind": "task", "full": self.full, "state": task_state(self.full)}

    def apply(self) -> None:
        if task_state(self.full) is None:
            return
        p, n = _split_task(self.full)
        code, out = ps(f"Disable-ScheduledTask -TaskPath '{p}' -TaskName '{n}' | Out-Null")
        if code != 0:
            raise ActionError(f"Tâche {self.full} : {out.strip()[-200:]}")

    def check(self) -> bool | None:
        s = task_state(self.full)
        return None if s is None else s == "Disabled"


def _restore_task(r: dict) -> None:
    if r["state"] and r["state"] != "Disabled":
        p, n = _split_task(r["full"])
        code, out = ps(f"Enable-ScheduledTask -TaskPath '{p}' -TaskName '{n}' | Out-Null")
        if code != 0:
            raise ActionError(f"Tâche {r['full']} : {out.strip()[-200:]}")


# ---------- powercfg ----------

_GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def active_scheme() -> str | None:
    def read():
        _, out = run(["powercfg", "/getactivescheme"])
        m = _GUID.search(out)
        return m.group(0).lower() if m else None
    return cached("scheme", 5, read)


def power_value(scheme: str, sub: str, setting: str) -> int | None:
    code, out = run(["powercfg", "/q", scheme, sub, setting])
    vals = re.findall(r":\s*0x([0-9a-f]{8})\s*$", out, re.I | re.M)
    if code == 0 and len(vals) >= 2:
        return int(vals[-2], 16)
    # Réglage caché : powercfg ne l'affiche pas, on lit la base d'alimentation dans le registre.
    user = reg_get("HKLM", rf"SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes\{scheme}\{sub}\{setting}",
                   "ACSettingIndex")
    if user is not None:
        return int(user[0])
    dflt = reg_get("HKLM", rf"SYSTEM\CurrentControlSet\Control\Power\PowerSettings\{sub}\{setting}"
                           rf"\DefaultPowerSchemeValues\{scheme}", "ACSettingIndex")
    if dflt is not None:
        return int(dflt[0])
    if reg_key_exists("HKLM", rf"SYSTEM\CurrentControlSet\Control\Power\PowerSettings\{sub}\{setting}"):
        return 0
    return None


@dataclass
class Power(Action):
    sub: str
    setting: str
    value: int
    label: str = ""
    kind = "power"

    def describe(self) -> str:
        return f"powercfg {self.label or self.setting} (secteur) = {self.value}"

    def capture(self) -> dict:
        scheme = active_scheme()
        return {"kind": "power", "scheme": scheme, "sub": self.sub, "setting": self.setting,
                "value": power_value(scheme, self.sub, self.setting) if scheme else None}

    def apply(self) -> None:
        scheme = active_scheme()
        if not scheme or power_value(scheme, self.sub, self.setting) is None:
            return
        code, out = run(["powercfg", "/setacvalueindex", scheme, self.sub, self.setting, str(self.value)])
        run(["powercfg", "/setactive", scheme])
        if code != 0:
            raise ActionError(f"powercfg {self.setting} : {out.strip()[-200:]}")

    def check(self) -> bool | None:
        scheme = active_scheme()
        v = power_value(scheme, self.sub, self.setting) if scheme else None
        return None if v is None else v == self.value


def _restore_power(r: dict) -> None:
    if r["value"] is None or not r["scheme"]:
        return
    run(["powercfg", "/setacvalueindex", r["scheme"], r["sub"], r["setting"], str(r["value"])])
    if active_scheme() == r["scheme"]:
        run(["powercfg", "/setactive", r["scheme"]])


ULTIMATE = "e9a42b02-d5df-448d-aa00-03f14749eb61"


@dataclass
class Scheme(Action):
    template: str = ULTIMATE
    kind = "scheme"

    def describe(self) -> str:
        return "Plan d'alimentation « Performances optimales » (Ultimate) activé"

    def capture(self) -> dict:
        return {"kind": "scheme", "previous": active_scheme(), "created": None}

    def apply(self) -> None:
        if active_scheme() == self.template:
            return
        code, out = run(["powercfg", "/setactive", self.template])
        if code != 0 or active_scheme() != self.template:
            _, dup = run(["powercfg", "-duplicatescheme", self.template])
            m = _GUID.search(dup)
            if not m:
                raise ActionError("Plan Ultimate indisponible : " + dup.strip()[-200:])
            run(["powercfg", "/setactive", m.group(0)])

    def check(self) -> bool | None:
        _, out = run(["powercfg", "/list"])
        cur = active_scheme()
        line = next((l for l in out.splitlines() if cur and cur in l.lower()), "")
        return cur == self.template or "ultimate" in line.lower() or "optimales" in line.lower()


def _restore_scheme(r: dict) -> None:
    if r.get("previous"):
        run(["powercfg", "/setactive", r["previous"]])


# ---------- bcdedit ----------

def bcd_value(name: str) -> str | None:
    code, out = cached("bcd", 20, lambda: run(["bcdedit", "/enum", "{current}"]))
    if code != 0:
        return None
    m = re.search(rf"^\s*{re.escape(name)}\s+(\S+)\s*$", out, re.I | re.M)
    return m.group(1) if m else ""


@dataclass
class Bcd(Action):
    name: str
    value: str | None  # None = supprimer la valeur
    kind = "bcd"

    def describe(self) -> str:
        return f"bcdedit {self.name} = {self.value}" if self.value is not None else f"bcdedit supprimer {self.name}"

    def capture(self) -> dict:
        return {"kind": "bcd", "name": self.name, "value": bcd_value(self.name)}

    def apply(self) -> None:
        if bitlocker_on():
            raise ActionError("BitLocker est actif : modifier bcdedit peut bloquer le démarrage sur l'écran de clé "
                              "de récupération. Suspends BitLocker d'abord (ou laisse ce réglage).")
        cmd = (["bcdedit", "/set", "{current}", self.name, self.value] if self.value is not None
               else ["bcdedit", "/deletevalue", "{current}", self.name])
        code, out = run(cmd)
        if code != 0 and not (self.value is None and bcd_value(self.name) == ""):
            raise ActionError(f"bcdedit {self.name} : {out.strip()[-200:]}")

    def check(self) -> bool | None:
        cur = bcd_value(self.name)
        if cur is None:
            return None
        return cur == "" if self.value is None else cur.lower() == self.value.lower()


def _restore_bcd(r: dict) -> None:
    if r["value"] is None:
        return
    if r["value"] == "":
        run(["bcdedit", "/deletevalue", "{current}", r["name"]])
    else:
        code, out = run(["bcdedit", "/set", "{current}", r["name"], r["value"]])
        if code != 0:
            raise ActionError(f"bcdedit {r['name']} : {out.strip()[-200:]}")


# ---------- Pile TCP (netsh) ----------

_TCP_READ = {
    "rss": "(Get-NetOffloadGlobalSetting).ReceiveSideScaling",
    "rsc": "(Get-NetOffloadGlobalSetting).ReceiveSegmentCoalescing",
    "ecncapability": "(Get-NetTCPSetting -SettingName Internet).EcnCapability",
    "timestamps": "(Get-NetTCPSetting -SettingName Internet).Timestamps",
    "autotuninglevel": "(Get-NetTCPSetting -SettingName Internet).AutoTuningLevelLocal",
}


def _all_tcp() -> dict[str, str]:
    script = "; ".join(f"\"{k}|$({v})\"" for k, v in _TCP_READ.items())
    code, out = ps(script)
    res = {}
    for line in out.splitlines() if code == 0 else []:
        if "|" in line:
            k, v = line.split("|", 1)
            if v.strip():
                res[k.strip()] = v.strip().lower()
    return res


def tcp_value(param: str) -> str | None:
    return cached("tcp", 30, _all_tcp).get(param)


@dataclass
class Tcp(Action):
    param: str
    value: str
    kind = "tcp"

    def describe(self) -> str:
        return f"netsh int tcp {self.param}={self.value}"

    def capture(self) -> dict:
        return {"kind": "tcp", "param": self.param, "value": tcp_value(self.param)}

    def apply(self) -> None:
        code, out = run(["netsh", "int", "tcp", "set", "global", f"{self.param}={self.value}"])
        if code != 0:
            raise ActionError(f"netsh {self.param} : {out.strip()[-200:]}")

    def check(self) -> bool | None:
        v = tcp_value(self.param)
        return None if v is None else v == self.value.lower()


def _restore_tcp(r: dict) -> None:
    if r["value"]:
        val = {"highlyrestricted": "highlyrestricted"}.get(r["value"], r["value"])
        run(["netsh", "int", "tcp", "set", "global", f"{r['param']}={val}"])


# ---------- Propriétés avancées de la carte réseau ----------

def _nic_props(adapter: str) -> dict[str, str]:
    code, out = ps(f"Get-NetAdapterAdvancedProperty -Name '{adapter}' -AllProperties | "
                   "ForEach-Object { $_.RegistryKeyword + '|' + ($_.RegistryValue -join ',') }")
    res = {}
    for line in out.splitlines() if code == 0 else []:
        if "|" in line:
            k, v = line.split("|", 1)
            res[k.strip().lower()] = v.strip()
    return res


def nic_prop(adapter: str, keyword: str) -> str | None:
    return cached(f"nic:{adapter}", 30, lambda: _nic_props(adapter)).get(keyword.lower())


@dataclass
class NicProp(Action):
    adapter: str
    keyword: str
    value: str
    kind = "nic"

    def describe(self) -> str:
        return f"Carte « {self.adapter} » : {self.keyword} = {self.value}"

    def capture(self) -> dict:
        return {"kind": "nic", "adapter": self.adapter, "keyword": self.keyword,
                "value": nic_prop(self.adapter, self.keyword)}

    def apply(self) -> None:
        if nic_prop(self.adapter, self.keyword) is None:
            return
        code, out = ps(f"Set-NetAdapterAdvancedProperty -Name '{self.adapter}' -RegistryKeyword '{self.keyword}' "
                       f"-RegistryValue '{self.value}' -NoRestart:$false")
        if code != 0:
            raise ActionError(f"Carte réseau {self.keyword} : {out.strip()[-200:]}")

    def check(self) -> bool | None:
        v = nic_prop(self.adapter, self.keyword)
        return None if v is None else v == self.value


def _restore_nic(r: dict) -> None:
    if r["value"] is not None:
        ps(f"Set-NetAdapterAdvancedProperty -Name '{r['adapter']}' -RegistryKeyword '{r['keyword']}' "
           f"-RegistryValue '{r['value']}'")


# ---------- Gestion d'alimentation WMI des périphériques USB/HID ----------

_WMI_FILTER = "Where-Object { $_.InstanceName -match '^(USB|HID)\\\\' }"


@dataclass
class WmiUsbPower(Action):
    kind = "wmipower"

    def describe(self) -> str:
        return "« Autoriser l'ordinateur à éteindre ce périphérique » décoché sur tous les USB/HID"

    def capture(self) -> dict:
        code, out = ps("Get-CimInstance -Namespace root\\wmi -ClassName MSPower_DeviceEnable | " + _WMI_FILTER +
                       " | Select-Object InstanceName, Enable | ConvertTo-Json -Compress")
        try:
            data = json.loads(out.strip().splitlines()[-1]) if code == 0 and out.strip() else []
        except (ValueError, IndexError):
            data = []
        if isinstance(data, dict):
            data = [data]
        return {"kind": "wmipower", "devices": [[d["InstanceName"], bool(d["Enable"])] for d in data]}

    def apply(self) -> None:
        ps("Get-CimInstance -Namespace root\\wmi -ClassName MSPower_DeviceEnable | " + _WMI_FILTER +
           " | ForEach-Object { if ($_.Enable) { Set-CimInstance -InputObject $_ -Property @{Enable=$false} } }")

    def check(self) -> bool | None:
        devs = cached("wmipower", 30, lambda: self.capture()["devices"])
        if not devs:
            return None
        return not any(en for _, en in devs)


def _restore_wmipower(r: dict) -> None:
    names = [inst for inst, enabled in r["devices"] if enabled]
    if not names:
        return
    lst = ",".join("'" + n.replace("'", "''") + "'" for n in names)
    ps(f"$n=@({lst}); Get-CimInstance -Namespace root\\wmi -ClassName MSPower_DeviceEnable | "
       "Where-Object { $n -contains $_.InstanceName } | Set-CimInstance -Property @{Enable=$true}")


# ---------- Suppression d'applis UWP (irréversible) ----------

@dataclass
class Appx(Action):
    pattern: str
    kind = "appx"

    def describe(self) -> str:
        return f"Supprimer l'appli {self.pattern} (réinstallation via Microsoft Store)"

    def _installed(self) -> list[str]:
        def all_pkgs():
            code, out = ps("Get-AppxPackage | ForEach-Object { $_.Name + '|' + $_.PackageFullName }", 120)
            return [l.strip().split("|", 1) for l in out.splitlines() if "|" in l] if code == 0 else []
        return [full for name, full in cached("appx", 60, all_pkgs) if name.lower() == self.pattern.lower()]

    def capture(self) -> dict:
        return {"kind": "appx", "pattern": self.pattern, "packages": self._installed()}

    def apply(self) -> None:
        if not self._installed():
            return
        code, out = ps(f"Get-AppxPackage -Name '{self.pattern}' | Remove-AppxPackage")
        if code != 0:
            raise ActionError(f"Appli {self.pattern} : {out.strip()[-200:]}")

    def check(self) -> bool | None:
        return not self._installed()


def _restore_appx(r: dict) -> None:
    if r.get("packages"):
        log.warning("Appli supprimée %s : à réinstaller depuis le Microsoft Store", r["pattern"])


RESTORERS = {"reg": _restore_reg, "svc": _restore_svc, "task": _restore_task, "power": _restore_power,
             "scheme": _restore_scheme, "bcd": _restore_bcd, "tcp": _restore_tcp, "nic": _restore_nic,
             "wmipower": _restore_wmipower, "appx": _restore_appx}


def restore_record(record: dict) -> None:
    RESTORERS[record["kind"]](record)
