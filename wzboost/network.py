"""Diagnostic réseau : ping, jitter et perte de paquets vers la box et vers Internet,
puis cause probable du lag."""
from __future__ import annotations

import ctypes
import socket
import statistics
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from dataclasses import dataclass

import psutil

_iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)


class _IP_OPTION_INFORMATION(ctypes.Structure):
    _fields_ = [("Ttl", ctypes.c_ubyte), ("Tos", ctypes.c_ubyte), ("Flags", ctypes.c_ubyte),
                ("OptionsSize", ctypes.c_ubyte), ("OptionsData", ctypes.c_void_p)]


class _ICMP_ECHO_REPLY(ctypes.Structure):
    _fields_ = [("Address", ctypes.c_ulong), ("Status", ctypes.c_ulong), ("RoundTripTime", ctypes.c_ulong),
                ("DataSize", ctypes.c_ushort), ("Reserved", ctypes.c_ushort), ("Data", ctypes.c_void_p),
                ("Options", _IP_OPTION_INFORMATION)]


class _MIB_IPFORWARDROW(ctypes.Structure):
    _fields_ = [(n, wintypes.DWORD) for n in (
        "dwForwardDest", "dwForwardMask", "dwForwardPolicy", "dwForwardNextHop", "dwForwardIfIndex",
        "dwForwardType", "dwForwardProto", "dwForwardAge", "dwForwardNextHopAS",
        "dwForwardMetric1", "dwForwardMetric2", "dwForwardMetric3", "dwForwardMetric4", "dwForwardMetric5")]


_iphlpapi.IcmpCreateFile.restype = wintypes.HANDLE
_iphlpapi.IcmpCloseHandle.argtypes = [wintypes.HANDLE]
_iphlpapi.IcmpSendEcho.argtypes = [wintypes.HANDLE, ctypes.c_ulong, ctypes.c_void_p, wintypes.WORD,
                                   ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
_iphlpapi.IcmpSendEcho.restype = wintypes.DWORD
_iphlpapi.GetBestRoute.argtypes = [wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_MIB_IPFORWARDROW)]
_iphlpapi.GetBestRoute.restype = wintypes.DWORD


def _ip_to_dword(ip: str) -> int:
    return struct.unpack("<I", socket.inet_aton(ip))[0]


def _dword_to_ip(v: int) -> str:
    return socket.inet_ntoa(struct.pack("<I", v))


def default_gateway() -> str | None:
    row = _MIB_IPFORWARDROW()
    if _iphlpapi.GetBestRoute(_ip_to_dword("1.1.1.1"), 0, ctypes.byref(row)) != 0:
        return None
    hop = row.dwForwardNextHop
    return _dword_to_ip(hop) if hop else None


def connection_type() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("1.1.1.1", 53))
            local_ip = s.getsockname()[0]
    except OSError:
        return "inconnue"
    for name, addrs in psutil.net_if_addrs().items():
        if any(a.family == socket.AF_INET and a.address == local_ip for a in addrs):
            low = name.lower()
            if any(k in low for k in ("wi-fi", "wifi", "wlan", "wireless", "sans fil")):
                return f"Wi-Fi ({name})"
            return f"Ethernet / filaire ({name})"
    return "inconnue"


def ping_once(handle, ip_dword: int, timeout_ms: int = 1000) -> float | None:
    payload = b"wzboost-probe-32bytes-----------"
    reply_size = ctypes.sizeof(_ICMP_ECHO_REPLY) + len(payload) + 8 + 64
    reply = ctypes.create_string_buffer(reply_size)
    data = ctypes.create_string_buffer(payload, len(payload))
    n = _iphlpapi.IcmpSendEcho(handle, ip_dword, data, len(payload), None, reply, reply_size, timeout_ms)
    if n == 0:
        return None
    rep = _ICMP_ECHO_REPLY.from_buffer(reply)
    if rep.Status != 0:
        return None
    return float(rep.RoundTripTime)


@dataclass
class PingStats:
    label: str
    target: str
    sent: int
    received: int
    avg: float | None
    min: float | None
    max: float | None
    jitter: float | None

    @property
    def loss(self) -> float:
        return 100.0 * (self.sent - self.received) / self.sent if self.sent else 100.0


def measure(label: str, target: str, count: int = 40, interval: float = 0.1) -> PingStats:
    try:
        ip = socket.gethostbyname(target)
    except OSError:
        return PingStats(label, target, count, 0, None, None, None, None)
    handle = _iphlpapi.IcmpCreateFile()
    rtts: list[float] = []
    try:
        for _ in range(count):
            t0 = time.perf_counter()
            r = ping_once(handle, _ip_to_dword(ip))
            if r is not None:
                rtts.append(r)
            time.sleep(max(0.0, interval - (time.perf_counter() - t0)))
    finally:
        _iphlpapi.IcmpCloseHandle(handle)
    if not rtts:
        return PingStats(label, target, count, 0, None, None, None, None)
    jitter = statistics.fmean(abs(a - b) for a, b in zip(rtts, rtts[1:])) if len(rtts) > 1 else 0.0
    return PingStats(label, target, count, len(rtts), statistics.fmean(rtts), min(rtts), max(rtts), jitter)


@dataclass
class NetworkReport:
    connection: str
    results: list[PingStats]
    diagnosis: list[str]


def diagnose(conn: str, gw: PingStats | None, internet: list[PingStats]) -> list[str]:
    msgs: list[str] = []
    wifi = conn.startswith("Wi-Fi")
    usable = [r for r in internet if r.received]
    if not usable:
        return ["Aucune réponse d'Internet : connexion coupée ou ping bloqué par un pare-feu."]
    worst_loss = max(r.loss for r in internet)
    worst_jitter = max(r.jitter or 0 for r in usable)
    best_avg = min(r.avg for r in usable)
    local_bad = gw is not None and gw.received and (gw.loss > 1 or (gw.jitter or 0) > 5 or (gw.avg or 0) > 10)
    if gw is not None and gw.received == 0:
        msgs.append("La box ne répond pas au ping (fréquent sur certaines box) : diagnostic local impossible.")
    if local_bad:
        msgs.append("Problème entre le PC et la box (perte, jitter ou latence locale élevés)."
                    + (" Tu es en Wi-Fi : passe en câble Ethernet, c'est la cause la plus probable."
                       if wifi else " Vérifie le câble, le port de la box, ou un appareil qui sature le réseau."))
    elif worst_loss > 1 or worst_jitter > 10:
        msgs.append("Le réseau local est sain mais la connexion Internet est instable : "
                    "saturation de la ligne (téléchargements, streaming sur un autre appareil) ou souci côté FAI.")
    if best_avg > 60:
        msgs.append(f"Latence élevée vers Internet ({best_avg:.0f} ms) : distance aux serveurs ou routage du FAI.")
    if wifi and not local_bad:
        msgs.append("Tu es en Wi-Fi : même stable maintenant, l'Ethernet réduit les pics de latence en partie.")
    if not msgs:
        msgs.append("Connexion saine : pas de perte, jitter faible. Le lag éventuel vient du serveur de jeu.")
    return msgs


def run_test(count: int = 40) -> NetworkReport:
    conn = connection_type()
    gw_ip = default_gateway()
    jobs = [("Box / routeur", gw_ip)] if gw_ip else []
    jobs += [("Cloudflare", "1.1.1.1"), ("Google", "8.8.8.8")]
    with ThreadPoolExecutor(max_workers=len(jobs)) as ex:
        results = list(ex.map(lambda j: measure(j[0], j[1], count), jobs))
    gw = results[0] if gw_ip else None
    internet = results[1:] if gw_ip else results
    return NetworkReport(conn, results, diagnose(conn, gw, internet))
