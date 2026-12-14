# megamicros.acoustics
#
# ® Copyright 2024-2026 Bimea
#
# MIT licence (see the package's LICENSE).

"""
Acoustic processing for the Megamicros antennas:

- ``Recording``: muh5 recordings of MµBoard 5 and the antennas, read by time range and channel;
- ``FdasBeamformer``: frequency-domain delay-and-sum beamforming, as MµBoard 5 and the antennas compute it;
- ``frf``: the microphones' frequency response and the correction of spectra;
- ``omp``: Orthogonal Matching Pursuit (sparse source localisation).
"""

from .recording import PA_PER_DIGIT, Recording, session_files
from .beamforming import FdasBeamformer, angle_axis, circular_array, frequency_bins, scan_grid
from . import frf
from .omp import omp

__all__ = [
    "PA_PER_DIGIT",
    "Recording",
    "session_files",
    "FdasBeamformer",
    "angle_axis",
    "circular_array",
    "frequency_bins",
    "scan_grid",
    "frf",
    "omp",
]
