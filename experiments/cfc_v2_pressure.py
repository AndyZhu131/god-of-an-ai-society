"""Run the established seed-61 Ashlands pressure configuration with v2 and measure the process."""

import argparse
import ctypes
import json
import os
from ctypes import wintypes
from pathlib import Path
from time import sleep

from experiments.liquid_pocs.four_way.gpu_telemetry import ProcessMemory, Sampler
from run_ashlands import main as run_ashlands
from scenarios.ashlands.experience import DEFAULT_V2_EXPERIENCE


ROOT = Path(__file__).resolve().parents[1]
PRESSURE_CONFIG = ROOT / "scenarios" / "ashlands" / "resource_points_pressure.json"
REPORT = "ashlands_cfc_v2_population_pressure_seed61.json"
STATE = "ashlands_cfc_v2_population_pressure_seed61_state.json"


def peak_process_mib():
    if os.name == "nt":
        get_handle = ctypes.windll.kernel32.GetCurrentProcess
        get_handle.restype = wintypes.HANDLE
        get_info = ctypes.windll.psapi.GetProcessMemoryInfo
        get_info.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessMemory), wintypes.DWORD)
        get_info.restype = wintypes.BOOL
        info = ProcessMemory()
        info.cb = ctypes.sizeof(info)
        if get_info(get_handle(), ctypes.byref(info), info.cb):
            return info.peak_working_set / 2**20
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True)
    with Sampler(args.out_dir) as sampler:
        sampler.mark("device_before_run")
        sleep(2)
        sampler.mark("pressure_end_to_end")
        status = run_ashlands(["--backend", "cfc", "--cfc-version", "cfc-v2", "--factions",
                               "--experience-policy", str(DEFAULT_V2_EXPERIENCE),
                               "--resource-config", str(PRESSURE_CONFIG), "--agents", "20", "--seed", "61",
                               "--rounds", "100", "--no-view", "--no-codex",
                               "--out", str(args.out_dir / REPORT), "--cfc-state-out", str(args.out_dir / STATE)])
        sampler.mark("device_after_run")
        sleep(2)
    telemetry = {**sampler.report(), "return_code": status, "peak_process_working_set_mib": peak_process_mib()}
    (args.out_dir / "process.json").write_text(json.dumps(telemetry, indent=2) + "\n", encoding="utf-8")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
