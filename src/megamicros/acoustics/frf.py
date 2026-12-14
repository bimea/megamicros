# megamicros.acoustics.frf.py
#
# ® Copyright 2024-2026 Bimea
# Author: bruno.gas@bimea.io
#
# MIT licence (see the package's LICENSE).

"""
Frequency response of the microphones, and its correction of spectra (as MµBoard does).

Bimea measured the average response of the ICS-43434 MEMS of the Mµ32 to Mµ1024 antennas
(``FRFMemsHOSMAAvg.json`` plus its 0.905 offset): a linear factor, about 0.95 (-0.4 dB) at 1 kHz and 2.2 (+6.9 dB)
at 20 kHz. A power spectrum is corrected by dividing it by the square of the response; an amplitude spectrum by the
response. The curve is kept here every 100 Hz from 0 to 25 kHz (within 0.08 dB of the 1 Hz measurement).

Curves are exchanged as JSON files ``{"f": [Hz...], "FRF": [linear factors...]}`` (MµBoard's format, the desktop's
import and export), optionally ``"offset"`` (added to every factor) or ``"gain_db"`` instead of ``"FRF"``.

Example::

    from megamicros.acoustics import frf
    response = frf.ics43434()
    f, psd = scipy.signal.welch(x, fs=50000, nperseg=4096)
    psd_corrected = frf.correct_power(psd, f, response)
"""

from __future__ import annotations

import json
from dataclasses import dataclass

import numpy as np

_ICS43434_STEP_HZ = 100.0
_ICS43434 = np.array([
    0.93341, 0.94603, 0.96155, 0.96846, 0.96639, 0.96409, 0.95387, 0.95697, 0.95024, 0.95182,
    0.95262, 0.94852, 0.95206, 0.94687, 0.95223, 0.95164, 0.9557, 0.9653, 0.966, 0.9707,
    0.96605, 0.96617, 0.96591, 0.96566, 0.9703, 0.97364, 0.97681, 0.97157, 0.9674, 0.96454,
    0.96086, 0.95907, 0.95743, 0.95559, 0.95491, 0.9555, 0.95641, 0.95738, 0.95857, 0.96122,
    0.96199, 0.96464, 0.96608, 0.968, 0.97306, 0.97887, 0.98707, 0.99288, 0.9981, 1.002,
    1.001, 0.99575, 0.99462, 0.9929, 0.99239, 0.98371, 0.97552, 0.97003, 0.97216, 0.97612,
    0.97598, 0.97226, 0.96822, 0.96605, 0.96752, 0.97069, 0.97507, 0.9778, 0.98053, 0.97994,
    0.9828, 0.98781, 0.98925, 0.99188, 0.99153, 0.99167, 0.98821, 0.9858, 0.9932, 1.00718,
    1.01765, 1.01817, 1.01061, 1.00413, 1.00225, 1.00159, 1.00006, 1.00361, 1.00798, 1.00517,
    0.99576, 0.99039, 0.98606, 0.98477, 0.98675, 0.98969, 0.99347, 0.99235, 0.98981, 0.99246,
    0.99728, 1.0009, 1.00295, 1.00463, 1.00871, 1.01181, 1.01095, 1.01135, 1.00872, 1.00401,
    1.00095, 0.99463, 0.99864, 1.0051, 1.00809, 1.00739, 1.00543, 1.01499, 1.02271, 1.02377,
    1.02606, 1.02085, 1.01943, 1.01216, 1.01066, 1.0164, 1.0231, 1.02491, 1.02792, 1.02909,
    1.03013, 1.02642, 1.0282, 1.0322, 1.04023, 1.04168, 1.0421, 1.0341, 1.03855, 1.03865,
    1.04063, 1.0447, 1.04541, 1.05124, 1.04957, 1.05256, 1.05729, 1.06428, 1.0703, 1.07626,
    1.07828, 1.08253, 1.07302, 1.06942, 1.06465, 1.067, 1.07389, 1.07741, 1.08278, 1.0927,
    1.09685, 1.10092, 1.10018, 1.10245, 1.10762, 1.10934, 1.12061, 1.13701, 1.16119, 1.17513,
    1.1874, 1.18977, 1.19698, 1.20695, 1.22988, 1.25318, 1.26944, 1.27935, 1.27274, 1.29035,
    1.31156, 1.33136, 1.35565, 1.38684, 1.40543, 1.41939, 1.4193, 1.46789, 1.54191, 1.62413,
    1.67209, 1.69045, 1.72482, 1.75439, 1.78368, 1.81482, 1.85874, 1.93624, 2.04111, 2.13694,
    2.21741, 2.26589, 2.33586, 2.38526, 2.47208, 2.48738, 2.45947, 2.44097, 2.40539, 2.39257,
    2.38254, 2.3766, 2.39558, 2.36447, 2.34912, 2.29197, 2.28021, 2.24634, 2.20561, 2.14825,
    2.05723, 1.90607, 1.72044, 1.52917, 1.36176, 1.22636, 1.13288, 1.0735, 1.04633, 1.02914,
    1.02391, 1.02122, 1.02107, 1.01761, 1.0121, 1.0054, 1.00073, 1.00066, 1.00159, 0.99965,
    0.99668, 0.99248, 0.98795, 0.98481, 0.98454, 0.98343, 0.98285, 0.98145, 0.9807, 0.97922,
    0.97844,
])


@dataclass
class FrequencyResponse:
    """Linear magnitude ``gain`` at increasing frequencies ``f`` (Hz)."""

    f: np.ndarray
    gain: np.ndarray
    name: str = ""

    def at(self, frequencies) -> np.ndarray:
        """The response at these frequencies: linear interpolation, held beyond the ends."""
        return np.interp(np.asarray(frequencies, dtype=np.float64), self.f, self.gain)

    def db_at(self, frequencies) -> np.ndarray:
        return 20.0 * np.log10(self.at(frequencies))


def ics43434() -> FrequencyResponse:
    """Bimea's average response of the ICS-43434 MEMS (the desktop's default correction)."""
    return FrequencyResponse(np.arange(len(_ICS43434)) * _ICS43434_STEP_HZ, _ICS43434.copy(), "ICS-43434-Bimea")


def from_dict(d: dict, name: str = "") -> FrequencyResponse:
    """A response from MµBoard's JSON (``f`` with ``FRF`` and optional ``offset``, or ``gain_db``)."""
    f = np.asarray(d["f"], dtype=np.float64)
    if "FRF" in d or "gain" in d:
        gain = np.asarray(d.get("FRF", d.get("gain")), dtype=np.float64) + float(d.get("offset", 0.0))
    elif "gain_db" in d:
        gain = 10.0 ** (np.asarray(d["gain_db"], dtype=np.float64) / 20.0)
    else:
        raise ValueError('expected "FRF" (linear factors) or "gain_db"')
    if f.ndim != 1 or len(f) < 2 or f.shape != gain.shape:
        raise ValueError('"f" and the gains must be lists of the same length (2 points at least)')
    if np.any(np.diff(f) <= 0) or np.any(~np.isfinite(gain)) or np.any(gain <= 0):
        raise ValueError('"f" must increase and the gains be positive')
    return FrequencyResponse(f, gain, name or str(d.get("name", "")))


def load(path: str) -> FrequencyResponse:
    with open(path, encoding="utf-8") as fp:
        return from_dict(json.load(fp), name=str(path))


def save(response: FrequencyResponse, path: str) -> None:
    """Writes MµBoard's format (re-read by ``load``, the desktop and MµBoard)."""
    with open(path, "w", encoding="utf-8") as fp:
        json.dump({"name": response.name, "f": response.f.tolist(), "FRF": response.gain.tolist()}, fp, indent=1)


def correct_power(power, frequencies, response: FrequencyResponse) -> np.ndarray:
    """A power spectrum (or PSD, or cross-spectra on the last axis = frequencies) divided by |H(f)|²."""
    return np.asarray(power) / response.at(frequencies) ** 2


def correct_amplitude(amplitude, frequencies, response: FrequencyResponse) -> np.ndarray:
    """An amplitude (or complex) spectrum divided by |H(f)|."""
    return np.asarray(amplitude) / response.at(frequencies)
