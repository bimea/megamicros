"""Tests of megamicros.acoustics (pytest): beamforming, frequency response, OMP, recordings."""

import json
import os

import h5py
import numpy as np
import pytest

from megamicros.acoustics import (
    FdasBeamformer,
    Recording,
    angle_axis,
    circular_array,
    frf,
    omp,
    scan_grid,
    session_files,
)

FS = 50000.0
N = 1024
C = 343.0


def tone_from(mems, source, frequency, amplitude_pa=1.0, far=False):
    """M × N samples (digits) of a tone arriving from a point (or a unit direction, far field), on one bin."""
    t = np.arange(N) / FS
    if far:
        delays = -(mems @ source) / C
    else:
        delays = np.linalg.norm(mems - source, axis=1) / C
    pa = amplitude_pa * np.cos(2 * np.pi * frequency * (t[None, :] - delays[:, None]))
    return pa / 3.54e-6


def test_near_field_peak_at_the_source():
    mems = circular_array(32, 0.175)
    grid = scan_grid(21, 21, 1.0, 1.0, 1.0)
    source = np.array([0.4, -0.3, 1.0])
    frequency = 100 * FS / N  # on a bin
    bf = FdasBeamformer(mems, grid, FS, N, fmin=frequency - 10, fmax=frequency + 10)
    db = bf.compute(tone_from(mems, source, frequency))
    _, where = bf.peak(db)
    assert np.allclose(where, source, atol=0.051)


def test_level_of_a_focused_tone():
    # A tone of amplitude A on one bin reads 20 log10(A / 2 / 20 µPa) where it is focused.
    mems = circular_array(16, 0.1)
    frequency = 64 * FS / N
    bf = FdasBeamformer(mems, None, FS, N, fmin=frequency, fmax=frequency, phi_deg=[0.0], theta_deg=[0.0])
    db = bf.compute(tone_from(mems, np.array([0.0, 0.0, 1.0]), frequency, amplitude_pa=0.2, far=True))
    assert db[0] == pytest.approx(20 * np.log10(0.2 / 2 / 20e-6), abs=0.01)


def test_far_field_direction():
    mems = np.array([[x, y, 0.0] for x in np.linspace(-0.2, 0.2, 6) for y in np.linspace(-0.2, 0.2, 6)])
    phi, theta = angle_axis(0, 350, 10), angle_axis(0, 80, 5)
    p, t = np.deg2rad(60), np.deg2rad(40)
    u = np.array([np.sin(t) * np.cos(p), np.sin(t) * np.sin(p), np.cos(t)])
    frequency = 120 * FS / N
    bf = FdasBeamformer(mems, None, FS, N, fmin=frequency, fmax=frequency, phi_deg=phi, theta_deg=theta)
    _, where = bf.peak(bf.compute(tone_from(mems, u, frequency, far=True)))
    assert np.degrees(np.arccos(np.clip(where @ u, -1, 1))) < 3.0


def test_bad_parameters():
    with pytest.raises(ValueError):
        FdasBeamformer(circular_array(4, 0.1), scan_grid(2, 2, 1, 1, 1), FS, 1000)
    with pytest.raises(ValueError):
        FdasBeamformer(circular_array(4, 0.1), None, FS, 1024)
    bf = FdasBeamformer(circular_array(4, 0.1), scan_grid(2, 2, 1, 1, 1), FS, 1024)
    with pytest.raises(ValueError):
        bf.compute(np.zeros((3, 1024)))


def test_ics43434_response():
    r = frf.ics43434()
    assert r.db_at(1000) == pytest.approx(-0.42, abs=0.02)
    assert r.db_at(20000) == pytest.approx(6.92, abs=0.02)
    assert r.at(99999) == pytest.approx(r.gain[-1])
    psd = np.ones(3)
    assert np.allclose(frf.correct_power(psd, [1000, 10000, 20000], r), 1 / r.at([1000, 10000, 20000]) ** 2)


def test_response_files(tmp_path):
    path = tmp_path / "curve.json"
    frf.save(frf.ics43434(), str(path))
    back = frf.load(str(path))
    assert np.allclose(back.gain, frf.ics43434().gain)
    raw = frf.from_dict({"f": [0, 10], "FRF": [0.095, 0.095], "offset": 0.905})
    assert np.allclose(raw.gain, 1.0)
    assert np.allclose(frf.from_dict({"f": [0, 10], "gain_db": [0, 20]}).gain, [1, 10])
    with pytest.raises(ValueError):
        frf.from_dict({"f": [0, 0], "FRF": [1, 1]})


def test_omp_finds_a_sparse_combination():
    rng = np.random.default_rng(1)
    X = rng.normal(size=(60, 200))
    y = 2.0 * X[:, 17] + 0.5 * X[:, 120]
    result = omp(X, y, nonneg=True, ncoef=5)
    assert set(np.flatnonzero(result.coef > 0.1)) == {17, 120}


def write_muh5(path, first_value, seconds, mems=(0, 1, 2), analogs=(0,), counter=True, fs=1000, length=1000):
    """A small muh5 file: each channel counts samples, offset by 1000 × its row, from first_value."""
    rows = int(counter) + len(mems) + len(analogs)
    with h5py.File(path, "w") as f:
        g = f.create_group("muh5")
        g.attrs.update({"sampling_frequency": float(fs), "mems": np.array(mems, np.int32), "analogs": np.array(analogs, np.int32),
                        "counter": counter, "status": False, "dataset_length": length, "date": "2026-12-14 10:00:00"})
        total = int(seconds * fs)
        for k in range((total + length - 1) // length):
            n = min(length, total - k * length)
            sig = np.array([first_value + k * length + np.arange(n) + 100000 * r for r in range(rows)], dtype=np.int32)
            g.create_group(str(k)).create_dataset("sig", data=sig)


def test_recording_session_across_files(tmp_path):
    write_muh5(tmp_path / "muh5-20261214-100000.h5", 0, 2.5)
    write_muh5(tmp_path / "muh5-20261214-100003-001.h5", 2500, 1.2)
    write_muh5(tmp_path / "muh5-20261214-090000-001.h5", 0, 1.0)  # another session: earlier, not followed
    files = session_files(str(tmp_path / "muh5-20261214-100000.h5"))
    assert [os.path.basename(f) for f in files] == ["muh5-20261214-100000.h5", "muh5-20261214-100003-001.h5"]
    rec = Recording(str(tmp_path / "muh5-20261214-100000.h5"))
    assert rec.samples == 3700 and rec.duration == pytest.approx(3.7)
    # MEMS 1 is row 2 (counter first), analog 0 row 4: values 100000 × row + sample index.
    x = rec.read_samples(2400, 300, mems=[1], analogs=[0])
    assert x.shape == (2, 300)
    assert np.array_equal(x[0], 200000 + np.arange(2400, 2700))
    assert np.array_equal(x[1], 400000 + np.arange(2400, 2700))
    assert rec.read(mems=[2, 0], t_start=3.6, t_stop=10).shape == (2, 100)
    with pytest.raises(ValueError):
        rec.read(mems=[7])
