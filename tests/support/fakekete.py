"""A stand-in for kete: the names ``rapidpipe.science.alerts.kona`` calls, with no orbits.

The real kete fetches the orbit table (JPL's SBDB, which `dev` calls the
MPC's) and SPICE kernels and integrates n-body; this fake does not move
anything: a state's position is a unit vector toward its predicted
``(ra, dec)``, so a test controls what is in the cone. Its states parquet is
real and has kete 1.x's columns and types (``frame`` int32, ``center``
int64), and its reader refuses a file without ``frame`` as 1.x's does, so
kona's day file is converted to it as to the real kete. The geometry kona
does itself (km to AU, the slide to the mid-time, the heliocentric
re-centre) runs on this fake's small vector type and is checked by the
tests of ``observer_state``.

Install with ``monkeypatch.setattr(kona, "_kete", lambda: fakekete)``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone

import pyarrow as pa
import pyarrow.parquet as pq

AU_KM = 149597870.7


class constants:  # noqa: N801 - kete's name
    AU_KM = AU_KM


class Frames:
    Ecliptic = "Ecliptic"
    Equatorial = "Equatorial"


@dataclass
class Time:
    jd: float

    @classmethod
    def from_iso(cls, s: str) -> "Time":
        iso = s[:-1] if s.endswith("Z") else s
        dt = datetime.fromisoformat(iso).replace(tzinfo=timezone.utc)
        epoch = datetime(1858, 11, 17, tzinfo=timezone.utc)
        return cls(2400000.5 + (dt - epoch).total_seconds() / 86400.0)

    @classmethod
    def from_mjd(cls, mjd: float, scaling: str = "tdb") -> "Time":
        return cls(2400000.5 + float(mjd))


def unit(ra: float, dec: float) -> tuple[float, float, float]:
    """The unit vector toward ``(ra, dec)``, degrees."""
    a, d = math.radians(ra), math.radians(dec)
    return (math.cos(d) * math.cos(a), math.cos(d) * math.sin(a), math.sin(d))


class Vector:
    """A 3-vector whose sky direction (``ra``, ``dec``) is its own, or one a test gives it."""

    def __init__(self, xyz, frame=None, ra=None, dec=None):
        self.xyz = tuple(float(v) for v in xyz)
        self.frame = frame
        self._ra, self._dec = ra, dec

    @classmethod
    def from_ra_dec(cls, ra: float, dec: float, r=None) -> "Vector":
        return cls((0.0, 0.0, 0.0), ra=ra, dec=dec)

    def __getitem__(self, i: int) -> float:
        return self.xyz[i]

    def __sub__(self, other: "Vector") -> "Vector":
        """Keeps this vector's sky direction: a state's direction from the observer is its own here."""
        return Vector([a - b for a, b in zip(self.xyz, other.xyz)], self.frame, self.ra, self.dec)

    @property
    def as_equatorial(self) -> "Vector":
        return self

    @property
    def ra(self) -> float:
        if self._ra is not None:
            return self._ra
        return math.degrees(math.atan2(self.xyz[1], self.xyz[0])) % 360.0

    @property
    def dec(self) -> float:
        if self._dec is not None:
            return self._dec
        return math.degrees(math.atan2(self.xyz[2], math.hypot(self.xyz[0], self.xyz[1])))


@dataclass
class State:
    desig: str
    jd: object
    pos: Vector
    vel: Vector
    frame: object = None
    center_id: int = 10

    def change_center(self, center_id: int) -> "State":
        return State(self.desig, self.jd, self.pos, self.vel, self.frame, center_id)


class _Fov:
    def __init__(self, pointing: Vector, angle: float, observer: State) -> None:
        self.pointing, self.angle, self.observer = pointing, angle, observer


class fov:  # noqa: N801 - kete's module name
    ConeFOV = _Fov


class _Seen:
    def __init__(self, states, fov) -> None:
        self.states, self.fov = states, fov


def _sep_deg(ra1, dec1, ra2, dec2) -> float:
    a, b, c, d = map(math.radians, (ra1, dec1, ra2, dec2))
    return math.degrees(math.acos(max(-1.0, min(1.0, math.sin(b) * math.sin(d)
                                                 + math.cos(b) * math.cos(d) * math.cos(a - c)))))


def propagate_n_body(states, jd, **kwargs):
    return list(states)


def fov_state_check(obj_state, fovs, dt_limit=3.0, include_asteroids=False):
    """Each fov's states within its cone of the pointing; the state's ``pos`` carries the sky direction."""
    return [_Seen([s for s in obj_state
                   if _sep_deg(s.pos.ra, s.pos.dec, f.pointing.ra, f.pointing.dec) <= f.angle], f)
            for f in fovs]


class flux:  # noqa: N801 - kete's module name
    @staticmethod
    def hg_apparent_mag(sun2obj, sun2obs, h_mag, g_param):
        return h_mag + 5.0  # a stand-in: H plus a fixed distance term


#: kete 1.x's integer frames, as its parquet writes them.
FRAME_CODES = {Frames.Equatorial: 1, Frames.Ecliptic: 2}


class SimultaneousStates:
    """The states, saved and loaded as kete 1.x's parquet: its columns, its types, its required ``frame``."""

    def __init__(self, states, fov=None) -> None:
        self.states = list(states)

    def save_parquet(self, filename: str) -> None:
        rows = self.states
        jd = [float(getattr(s.jd, "jd", s.jd)) if s.jd is not None else math.nan for s in rows]
        pq.write_table(pa.table({
            "desig": pa.array([str(s.desig) for s in rows], pa.string()),
            "jd": pa.array(jd, pa.float64()),
            **{c: pa.array([s.pos.xyz[i] for s in rows], pa.float64()) for i, c in enumerate("xyz")},
            **{c: pa.array([s.vel.xyz[i] for s in rows], pa.float64()) for i, c in enumerate(("vx", "vy", "vz"))},
            "frame": pa.array([FRAME_CODES.get(s.pos.frame, 1) for s in rows], pa.int32()),
            "center": pa.array([int(s.center_id) for s in rows], pa.int64())}), filename)

    @classmethod
    def load_parquet(cls, filename: str) -> "SimultaneousStates":
        table = pq.read_table(filename)
        if "frame" not in table.column_names:
            raise OSError("File doesn't contain the correct columns")       # kete 1.x's refusal
        if table.schema.field("frame").type != pa.int32() or table.schema.field("center").type != pa.int64():
            raise OSError("Frames are not all ints.")                        # 1.x reads i32 and i64
        names = {v: k for k, v in FRAME_CODES.items()}
        c = table.to_pydict()
        return cls([State(d, Time(jd), Vector((x, y, z), frame=names[f]), Vector((vx, vy, vz), frame=names[f]),
                          names[f], center)
                    for d, jd, x, y, z, vx, vy, vz, f, center in zip(
                        c["desig"], c["jd"], c["x"], c["y"], c["z"], c["vx"], c["vy"], c["vz"],
                        c["frame"], c["center"])])


class horizons:  # noqa: N801 - kete's module name
    @staticmethod
    def fetch_known_orbit_data():
        raise RuntimeError("the fake kete has no network: give ingest_day a table through the test")


#: The epoch the fake gives every orbit, inside kona.KERNEL_JD_RANGE; a table may carry its
#: own ``jd`` list to put an orbit outside it.
EPOCH_JD = 2461200.5


def _table_to_states(table):
    jds = getattr(table, "jd", None) or [EPOCH_JD] * len(table.desig)
    return [State(d, jd, Vector(unit(ra, dec), frame=Frames.Equatorial), Vector((0.0, 0.0, 0.0), frame=Frames.Equatorial))
            for d, jd, ra, dec in zip(table.desig, jds, table.ra, table.dec)]


class conversion:  # noqa: N801 - kete's module name, where 2.x and 3.x keep table_to_states
    table_to_states = staticmethod(_table_to_states)


class mpc:  # noqa: N801 - kete's module name; 1.x keeps table_to_states here
    table_to_states = staticmethod(_table_to_states)
