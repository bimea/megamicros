# megamicros.acoustics.recording.py
#
# ® Copyright 2024-2026 Bimea
# Author: bruno.gas@bimea.io
#
# MIT licence (see the package's LICENSE).

"""
Reading of the muh5 recordings written by MµBoard 5 and the antennas (megamicros-engine).

A recording session is one or several HDF5 files: ``muh5-YYYYmmdd-HHMMSS.h5``, then ``muh5-...-001.h5``,
``-002.h5``... each named after its first sample. ``Recording`` reads the file it is given and the files of the
same session that follow it, as one signal, and gives any time range of any channels without loading the rest.

Layout of a file: group ``muh5`` (attributes ``sampling_frequency``, ``mems``, ``analogs``, ``counter``,
``status``, ``dataset_length``...), datasets ``muh5/<k>/sig`` (int32, channels × dataset_length). The rows are in
the hardware order: the counter, the MEMS in increasing order, the status, the analog inputs.

Example::

    from megamicros.acoustics import Recording
    rec = Recording("muh5-20261128-165305.h5")
    print(rec.sampling_frequency, rec.mems, rec.duration)
    x = rec.read(mems=[0, 1, 2], t_start=1.0, t_stop=2.0)      # (3, 50000) int32
    pa = rec.read(mems=[0], t_start=1.0, t_stop=2.0, unit="pa")  # pascals
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

import h5py
import numpy as np

#: Pascal per digit of the Megamicros MEMS (94 dB SPL reads -26 dBFS on 24 bits): sqrt(2) / 400 000.
PA_PER_DIGIT = 3.54e-6

_NAME = re.compile(r"^(muh5-\d{8}-\d{6})(?:-(\d{3}))?\.h5$")


@dataclass
class _File:
    path: str
    first_sample: int  # in the session
    samples: int
    dataset_length: int
    datasets: int


def session_files(path: str) -> list[str]:
    """The file and the files of its session that follow it (``-001``, ``-002``...), in order."""
    directory, name = os.path.split(os.path.abspath(path))
    m = _NAME.match(name)
    if not m:
        return [path]
    index = int(m.group(2) or 0)
    candidates: dict[int, list[str]] = {}
    for other in os.listdir(directory):
        mo = _NAME.match(other)
        if mo and mo.group(2):
            candidates.setdefault(int(mo.group(2)), []).append(other)
    files = [os.path.join(directory, name)]
    stamp = m.group(1)
    while index + 1 in candidates:
        # The next file starts after this one: the earliest stamp later than the current one.
        later = sorted(c for c in candidates[index + 1] if _NAME.match(c).group(1) > stamp)
        if not later:
            break
        files.append(os.path.join(directory, later[0]))
        stamp = _NAME.match(later[0]).group(1)
        index += 1
    return files


class Recording:
    """A muh5 recording session, read lazily by time range and channel."""

    def __init__(self, path: str, follow: bool = True):
        self.files: list[str] = session_files(path) if follow else [path]
        with h5py.File(self.files[0], "r") as f:
            a = f["muh5"].attrs
            self.sampling_frequency = float(a["sampling_frequency"])
            self.mems = [int(v) for v in np.atleast_1d(a["mems"])]
            self.analogs = [int(v) for v in np.atleast_1d(a.get("analogs", []))]
            self.counter = bool(a.get("counter", False))
            self.status = bool(a.get("status", False))
            self.date = str(a.get("date", ""))
        self._parts: list[_File] = []
        first = 0
        for p in self.files:
            with h5py.File(p, "r") as f:
                g = f["muh5"]
                a = g.attrs
                if [int(v) for v in np.atleast_1d(a["mems"])] != self.mems or float(a["sampling_frequency"]) != self.sampling_frequency:
                    break  # another acquisition: the session ends here
                keys = sorted((int(k) for k in g.keys() if k.isdigit()))
                length = int(a["dataset_length"])
                if not keys:
                    break
                last = g[str(keys[-1])]["sig"].shape[1]
                samples = length * (len(keys) - 1) + last
                self._parts.append(_File(p, first, samples, length, len(keys)))
                first += samples
        self.files = [part.path for part in self._parts]
        self.samples = first
        self.duration = self.samples / self.sampling_frequency
        # Row of each channel in a dataset.
        row = 0
        self._counter_row = None
        if self.counter:
            self._counter_row = row
            row += 1
        self._mems_row = {m: row + i for i, m in enumerate(self.mems)}
        row += len(self.mems)
        if self.status:
            row += 1
        self._analog_row = {a: row + i for i, a in enumerate(self.analogs)}

    def __repr__(self) -> str:
        return (f"Recording({len(self.files)} file(s), {len(self.mems)} MEMS, analogs {self.analogs}, "
                f"{self.sampling_frequency:g} Hz, {self.duration:.1f} s)")

    def rows(self, mems=None, analogs=None) -> list[int]:
        """Dataset rows of these channels (MEMS first, then analogs). ``mems=None``: every MEMS."""
        mems = self.mems if mems is None else list(mems)
        analogs = [] if analogs is None else list(analogs)
        try:
            return [self._mems_row[m] for m in mems] + [self._analog_row[a] for a in analogs]
        except KeyError as e:
            raise ValueError(f"channel {e.args[0]} is not in this recording") from None

    def read_samples(self, first: int, count: int, mems=None, analogs=None) -> np.ndarray:
        """``count`` samples from sample ``first`` of the session, int32, channels × samples."""
        rows = self.rows(mems, analogs)
        first = max(0, int(first))
        count = max(0, min(int(count), self.samples - first))
        out = np.empty((len(rows), count), dtype=np.int32)
        order = np.argsort(rows)
        sorted_rows = [rows[i] for i in order]
        done = 0
        for part in self._parts:
            if done >= count:
                break
            start = first + done - part.first_sample
            if start >= part.samples or start + (count - done) <= 0:
                continue
            with h5py.File(part.path, "r") as f:
                g = f["muh5"]
                while done < count and start < part.samples:
                    k, offset = divmod(start, part.dataset_length)
                    ds = g[str(k)]["sig"]
                    take = min(count - done, ds.shape[1] - offset)
                    block = ds[sorted_rows, offset:offset + take]
                    out[order, done:done + take] = block
                    done += take
                    start += take
        return out[:, :done]

    def read(self, mems=None, analogs=None, t_start: float = 0.0, t_stop: float | None = None, unit: str = "digit"):
        """Channels between two times (s). ``unit``: "digit" (int32), "pa" (pascals, MEMS) or "float"."""
        first = int(round(t_start * self.sampling_frequency))
        last = self.samples if t_stop is None else int(round(t_stop * self.sampling_frequency))
        x = self.read_samples(first, last - first, mems, analogs)
        if unit == "digit":
            return x
        if unit == "float":
            return x.astype(np.float64)
        if unit == "pa":
            return x.astype(np.float64) * PA_PER_DIGIT
        raise ValueError("unit must be 'digit', 'float' or 'pa'")
