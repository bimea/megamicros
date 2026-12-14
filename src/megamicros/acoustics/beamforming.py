# megamicros.acoustics.beamforming.py
#
# ® Copyright 2024-2026 Bimea
# Author: bruno.gas@bimea.io
#
# MIT licence (see the package's LICENSE).

"""
Frequency-domain delay-and-sum beamforming (FDAS), as computed by MµBoard 5 and the antennas.

The same maths as megamicros-engine (``workers/beamforming/dsp/fdas_beamformer``): for each frame of N samples, the
spectrum X_m(f) of each microphone (no window, as the engine), the steered sum over the microphones
Y_l(f) = sum_m exp(±j 2π f d_lm / c) X_m(f) at each scanned location l, its power |Y_l(f)|² summed over the
frequency band (or its maximum, ``combine="peak"``), in dB re (N · 20 µPa · M)²: a tone of amplitude A Pa on one
FFT bin, perfectly focused, reads 20 log10(A / 2 / 20 µPa), its sound pressure level minus 3 dB.
Maps equal the engine's within float32 rounding (``tests/test_acoustics.py``, and a check against the engine's
maps on a real recording).

Near field: the locations are points (a scan plane, a volume, any list); d_lm is the distance from microphone m to
location l. Far field: the locations are directions (phi, theta); d_lm is the projection of the microphone on the
direction.

Conventions (near field): ``"physical"`` (the default here) puts the peak at the real position of a source;
``"server"`` reproduces megamicros-server and the engine's default, whose map is reflected through the centre of
the scan grid. The far field is always physical.

Example::

    import numpy as np
    from megamicros.acoustics import Recording, FdasBeamformer, scan_grid, circular_array

    rec = Recording("muh5-20261128-165305.h5")
    bf = FdasBeamformer(circular_array(32, 0.175), scan_grid(31, 31, z=1.0, half_x=1.5, half_y=1.5),
                        rec.sampling_frequency, fft_length=1024, fmin=1000, fmax=8000)
    frame = rec.read(t_start=2.0, t_stop=2.0 + 1024 / rec.sampling_frequency, unit="float")
    db = bf.compute(frame)                 # one value per location
    image = db.reshape(31, 31)             # y rows, x columns
"""

from __future__ import annotations

import numpy as np

SOUND_SPEED = 343.0  # m/s at 20 °C, as the engine
REF_PRESSURE = 20e-6
PA_PER_DIGIT = 3.54e-6
_EPSILON = 1e-12


def scan_grid(nx: int, ny: int, z: float, half_x: float, half_y: float) -> np.ndarray:
    """A regular plane at height z: y outer, x inner (index = iy * nx + ix), spanning [-half, +half]."""
    x = np.linspace(-half_x, half_x, nx) if nx > 1 else np.zeros(1)
    y = np.linspace(-half_y, half_y, ny) if ny > 1 else np.zeros(1)
    gx, gy = np.meshgrid(x, y)
    return np.column_stack([gx.ravel(), gy.ravel(), np.full(gx.size, float(z))])


def angle_axis(min_deg: float, max_deg: float, step_deg: float) -> np.ndarray:
    """An inclusive axis of angles in degrees: min, min + step, ... <= max."""
    if step_deg <= 0:
        raise ValueError("the step must be positive")
    return np.arange(min_deg, max_deg + 1e-6, step_deg)


def circular_array(count: int, radius: float, angle_offset_deg: float = 0.0) -> np.ndarray:
    """Microphones evenly spaced on a circle in the plane z = 0 (the Mµ32's 35 cm ring: 32, 0.175)."""
    a = np.deg2rad(angle_offset_deg) + 2 * np.pi * np.arange(count) / count
    return np.column_stack([radius * np.cos(a), radius * np.sin(a), np.zeros(count)])


def frequency_bins(fft_length: int, sampling_frequency: float, fmin: float = 0.0, fmax: float = 0.0) -> tuple[int, int]:
    """First and last FFT bins of the band; no band (fmin <= 0 or fmax < fmin): every bin but DC."""
    last = fft_length // 2
    if fmin <= 0.0 or fmax < fmin:
        return 1, last
    lo = max(1, int(np.floor(fmin * fft_length / sampling_frequency + 0.5)))
    hi = min(last, int(np.floor(fmax * fft_length / sampling_frequency + 0.5)))
    return lo, max(lo, hi)


class FdasBeamformer:
    """
    Delay-and-sum beamformer in the frequency domain.

    Parameters
    ----------
    mems : (M, 3) microphone positions, m, in the order of the signal's rows.
    locations : (L, 3) points (near field), or None with ``phi_deg`` and ``theta_deg`` (far field: phi outer,
        theta inner, L = len(phi) * len(theta)).
    sampling_frequency : Hz.
    fft_length : frame length, a power of two from 256 to 16384.
    fmin, fmax : band in Hz; 0, 0: every bin but DC.
    combine : "sum" (energy over the band, the engine's "std" and "band" modes) or "peak" (largest bin).
    convention : "physical" or "server" (near field).
    sound_speed : m/s.
    """

    def __init__(self, mems, locations=None, sampling_frequency: float = 50000.0, fft_length: int = 1024,
                 fmin: float = 0.0, fmax: float = 0.0, combine: str = "sum", convention: str = "physical",
                 phi_deg=None, theta_deg=None, sound_speed: float = SOUND_SPEED):
        if fft_length < 256 or fft_length > 16384 or fft_length & (fft_length - 1):
            raise ValueError("fft_length must be a power of two between 256 and 16384")
        if combine not in ("sum", "peak"):
            raise ValueError("combine must be 'sum' or 'peak'")
        if convention not in ("physical", "server"):
            raise ValueError("convention must be 'physical' or 'server'")
        self.mems = np.asarray(mems, dtype=np.float64).reshape(-1, 3)
        if len(self.mems) == 0:
            raise ValueError("at least one microphone position is required")
        self.sampling_frequency = float(sampling_frequency)
        self.fft_length = int(fft_length)
        self.combine = combine
        self.sound_speed = float(sound_speed)
        if locations is not None:
            self.locations = np.asarray(locations, dtype=np.float64).reshape(-1, 3)
            diff = self.locations[:, None, :] - self.mems[None, :, :]
            self._distances = np.sqrt((diff ** 2).sum(axis=2))  # (L, M)
            self._sign = 1.0 if convention == "physical" else -1.0
            self.far_field = False
        else:
            if phi_deg is None or theta_deg is None:
                raise ValueError("give locations (near field) or phi_deg and theta_deg (far field)")
            phi = np.deg2rad(np.asarray(phi_deg, dtype=np.float64))
            theta = np.deg2rad(np.asarray(theta_deg, dtype=np.float64))
            p, t = np.meshgrid(phi, theta, indexing="ij")  # phi outer, theta inner
            u = np.column_stack([(np.sin(t) * np.cos(p)).ravel(), (np.sin(t) * np.sin(p)).ravel(), np.cos(t).ravel()])
            self.locations = u
            self._distances = u @ self.mems.T
            self._sign = -1.0
            self.far_field = True
        self.bin_min, self.bin_max = frequency_bins(self.fft_length, self.sampling_frequency, fmin, fmax)
        self.frequencies = np.arange(self.bin_min, self.bin_max + 1) * self.sampling_frequency / self.fft_length
        self._norm = (self.fft_length * REF_PRESSURE * len(self.mems)) ** 2

    @property
    def location_count(self) -> int:
        return len(self.locations)

    def steering(self, frequency: float) -> np.ndarray:
        """(L, M) steering vectors at one frequency."""
        omega = 2.0 * np.pi * frequency / self.sound_speed
        phase = omega * self._distances
        return np.cos(phase) + 1j * self._sign * np.sin(phase)

    def spectra(self, frame, pa_per_count: float = PA_PER_DIGIT) -> np.ndarray:
        """(bins, M) spectra of a frame (M × N samples, raw digits), in pascals, over the band."""
        x = np.asarray(frame, dtype=np.float64)
        if x.shape != (len(self.mems), self.fft_length):
            raise ValueError(f"frame must be {len(self.mems)} × {self.fft_length} samples, got {x.shape}")
        spectrum = np.fft.rfft(x * pa_per_count, axis=1)
        return spectrum[:, self.bin_min:self.bin_max + 1].T

    def compute(self, frame, pa_per_count: float = PA_PER_DIGIT) -> np.ndarray:
        """The map of one frame (M × N, raw digits), in dB, one value per location."""
        return self.compute_spectra(self.spectra(frame, pa_per_count))

    def compute_spectra(self, spectra: np.ndarray) -> np.ndarray:
        """The map from (bins, M) spectra in pascals, as ``spectra`` gives them."""
        acc = np.zeros(self.location_count)
        for b, frequency in enumerate(self.frequencies):
            y = self.steering(frequency) @ spectra[b]
            power = y.real ** 2 + y.imag ** 2
            acc = np.maximum(acc, power) if self.combine == "peak" else acc + power
        return 10.0 * np.log10((acc + _EPSILON) / self._norm)

    def compute_signal(self, signal, hop: int | None = None, pa_per_count: float = PA_PER_DIGIT) -> np.ndarray:
        """Maps of successive frames of a signal (M × samples): frame k starts at k × hop (default: fft_length)."""
        hop = self.fft_length if hop is None else int(hop)
        x = np.asarray(signal)
        count = 0 if x.shape[1] < self.fft_length else (x.shape[1] - self.fft_length) // hop + 1
        return np.array([self.compute(x[:, k * hop:k * hop + self.fft_length], pa_per_count) for k in range(count)])

    def peak(self, db_map: np.ndarray) -> tuple[int, np.ndarray]:
        """Index and location (point, or unit direction in far field) of a map's maximum."""
        i = int(np.argmax(db_map))
        return i, self.locations[i]
