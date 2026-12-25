"""Consumer gate: the built image's real consumers, run with the network removed and traced.

``import-gate.py`` proves the image's modules import. That is too narrow to
prove the image stays inside the deployment's network: a library can import
cleanly and contact an outside host when it is first used (kete downloads
the kernels its cache lacks; onnxruntime's telemetry uploads from a thread
of its own about ten seconds after its import; astropy fetches a
leap-second table when the installed one has expired). This gate runs the
consumers themselves, in the image, each in a process of its own under
``strace -f``, and fails on any connection, addressed send or name lookup
to a host outside the loopback, by any thread or child process, in Python
or in native code, whatever the library then returns.

``build.sh`` runs it on every build that is not the CI stand-in, in two
container runs of the image it has just built:

``fetch DIR``, with the network
    The kernel set and the real/bogus model the shipped settings name are
    read from their stores by the pipeline's own code, to ``DIR``.

``run DIR --strace PATH``, with no network
    The five cases below, in order. ``PATH`` is the build host's ``strace``,
    mounted in: the base image carries no tracer.

The cases, and what each must show:

``match``
    The packet stage's solar-system match on a synthetic day of two
    objects, the kernel set present: kete imported on the staged set, the
    observer placed from an L2 header, the day moved to the exposure by
    n-body, the cone checked. The object in the cone is predicted and
    matched to a source at its position; the object behind the Sun is not.
``realbogus``
    The difference stage's real/bogus classifier on the model: every one
    of twenty synthetic sources gets a finite score.
``flight``
    ``kona.ephemeris_from_header`` on a flight header (start and end times,
    no mid-time) with astropy's leap-second tables treated as expired, the
    condition under which astropy would download one: the mid-time.
``absent-kernel``
    The same match with one file of the kernel set withheld: it must end
    as not run, the record naming the file, and kete not imported.
``canary``
    A child process that attempts a connection to an outside address and
    exits 0. The gate requires its own trace to hold that attempt, refused
    as unreachable: a gate that cannot see an attempt, or that runs with a
    network, fails. ``--invert-self-check`` judges this case as a consumer
    instead, so the gate fails naming the address; it is for showing the
    gate fail and is never passed by ``build.sh``.

A consumer that is skipped is a failure: each case prints its result and
the gate checks it. After its result each of the first three cases stays
alive for :data:`HOLD_S` seconds, because a sender on a timer of its own
is silent in a process that exits at once.

Run as: <python> consumer-gate.py fetch DIR
        <python> consumer-gate.py run DIR --strace PATH [--invert-self-check]
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

#: The cases, in order. The first three are the consumers.
CASES = ("match", "realbogus", "flight", "absent-kernel", "canary")

#: Seconds a consumer's process stays alive after its result. onnxruntime
#: 1.32.0's telemetry made its first lookup about ten seconds after its
#: import (traced 2026-12-08); twice that.
HOLD_S = 20.0

#: Where the canary connects: TEST-NET-1 (RFC 5737), routed nowhere.
CANARY = ("192.0.2.1", 9)

#: The calls traced: a connection, and the three sends that can carry a
#: destination of their own. A name lookup is one of these to port 53.
TRACED = "connect,sendto,sendmsg,sendmmsg"

#: Address families that never leave the host.
LOCAL_FAMILIES = {"AF_UNIX", "AF_LOCAL", "AF_NETLINK", "AF_UNSPEC"}

_SOCKADDR = re.compile(r"\{sa_family=(AF_\w+)([^{}]*)\}")
_ADDRESS = re.compile(r'inet_addr\("([^"]+)"\)|inet_pton\(AF_INET6, "([^"]+)"')
_PORT = re.compile(r"sin6?_port=htons\((\d+)\)")
_LINE = re.compile(r"^(\d+)\s+(.*)$")
_RESULT = re.compile(r"\)\s+= (.+)$")


# ---------------------------------------------------------------------------
# Reading a trace
# ---------------------------------------------------------------------------

def attempts(trace: str) -> list[dict]:
    """The outside attempts in ``strace -f -o`` output: one per destination address.

    An attempt is a traced call carrying a socket address that is not the
    host's own: any family but the local ones, any internet address outside
    the loopback, and any internet address at port 53 (a name lookup, which
    in a namespace with no resolver configured goes to the loopback). Each
    is ``{"pid", "address", "port", "lookup", "result", "line"}``;
    ``result`` is what the call returned, taken from the call's resumed
    line when another thread's output split it.
    """
    found: list[dict] = []
    pending: dict[str, list[dict]] = {}
    for raw in trace.splitlines():
        line = _LINE.match(raw)
        if not line:
            continue
        pid, rest = line.groups()
        here = [a for a in (_attempt(pid, family, body, raw) for family, body in _SOCKADDR.findall(rest)) if a]
        found.extend(here)
        result = _RESULT.search(rest)
        if rest.startswith("<... ") and result:
            for attempt in pending.pop(pid, []) + here:
                attempt["result"] = result.group(1)
        elif rest.endswith("<unfinished ...>"):
            pending.setdefault(pid, []).extend(here)
        elif result:
            for attempt in here:
                attempt["result"] = result.group(1)
    return found


def _attempt(pid: str, family: str, body: str, raw: str) -> dict | None:
    if family in LOCAL_FAMILIES:
        return None
    address = _ADDRESS.search(body)
    port = _PORT.search(body)
    text = (address.group(1) or address.group(2)) if address else family
    number = int(port.group(1)) if port else None
    lookup = number == 53
    if address and not lookup:
        try:
            ip = ipaddress.ip_address(text.split("%")[0])
        except ValueError:
            ip = None
        if ip is not None and (getattr(ip, "ipv4_mapped", None) or ip).is_loopback:
            return None
    return {"pid": int(pid), "address": text, "port": number, "lookup": lookup, "result": "", "line": raw}


# ---------------------------------------------------------------------------
# The inputs: read from the stores with the network, used without it
# ---------------------------------------------------------------------------

def shipped_settings() -> dict:
    """The shipped base settings, as a run with no overlay and no ``--set`` resolves them."""
    import rapidpipe
    from rapidpipe.foundation import layers

    return layers.resolve(Path(rapidpipe.__file__).parent / "settings" / "foundation-thin.toml")[0]


def fetch(inputs: Path) -> int:
    """Copy the kernel set and the model the shipped settings name from their stores to ``inputs``."""
    from rapidpipe.foundation import prefix
    from rapidpipe.science import references
    from rapidpipe.science.alerts import kona
    from rapidpipe.science.difference import realbogus

    settings = shipped_settings()
    kernels = references.kernel_set(settings)
    into = inputs / "kete" / kernels.rsplit("/", 1)[1]
    sums = _copy(prefix.get(f"{kernels}/{kona.KERNEL_SUMS}"), into / kona.KERNEL_SUMS)
    for rel in _listed(sums):
        _copy(prefix.get(f"{kernels}/{rel}"), into / rel)
    rubrat = settings["difference"]["rubrat"]
    model = realbogus.fetch_model(realbogus.model_prefix(rubrat), rubrat, prefix.get)
    _copy(prefix.get(f"{model.prefix}/SHA256SUMS"), inputs / "model" / model.version / "SHA256SUMS")
    for path in model.files.values():
        _copy(path, inputs / "model" / model.version / path.name)
    print(f"consumer-gate: fetched the kernel set {into.name} ({len(_listed(sums))} files) "
          f"and the model {model.version}", flush=True)
    return 0


def _copy(source: Path, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, dest)
    return dest


def _listed(sums: Path) -> list[str]:
    return [line.split(maxsplit=1)[1].strip().lstrip("*") for line in sums.read_text().splitlines() if line.strip()]


def _fetched(inputs: Path, kind: str) -> tuple[Path, str]:
    """The root ``fetch`` wrote for ``kind`` (``kete`` or ``model``) and the one name under it."""
    root = inputs / kind
    (name,) = [p.name for p in root.iterdir()]
    return root, name


# ---------------------------------------------------------------------------
# The cases: each runs in a process of its own and returns its result
# ---------------------------------------------------------------------------

#: The exposure of the synthetic day, and the day.
MID_TIME, DAY = "2027-03-01T18:00:00.000", "20270301"
GAUSS_K = 0.01720209895          # AU^1.5 / day: a circular orbit's speed is GAUSS_K / sqrt(r)


def _packet_match(root: Path, kernels_root: Path, kernel_set: str, header_cards: dict, ra0: float, dec0: float,
                  source_at: tuple[float, float]) -> tuple[list, dict, object]:
    """The packet stage's solar-system match of one source, as the packet job runs it."""
    from types import SimpleNamespace

    from astropy.io import fits
    from astropy.time import Time

    from rapidpipe.foundation import prefix
    from rapidpipe.science import references
    from rapidpipe.science.alerts import kona
    from rapidpipe.science.catalogs.readers import catalog_reader
    from rapidpipe.stages import packet

    settings = shipped_settings()
    settings["packet"]["ss_kernels_root"] = kernels_root.as_uri()
    settings["packet"]["ss_kernels"] = kernel_set
    kona.use_kernels(lambda: references.kernel_set(settings), prefix.get)
    l2 = root / "l2.fits"
    fits.PrimaryHDU(header=_header(header_cards)).writeto(l2, overwrite=True)
    half = 0.05
    corners = tuple(v for dra, ddec in ((-1, -1), (1, -1), (1, 1), (-1, 1)) for v in (ra0 + dra * half, dec0 + ddec * half))
    source = SimpleNamespace(ra=source_at[0], dec=source_at[1], is_ss_candidate=False)
    catalog = packet.CatalogInput("ss", 0, catalog_reader("ss", (root / "ss").as_uri()))
    # The trigger image as the match reads it: its L2 file and its midpoint, the time the objects
    # are predicted at since schema 00.10 (the alert midpointMjd).
    mid = Time(MID_TIME, scale="utc").mjd
    matches, record = packet._best_effort(catalog, corners, mid, [source.ra], [source.dec],
                                          settings["packet"], (SimpleNamespace(l2=l2.as_uri(), midpoint=mid), [source]))
    return matches, record, source


def _header_cards(position_km, velocity_km_s, mjd: float) -> dict:
    from rapidpipe.science.alerts import kona

    cards = {kona.MID_TIME_CARD: MID_TIME, kona.EPHEMERIS_CARDS["time"]: mjd, kona.EPHEMERIS_CARDS["frame"]: "Ecliptic"}
    for axis, value in zip("xyz", position_km):
        cards[kona.EPHEMERIS_CARDS[axis]] = float(value)
    for axis, value in zip("xyz", velocity_km_s):
        cards[kona.EPHEMERIS_CARDS["v" + axis]] = float(value)
    return cards


def _header(cards: dict):
    """An L2 primary header holding ``cards`` as the intake writes them, ``HIERARCH`` cards."""
    from astropy.io import fits

    header = fits.Header()
    for card, value in cards.items():
        header["HIERARCH " + card] = value
    return header


def _day(root: Path, record: dict) -> Path:
    from rapidpipe.science.alerts import kona

    day = root / "ss" / DAY
    day.mkdir(parents=True)
    (day / kona.SS_INFO).write_text(json.dumps(record))
    return day


def case_match(inputs: Path, work: Path) -> dict:
    """The match with its kernels: the object in the cone predicted and matched, the other not."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    from astropy.time import Time

    from rapidpipe.foundation import prefix
    from rapidpipe.science import references
    from rapidpipe.science.alerts import kona

    kernels_root, kernel_set = _fetched(inputs, "kete")
    settings = shipped_settings()
    settings["packet"]["ss_kernels_root"] = kernels_root.as_uri()
    settings["packet"]["ss_kernels"] = kernel_set
    kona.use_kernels(lambda: references.kernel_set(settings), prefix.get)
    k = kona._kete()
    # The observer: 1 % beyond the Earth from the Sun, moving with it (about where L2 is), given
    # to the header as the L2 file gives it: barycentric, km and km/s, at the mid-time.
    mid = Time(MID_TIME, scale="utc")
    earth = k.spice.get_state("Earth", k.Time.from_mjd(mid.mjd, scaling="utc").jd, center=0)
    au = k.constants.AU_KM
    position = [v * 1.01 * au for v in earth.pos]
    velocity = [v * 1.01 * au / 86400.0 for v in earth.vel]
    cards = _header_cards(position, velocity, mid.mjd)
    eph = kona.Ephemeris(mid_time=MID_TIME, time=mid.mjd, frame="Ecliptic", position=tuple(position),
                         velocity=tuple(velocity))
    observer, image_time = kona.observer_state(eph)
    # The day: two objects on circular orbits at 2.5 AU at the day's noon, one beyond the observer
    # from the Sun (in the cone), one on the Sun's far side.
    noon = kona.noon_jd(DAY)
    sun_to_obs = [float(v) for v in observer.pos]
    r = sum(v * v for v in sun_to_obs) ** 0.5
    unit = [v / r for v in sun_to_obs]
    speed = GAUSS_K / 2.5 ** 0.5
    states = []
    for name, side in (("GATE-IN", 1.0), ("GATE-OUT", -1.0)):
        pos = k.Vector([side * 2.5 * u for u in unit], frame=k.Frames.Ecliptic)
        vel = k.Vector([side * -unit[1] * speed, side * unit[0] * speed, 0.0], frame=k.Frames.Ecliptic)
        states.append(k.State(name, noon, pos, vel))
    day = _day(work, {"release": DAY, "epoch_jd": noon, "n_objects": len(states), "complete": True})
    k.SimultaneousStates(states).save_parquet(str(day / kona.STATES_NAME))
    pq.write_table(pa.table({"desig": [s.desig for s in states], "h": [15.0, 15.0], "g": [0.15, 0.15]}),
                   day / kona.HG_NAME)
    # Where the cone points: at the first object, as moved to the mid-time.
    moved = k.propagate_n_body([states[0]], image_time.jd)[0]
    seen = (moved.pos - observer.pos).as_equatorial
    hg = {name: (15.0, 0.15, float("nan")) for name in ("GATE-IN", "GATE-OUT")}  # H, G, sigma_t (none kept)
    predictions = kona.predict(states, hg, eph,
                               float(seen.ra), float(seen.dec))
    if set(predictions) != {"GATE-IN"}:
        raise AssertionError(f"the cone check predicted {sorted(predictions)}, not the one object in the cone")
    ra, dec, vmag, _, _ = predictions["GATE-IN"]  # with the motion angle and sigmaAlong, None without sigma_t
    matches, record, source = _packet_match(work, kernels_root, kernel_set, cards, float(seen.ra), float(seen.dec),
                                            (ra, dec))
    if "error" in record or not matches[0] or matches[0][0].designation != "GATE-IN" or not source.is_ss_candidate:
        raise AssertionError(f"the packet stage's match did not find the object at its predicted place: {record}")
    return {"kete": k.__version__, "kernels": record["kernels"], "predicted": sorted(predictions),
            "ra": round(ra, 6), "dec": round(dec, 6), "vmag": None if vmag is None else round(vmag, 3),
            "n_in_cone": record["n_in_cone"], "match_sep_arcsec": round(float(matches[0][0].sep), 4)}


def case_absent_kernel(inputs: Path, work: Path) -> dict:
    """The match with one kernel file withheld: not run, the file named, kete not imported."""
    from rapidpipe.science.alerts import kona

    kernels_root, kernel_set = _fetched(inputs, "kete")
    listed = _listed(kernels_root / kernel_set / kona.KERNEL_SUMS)
    withheld = listed[len(listed) // 2]
    short = work / "kete" / kernel_set
    for rel in [kona.KERNEL_SUMS, *listed]:
        if rel != withheld:
            (short / rel).parent.mkdir(parents=True, exist_ok=True)
            (short / rel).symlink_to(kernels_root / kernel_set / rel)
    _day(work, {"release": DAY, "epoch_jd": kona.noon_jd(DAY), "n_objects": 0, "complete": True})
    cards = _header_cards((1.5e8, 0.0, 0.0), (0.0, 30.0, 0.0), 61465.75)
    matches, record, _ = _packet_match(work, work / "kete", kernel_set, cards, 10.0, 10.0, (10.0, 10.0))
    ran = matches != [None] or "error" not in record
    result = {"run": ran, "withheld": withheld, "error": record.get("error", ""),
              "kete_imported": "kete" in sys.modules}
    if ran or withheld not in result["error"] or result["kete_imported"]:
        raise AssertionError(f"the match with {withheld} withheld did not end as not run naming it: {result}")
    return result


def case_realbogus(inputs: Path, work: Path) -> dict:
    """One real/bogus inference on synthetic stamps: a finite score for every source."""
    import numpy as np
    import pyarrow as pa

    from rapidpipe.foundation import prefix
    from rapidpipe.science.difference import realbogus

    rubrat = shipped_settings()["difference"]["rubrat"]
    root, version = _fetched(inputs, "model")
    model = realbogus.fetch_model((root / version).as_uri(), rubrat, prefix.get)
    classifier = realbogus.load_classifier(model.files["model"], model.files["feats_scaler"],
                                           model.files["threshold_json"], rubrat["survey_id"], rubrat["batch_size"])
    rng = np.random.default_rng(1)
    n, size = 20, 512
    yy, xx = np.mgrid[:size, :size]
    x, y = rng.uniform(60, size - 60, n), rng.uniform(60, size - 60, n)
    stars = sum(500 * np.exp(-((xx - a) ** 2 + (yy - b) ** 2) / 4.5) for a, b in zip(x, y))
    reference = rng.normal(0, 3, (size, size)).astype(np.float32)
    science = (reference + stars + rng.normal(0, 3, (size, size))).astype(np.float32)
    columns = {c: rng.uniform(0.1, 1.0, n) for c in realbogus.CATALOG_COLUMNS.values()}
    columns.update(x_fit=x, y_fit=y, flux_fit=np.full(n, 7000.0), flux_err=np.full(n, 90.0),
                   n_pixels_fit=np.full(n, 25.0), flags=np.zeros(n))
    scores = realbogus.score(classifier, science, reference, science - reference, pa.table(columns), "F146")["rb_score"]
    if len(scores) != n or not np.isfinite(scores).all():
        raise AssertionError(f"{int(np.isfinite(scores).sum())} of {n} synthetic sources were scored")
    return {"onnxruntime": sys.modules["onnxruntime"].__version__, "model": model.version, "scored": n,
            "lowest": round(float(scores.min()), 4), "highest": round(float(scores.max()), 4)}


def case_flight(inputs: Path, work: Path) -> dict:
    """The flight header's mid-time with the leap-second tables treated as expired."""
    import warnings

    import astropy
    from astropy.config import set_temp_cache
    from astropy.time import Time
    from astropy.utils import iers

    from rapidpipe.science.alerts import kona

    iers.LeapSeconds._today = staticmethod(lambda: Time("2099-01-01", scale="tai"))
    cards = {k: v for k, v in _header_cards((1.5e8, 0.0, 0.0), (0.0, 30.0, 0.0), 61337.5).items()
             if k != kona.MID_TIME_CARD}
    cards.update({kona.START_TIME_CARD: "2026-10-24T10:56:43.838", kona.END_TIME_CARD: "2026-10-24T10:57:47.086"})
    with set_temp_cache(str(work)), warnings.catch_warnings():
        warnings.simplefilter("ignore")
        mid_time = kona.ephemeris_from_header(_header(cards)).mid_time
    if mid_time != "2026-10-24T10:57:15.462":
        raise AssertionError(f"the flight header's mid-time is {mid_time}")
    return {"astropy": astropy.__version__, "mid_time": mid_time, "auto_download": bool(iers.conf.auto_download)}


def case_canary(inputs: Path, work: Path) -> dict:
    """A child process attempts a connection to the canary's address and exits 0."""
    child = ("import socket; s = socket.socket(); s.settimeout(1.0); "
             f"print('connect_ex', s.connect_ex({CANARY!r}))")
    done = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True)
    if done.returncode != 0:
        raise AssertionError(f"the canary's child ended with exit {done.returncode}: {done.stderr.strip()}")
    return {"child_exit": done.returncode, "child_said": done.stdout.strip()}


RUNNERS = {"match": case_match, "realbogus": case_realbogus, "flight": case_flight,
           "absent-kernel": case_absent_kernel, "canary": case_canary}


def run_case(name: str, inputs: Path) -> int:
    """One case in this process: its result as a ``RESULT`` line, then the consumers' hold."""
    with tempfile.TemporaryDirectory(prefix="gate-") as work:
        result = RUNNERS[name](inputs, Path(work))
        print("RESULT " + json.dumps(result), flush=True)
        if name in CASES[:3]:
            time.sleep(HOLD_S)
    return 0


# ---------------------------------------------------------------------------
# The gate: every case under the tracer, and the verdict
# ---------------------------------------------------------------------------

def verdict(name: str, exit_code: int, result: dict | None, found: list[dict], invert_self_check: bool = False) -> list[str]:
    """Why the case fails the gate; empty when it passes.

    A consumer and the absent-kernel case must exit 0 with a result and no
    attempt. The canary must exit 0 with exactly its own attempt in the
    trace, refused as unreachable; with ``invert_self_check`` it is judged
    as a consumer.
    """
    why = []
    if exit_code != 0 or result is None:
        why.append(f"it ended with exit {exit_code} and {'a' if result is not None else 'no'} result")
    if name == "canary" and not invert_self_check:
        mine = [a for a in found if (a["address"], a["port"]) == CANARY]
        if not mine:
            why.append(f"the trace does not hold its attempt to {CANARY[0]} port {CANARY[1]}: the tracer sees nothing")
        elif not all("ENETUNREACH" in a["result"] for a in mine):
            why.append(f"its attempt to {CANARY[0]} was not refused as unreachable ({mine[0]['result'] or 'no result'}): "
                       "the gate is not running with the network removed")
        found = [a for a in found if a not in mine]
    places: dict[tuple, list[dict]] = {}
    for a in found:
        places.setdefault((a["address"], a["port"], a["lookup"]), []).append(a)
    for (address, port, lookup), group in places.items():
        what = "name lookup" if lookup else "attempt"
        why.append(f"{len(group)} {what}(s) to {address}{'' if port is None else f' port {port}'} by process(es) "
                   f"{', '.join(str(pid) for pid in sorted({a['pid'] for a in group}))}; the first: {group[0]['line']}")
    return why


def run(inputs: Path, strace: str, invert_self_check: bool) -> int:
    """Every case under ``strace``; 0 only when each passes."""
    failed = 0
    with tempfile.TemporaryDirectory(prefix="gate-trace-") as traces:
        for name in CASES:
            trace = Path(traces) / f"{name}.trace"
            done = subprocess.run([strace, "-f", "-qq", "-s", "128", "-e", f"trace={TRACED}", "-o", str(trace),
                                   sys.executable, __file__, "case", name, str(inputs)],
                                  capture_output=True, text=True)
            said = [line for line in done.stdout.splitlines() if line.startswith("RESULT ")]
            result = json.loads(said[-1][len("RESULT "):]) if said else None
            found = attempts(trace.read_text()) if trace.is_file() else []
            why = verdict(name, done.returncode, result, found, invert_self_check)
            print(f"consumer-gate: {name}: {'FAILED' if why else 'ok'}, {len(found)} outside attempt(s) traced, "
                  f"result {json.dumps(result)}", flush=True)
            for reason in why:
                print(f"consumer-gate:   {reason}", flush=True)
            if why:
                failed += 1
                sys.stdout.write("".join(f"consumer-gate:   | {line}\n" for line in (done.stdout + done.stderr).splitlines()[-30:]))
    print(f"consumer-gate: {'FAILED' if failed else 'OK'} ({len(CASES) - failed} of {len(CASES)} cases passed)", flush=True)
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="consumer-gate.py", description=__doc__.splitlines()[0])
    verbs = parser.add_subparsers(dest="verb", required=True)
    verbs.add_parser("fetch").add_argument("inputs", type=Path)
    gate = verbs.add_parser("run")
    gate.add_argument("inputs", type=Path)
    gate.add_argument("--strace", required=True)
    gate.add_argument("--invert-self-check", action="store_true")
    case = verbs.add_parser("case")
    case.add_argument("name", choices=CASES)
    case.add_argument("inputs", type=Path)
    args = parser.parse_args(argv)
    if args.verb == "fetch":
        return fetch(args.inputs)
    if args.verb == "case":
        return run_case(args.name, args.inputs)
    return run(args.inputs, args.strace, args.invert_self_check)


if __name__ == "__main__":
    sys.exit(main())
