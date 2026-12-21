"""
Telemetria do PC: CPU, memória, disco, temperatura, GPU e rede.

- Temperatura da CPU: sensor térmico ACPI do Windows (contador PDH
  "Thermal Zone Information"), sem precisar de administrador.
- GPU: nvidia-smi (uso, temperatura, memória). Sem NVIDIA -> não aparece.
- Rede: velocidade de download/upload calculada pelos contadores do psutil.

GPU e temperatura são lidas numa thread de fundo a cada 2s, então
get_stats() responde na hora (o painel pergunta várias vezes por segundo).
"""

import os
import time
import shutil
import threading
import subprocess
import ctypes
import ctypes.wintypes as wt

try:
    import psutil
except ImportError:
    psutil = None


# ---------------- Temperatura (PDH) ----------------
class _PdhValue(ctypes.Structure):
    _fields_ = [("CStatus", wt.DWORD), ("pad", wt.DWORD), ("doubleValue", ctypes.c_double)]


class _PdhItem(ctypes.Structure):
    _fields_ = [("szName", wt.LPWSTR), ("FmtValue", _PdhValue)]


class _ThermalZones:
    PDH_FMT_DOUBLE = 0x200

    def __init__(self):
        self.ok = False
        try:
            self.pdh = ctypes.windll.pdh
            self.query, self.counter = wt.HANDLE(), wt.HANDLE()
            if self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.query)) != 0:
                return
            path = r"\Thermal Zone Information(*)\High Precision Temperature"
            if self.pdh.PdhAddEnglishCounterW(self.query, path, 0, ctypes.byref(self.counter)) != 0:
                return
            self.ok = True
        except Exception:
            self.ok = False

    def read_celsius(self):
        """Maior temperatura entre as zonas térmicas, em °C (ou None)."""
        if not self.ok:
            return None
        try:
            self.pdh.PdhCollectQueryData(self.query)
            size, count = wt.DWORD(0), wt.DWORD(0)
            self.pdh.PdhGetFormattedCounterArrayW(self.counter, self.PDH_FMT_DOUBLE,
                                                  ctypes.byref(size), ctypes.byref(count), None)
            if not size.value:
                return None
            buf = (ctypes.c_byte * size.value)()
            if self.pdh.PdhGetFormattedCounterArrayW(self.counter, self.PDH_FMT_DOUBLE,
                                                     ctypes.byref(size), ctypes.byref(count), buf) != 0:
                return None
            items = ctypes.cast(buf, ctypes.POINTER(_PdhItem))
            temps = [items[i].FmtValue.doubleValue / 10 - 273.15 for i in range(count.value)]
            temps = [t for t in temps if 5 < t < 125]   # descarta leituras sem sentido
            return round(max(temps), 1) if temps else None
        except Exception:
            return None


# ---------------- GPU (NVIDIA) ----------------
_NVSMI = shutil.which("nvidia-smi")


def _read_gpu():
    if not _NVSMI:
        return None
    try:
        out = subprocess.run(
            [_NVSMI, "--query-gpu=utilization.gpu,temperature.gpu,memory.used,memory.total,name",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3, creationflags=0x08000000,  # sem janela
        ).stdout.strip().splitlines()
        if not out:
            return None
        util, temp, used, total, name = [x.strip() for x in out[0].split(",", 4)]
        return {
            "gpu_name": name.replace("NVIDIA ", "").replace(" Laptop GPU", ""),
            "gpu_percent": float(util),
            "gpu_temp": float(temp),
            "gpu_mem_used_gb": round(float(used) / 1024, 1),
            "gpu_mem_total_gb": round(float(total) / 1024, 1),
        }
    except Exception:
        return None


class SystemStats:
    def __init__(self):
        self.start_time = time.time()
        self._thermal = _ThermalZones()
        self._slow = {}                      # gpu + temperatura (thread de fundo)
        self._net_last = None                # (tempo, bytes_recv, bytes_sent)
        self._net_rate = (0.0, 0.0)
        threading.Thread(target=self._slow_loop, daemon=True).start()

    def _slow_loop(self):
        while True:
            data = {}
            gpu = _read_gpu()
            if gpu:
                data.update(gpu)
            data["cpu_temp"] = self._thermal.read_celsius()
            self._slow = data
            time.sleep(2)

    def _network(self):
        """Velocidade de download/upload em MB/s desde a última leitura."""
        if not psutil:
            return 0.0, 0.0
        now = time.time()
        io = psutil.net_io_counters()
        if self._net_last:
            t0, r0, s0 = self._net_last
            dt = now - t0
            if dt >= 0.5:
                self._net_rate = (max(0, io.bytes_recv - r0) / dt / 1e6,
                                  max(0, io.bytes_sent - s0) / dt / 1e6)
                self._net_last = (now, io.bytes_recv, io.bytes_sent)
        else:
            self._net_last = (now, io.bytes_recv, io.bytes_sent)
        return self._net_rate

    def get_stats(self):
        if psutil:
            cpu_percent = psutil.cpu_percent(interval=None)
            ram = psutil.virtual_memory()
            disk = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
            ram_used_gb = round(ram.used / (1024 ** 3), 1)
            ram_total_gb = round(ram.total / (1024 ** 3), 1)
            ram_percent = ram.percent
            disk_used_gb = round(disk.used / (1024 ** 3), 1)
            disk_total_gb = round(disk.total / (1024 ** 3), 1)
            disk_percent = disk.percent
        else:
            cpu_percent = ram_used_gb = ram_percent = disk_used_gb = disk_percent = 0.0
            ram_total_gb, disk_total_gb = 16.0, 500.0

        down, up = self._network()

        uptime_seconds = int(time.time() - self.start_time)
        hours = uptime_seconds // 3600
        minutes = (uptime_seconds % 3600) // 60
        seconds = uptime_seconds % 60

        stats = {
            "cpu_percent": cpu_percent,
            "ram_used_gb": ram_used_gb,
            "ram_total_gb": ram_total_gb,
            "ram_percent": ram_percent,
            "disk_used_gb": disk_used_gb,
            "disk_total_gb": disk_total_gb,
            "disk_percent": disk_percent,
            "net_down_mbs": round(down, 2),
            "net_up_mbs": round(up, 2),
            "uptime": f"{hours:02d}:{minutes:02d}:{seconds:02d}",
            "uptime_seconds": uptime_seconds,
        }
        stats.update(self._slow)
        return stats
