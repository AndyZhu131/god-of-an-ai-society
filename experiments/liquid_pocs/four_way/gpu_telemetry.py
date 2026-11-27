"""Device-wide NVIDIA telemetry and process counters for the 40-round experiment."""

import csv
import ctypes
import json
import math
import os
import shutil
import subprocess
from ctypes import wintypes
from datetime import datetime, timedelta, timezone
from statistics import mean, median
from threading import Thread
from time import perf_counter, process_time, time


INTERVAL_MS = 100
MAX_GAP_SECONDS = 0.35
FIELDS = ("vram_mib", "util_percent", "power_watts", "temperature_c")
QUERY = "timestamp,memory.used,utilization.gpu,power.draw,temperature.gpu"


def number(value):
    try:
        output = float(value)
    except ValueError:
        return None
    return output if math.isfinite(output) else None


def parse_samples(lines, offset_seconds):
    rows, rejected = [], 0
    zone = timezone(timedelta(seconds=offset_seconds))
    for row in csv.reader(lines):
        try:
            stamp, *values = row
            moment = datetime.strptime(stamp.strip(), "%Y/%m/%d %H:%M:%S.%f").replace(tzinfo=zone).timestamp()
            if len(values) != len(FIELDS) or (rows and moment <= rows[-1][0]):
                raise ValueError("Unexpected columns or timestamp order.")
        except ValueError:
            rejected += 1
            continue
        rows.append((moment, *map(number, values)))
    return rows, rejected


def integrate(rows, index, start, end):
    """Integrate adjacent valid samples, clipping to boundaries without extrapolation."""
    area = covered = 0.0
    edge_values = []
    for left, right in zip(rows, rows[1:]):
        t0, t1 = left[0], right[0]
        first, last = max(start, t0), min(end, t1)
        a, b = left[index], right[index]
        if first >= last or t1 - t0 > MAX_GAP_SECONDS or a is None or b is None:
            continue
        leading = a + (b - a) * (first - t0) / (t1 - t0)
        trailing = a + (b - a) * (last - t0) / (t1 - t0)
        covered += last - first
        area += (last - first) * (leading + trailing) / 2
        edge_values.extend((leading, trailing))
    return area, covered, edge_values


def device_metrics(rows, start, end):
    inside = [row for row in rows if start <= row[0] < end]
    gaps = [b[0] - a[0] for a, b in zip(inside, inside[1:])]
    result = {"samples": len(inside), "median_interval_ms": median(gaps) * 1000 if gaps else None,
              "gaps_over_350ms": sum(gap > MAX_GAP_SECONDS for gap in gaps), "metrics": {}}
    for index, field in enumerate(FIELDS, start=1):
        values = [row[index] for row in inside if row[index] is not None]
        area, covered, edges = integrate(rows, index, start, end)
        result["metrics"][field] = {"mean": area / covered if covered else mean(values) if values else None,
                                     "mean_basis": "time_weighted" if covered else "inside_samples",
                                     "peak": max(values + edges, default=None), "valid_samples": len(values),
                                     "missing_samples": len(inside) - len(values), "covered_seconds": covered}
        if field == "power_watts":
            result["energy"] = {"observed_joules": area if covered else None,
                                "observed_wh": area / 3600 if covered else None,
                                "coverage_fraction": covered / (end - start) if end > start else 0.0}
    return result


class ProcessMemory(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("page_faults", wintypes.DWORD)] + [
        (field, ctypes.c_size_t) for field in ("peak_working_set", "working_set", "peak_paged_pool", "paged_pool",
                                              "peak_nonpaged_pool", "nonpaged_pool", "pagefile", "peak_pagefile")]


def working_set_reader():
    if os.name != "nt":
        return lambda: None
    try:
        handle_fn = ctypes.windll.kernel32.GetCurrentProcess
        handle_fn.restype = wintypes.HANDLE
        handle = handle_fn()
        get_info = ctypes.windll.psapi.GetProcessMemoryInfo
        get_info.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessMemory), wintypes.DWORD)
        get_info.restype = wintypes.BOOL
    except (AttributeError, OSError):
        return lambda: None

    def read():
        counters = ProcessMemory()
        counters.cb = ctypes.sizeof(counters)
        if get_info(handle, ctypes.byref(counters), counters.cb):
            return counters.working_set / 2**20
        return None

    return read


class Sampler:
    def __init__(self, directory):
        self.directory = directory
        self.offset = int(datetime.now().astimezone().utcoffset().total_seconds())
        self.memory = working_set_reader()
        self.phases = {}
        self.active = None
        self.process = None
        self.error = None
        executable = shutil.which("nvidia-smi")
        self.command = ([executable, "--id=0", f"--query-gpu={QUERY}", "--format=csv,noheader,nounits",
                         f"--loop-ms={INTERVAL_MS}"] if executable else None)

    def __enter__(self):
        self.stderr = (self.directory / "nvidia-smi.stderr.log").open("w", encoding="utf-8")
        if self.command is None:
            self.error = "nvidia-smi was not found on PATH."
            return self
        try:
            self.process = subprocess.Popen(self.command, stdout=subprocess.PIPE, stderr=self.stderr,
                                            text=True, encoding="utf-8", errors="replace", bufsize=1,
                                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as error:
            self.error = repr(error)
            return self
        self.reader = Thread(target=self.collect, daemon=True)
        self.reader.start()
        return self

    def collect(self):
        with ((self.directory / "gpu-raw.csv").open("w", encoding="utf-8", newline="", buffering=1) as raw,
              (self.directory / "python-ram.csv").open("w", encoding="utf-8", newline="", buffering=1) as ram):
            writer = csv.writer(ram)
            writer.writerow(("collector_epoch_seconds", "python_working_set_mib"))
            for line in self.process.stdout:
                raw.write(line)
                writer.writerow((time(), self.memory()))

    def mark(self, phase):
        mark = {"epoch_seconds": time(), "monotonic_seconds": perf_counter(), "cpu_seconds": process_time(),
                "python_working_set_mib": self.memory()}
        with (self.directory / "phase-markers.jsonl").open("a", encoding="utf-8", newline="\n") as handle:
            if self.active is not None:
                self.phases[self.active]["end"] = mark
                handle.write(json.dumps({"phase": self.active, "edge": "end", **mark}) + "\n")
            self.active = phase
            if phase is not None:
                self.phases[phase] = {"start": mark}
                handle.write(json.dumps({"phase": phase, "edge": "start", **mark}) + "\n")

    def __exit__(self, *_):
        if self.active is not None:
            self.mark(None)
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
            else:
                self.error = f"nvidia-smi exited early with status {self.process.returncode}."
            self.process.wait(timeout=10)
            self.reader.join(timeout=5)
        self.stderr.close()

    def report(self):
        raw = self.directory / "gpu-raw.csv"
        with raw.open(encoding="utf-8", newline="") if raw.exists() else open(os.devnull) as handle:
            samples, rejected = parse_samples(handle, self.offset)
        ram = self.directory / "python-ram.csv"
        with ram.open(encoding="utf-8", newline="") if ram.exists() else open(os.devnull) as handle:
            rss = [(float(row["collector_epoch_seconds"]), float(row["python_working_set_mib"]))
                   for row in csv.DictReader(handle) if row["python_working_set_mib"]]
        output = {}
        for phase, record in self.phases.items():
            start, end = record["start"], record["end"]
            left, right = start["epoch_seconds"], end["epoch_seconds"]
            working_sets = [val for moment, val in rss if left <= moment < right] + [
                mark["python_working_set_mib"] for mark in (start, end) if mark["python_working_set_mib"] is not None]
            output[phase] = {**record, **device_metrics(samples, left, right),
                             "wall_seconds": end["monotonic_seconds"] - start["monotonic_seconds"],
                             "python_cpu_seconds": end["cpu_seconds"] - start["cpu_seconds"],
                             "python_peak_sampled_working_set_mib": max(working_sets, default=None)}
        return {"command": self.command, "offset_seconds": self.offset, "requested_sample_interval_ms": INTERVAL_MS,
                "valid_timestamp_samples": len(samples), "rejected_rows": rejected, "source_error": self.error,
                "phases": output}
