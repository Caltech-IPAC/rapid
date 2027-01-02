"""A run's settings body, resolved at ``run create`` from three layers.

The layers, low to high,
are the base (the shipped ``base.toml``, or another full body named by ``--settings``, among them one a
run stores, written back by :func:`to_toml`), one dataset
overlay (a TOML holding only the keys that differ for that dataset, each
with the measurement that earned it in a comment) and the run's own
``--set TABLE.key=value`` overrides, applied in order. Tables merge key by
key; a value in a higher layer replaces the lower's outright. A key the
base does not have is refused, naming it, so a misspelt overlay key fails
the command instead of being ignored by every stage; the only exceptions
are :data:`OPTIONAL_KEYS`, which the base documents as absent by default.
A resolved body whose values contradict one another is refused too
(:func:`check_values`).

:func:`resolve` returns the resolved body, which the run stores and every
stage reads, and the record of how it was built, which the run stores
beside it: the body's hash and each layer's name and SHA-256. Nothing here
runs at execution time.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path
from typing import Any, Sequence

from rapidpipe.foundation import generations

#: Keys the base documents as absent by default and a higher layer may add:
#: the source root is a location (never in the repository) and the reference
#: bound differs per run (base.toml's comments on both).
OPTIONAL_KEYS = frozenset({
    ("intake", "source_root"),
    ("reference", "selection", "before_mjd"),
    ("batch", "spot"), ("batch", "spot", "queue"), ("batch", "spot", "backlog"),
    ("batch", "spot", "hedge_factor"),
})


class LayerError(ValueError):
    """A layer could not be read or parsed, or named a key the base does not have."""


def body_hash(body: dict[str, Any]) -> str:
    """``sha256:`` and the hex digest of the body's canonical JSON (keys sorted)."""
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")


def _toml_key(key: str) -> str:
    return key if _BARE_KEY.fullmatch(key) else json.dumps(key, ensure_ascii=False)


def _toml_value(value: Any, where: str) -> str:
    """One TOML value: a JSON scalar as TOML writes it, a list inline, a table in a list inline."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)                  # inf and nan are TOML's spellings too
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)     # a JSON string's escapes are a TOML basic string's
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item, where) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{_toml_key(k)} = {_toml_value(v, where)}" for k, v in value.items()) + "}"
    raise LayerError(f"settings key {where!r} holds {value!r}, which TOML cannot write")


def to_toml(body: dict[str, Any]) -> str:
    """A stored settings body as TOML text that :func:`resolve` reads back to the same body.

    Each table is a ``[dotted.header]`` with its own values first and its tables after, keys
    in the body's order. The text is parsed again before it is returned and its
    :func:`body_hash` compared with the body's, so a file this wrote gives ``run create
    --settings`` the hash the run it came from stores; a body TOML cannot hold (a null) is a
    :class:`LayerError` naming the key.
    """
    lines: list[str] = []

    def table(values: dict[str, Any], path: tuple[str, ...]) -> None:
        if path:
            lines.append(("\n" if lines else "") + "[" + ".".join(_toml_key(p) for p in path) + "]")
        for key, value in values.items():
            if not isinstance(value, dict):
                lines.append(f"{_toml_key(key)} = {_toml_value(value, '.'.join((*path, key)))}")
        for key, value in values.items():
            if isinstance(value, dict):
                table(value, (*path, key))

    table(body, ())
    text = "\n".join(lines) + "\n"
    try:
        same = body_hash(tomllib.loads(text)) == body_hash(body)
    except tomllib.TOMLDecodeError as exc:
        raise LayerError(f"the settings body does not survive TOML: {exc}") from exc
    if not same:
        raise LayerError("the settings body does not survive TOML: it reads back as a different body")
    return text


def parse_set(text: str) -> tuple[tuple[str, ...], Any]:
    """``TABLE.key=value`` as (the dotted path, the TOML-typed value).

    The value is a TOML value: ``61591.4056`` is a float, ``true`` a
    boolean, ``"s3://..."`` a string (a bare word is refused, not guessed).
    """
    dotted, sep, raw = text.partition("=")
    path = tuple(part.strip() for part in dotted.split("."))
    if not sep or len(path) < 2 or not all(path):
        raise LayerError(f"--set {text!r}: expected TABLE.key=value")
    try:
        value = tomllib.loads(f"v = {raw}")["v"]
    except tomllib.TOMLDecodeError as exc:
        raise LayerError(f"--set {text!r}: the value is not a TOML value "
                         f"(a string is quoted): {exc}") from exc
    return path, value


def _merge(lower: dict[str, Any], upper: dict[str, Any], base: dict[str, Any] | None,
           path: tuple[str, ...], layer: str) -> dict[str, Any]:
    result = dict(lower)
    for key, value in upper.items():
        here = (*path, key)
        known = base is not None and key in base
        if not known and here not in OPTIONAL_KEYS:
            raise LayerError(f"{layer}: unknown settings key {'.'.join(here)!r} "
                             f"(the base has no such key)")
        below = result.get(key)
        if isinstance(below, dict) != isinstance(value, dict) and key in result:
            raise LayerError(f"{layer}: settings key {'.'.join(here)!r} changes shape "
                             f"(a table in one layer, a value in the other)")
        if isinstance(value, dict):
            result[key] = _merge(below or {}, value, base[key] if known else None, here, layer)
        else:
            result[key] = value
    return result


def _read_toml(path: Path, what: str) -> tuple[dict[str, Any], str]:
    try:
        data = path.read_bytes()
        return tomllib.loads(data.decode("utf-8")), hashlib.sha256(data).hexdigest()
    except (OSError, ValueError) as exc:
        raise LayerError(f"cannot read the {what} file {path}: {exc}") from exc


def resolve(base: Path, overlay: Path | None = None,
            sets: Sequence[str] = ()) -> tuple[dict[str, Any], dict[str, Any]]:
    """The resolved body and its layers record, from ``base``, ``overlay`` and ``sets``.

    ``base`` is TOML, or JSON when its name ends in ``.json`` (a stored
    body). The record is ``{"settings_hash": ..., "layers": [...]}``, one
    entry per layer given: ``{"layer": "base" | "overlay", "name", "sha256"}``
    for the files, ``{"layer": "set", "sets": [...], "sha256"}`` for the
    overrides in order, hashed as their newline-joined text.
    """
    if base.suffix == ".json":
        try:
            data = base.read_bytes()
            body, digest = json.loads(data), hashlib.sha256(data).hexdigest()
        except (OSError, ValueError) as exc:
            raise LayerError(f"cannot read the settings file {base}: {exc}") from exc
    else:
        body, digest = _read_toml(base, "settings")
    if not isinstance(body, dict):
        raise LayerError(f"the settings file {base} is not a table")
    layers: list[dict[str, Any]] = [{"layer": "base", "name": base.name, "sha256": digest}]
    resolved = body
    if overlay is not None:
        upper, digest = _read_toml(overlay, "overlay")
        resolved = _merge(resolved, upper, body, (), f"overlay {overlay.name}")
        layers.append({"layer": "overlay", "name": overlay.name, "sha256": digest})
    if sets:
        for text in sets:
            path, value = parse_set(text)
            nested: Any = value
            for key in reversed(path):
                nested = {key: nested}
            resolved = _merge(resolved, nested, body, (), f"--set {text!r}")
        layers.append({"layer": "set", "sets": list(sets),
                       "sha256": hashlib.sha256("\n".join(sets).encode("utf-8")).hexdigest()})
    check_values(resolved)
    return resolved, {"settings_hash": body_hash(resolved), "layers": layers}


def override(body: dict[str, Any], record: dict[str, Any] | None, sets: Sequence[str],
             shipped: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """A stored body with ``sets`` (``TABLE.key=value``) applied, and its layers record with them added.

    A key is known when ``shipped`` has it: the base shipped with the code that will read the body.
    So a newer image's new setting can be given to a body that lacks it, and a key only the
    stored body has is refused, since nothing says that code reads it.
    """
    resolved = body
    for text in sets:
        path, nested = parse_set(text)
        for key in reversed(path):
            nested = {key: nested}
        resolved = _merge(resolved, nested, shipped, (), f"--set {text!r}")
    check_values(resolved)
    layer = {"layer": "set", "sets": list(sets), "sha256": hashlib.sha256("\n".join(sets).encode("utf-8")).hexdigest()}
    return resolved, {"settings_hash": body_hash(resolved), "layers": [*(record or {}).get("layers", []), layer]}


def check_values(body: dict[str, Any]) -> None:
    """Refuse a resolved body whose values contradict one another, before a run stores it.

    Parameters
    ----------
    body : dict
        The resolved settings body.

    Raises
    ------
    LayerError
        ``[difference] reference_psf = "precomputed"`` names no ``reference_psf_set``;
        ``[reference.generations] rule`` is none of its values, or is ``"doubling"`` with a
        ``before_mjd``, which also says which frames a reference takes, or without coverage
        selection, whose candidates and refusals it is stated in; its ``replay_step_days`` is no
        number of days, or is set without ``"doubling"``, whose order of work it replays;
        its ``history_needs_another_pass``, ``injected_at_second_pass`` or ``replay_areas`` is no boolean or
        ``[difference] reference_covered_fraction_min`` no fraction, or any is set without ``"doubling"``;
        ``replay_areas`` is set without a ``replay_step_days``.
    """
    rule = generations.rule_of(body)
    if rule not in generations.RULES:
        raise LayerError(f"[reference.generations] rule {rule!r} is not one of {', '.join(generations.RULES)}")
    step = body.get("reference", {}).get("generations", {}).get("replay_step_days", 0.0)
    if isinstance(step, bool) or not isinstance(step, (int, float)) or not 0 <= step < float("inf"):
        raise LayerError(f"[reference.generations] replay_step_days {step!r} is not a number of days, 0 or more")
    if step and rule != generations.DOUBLING:
        raise LayerError(f'[reference.generations] replay_step_days needs rule = "doubling", not {rule!r}')
    for key in ("history_needs_another_pass", "injected_at_second_pass", "replay_areas"):
        on = body.get("reference", {}).get("generations", {}).get(key, False)
        if not isinstance(on, bool):
            raise LayerError(f"[reference.generations] {key} {on!r} is not true or false")
        if on and rule != generations.DOUBLING:
            raise LayerError(f'[reference.generations] {key} needs rule = "doubling", not {rule!r}')
        if on and key == "replay_areas" and not step:
            raise LayerError("[reference.generations] replay_areas needs a replay_step_days above 0: it says how many"
                             " clocks a replay keeps")
    table = body.get("difference")
    floor = table.get("reference_covered_fraction_min", 0.0) if isinstance(table, dict) else 0.0
    if isinstance(floor, bool) or not isinstance(floor, (int, float)) or not 0 <= floor <= 1:
        raise LayerError(f"[difference] reference_covered_fraction_min {floor!r} is not a fraction, 0 to 1")
    if floor and rule != generations.DOUBLING:
        raise LayerError('[difference] reference_covered_fraction_min needs [reference.generations] rule = "doubling",'
                         f" not {rule!r}")
    if rule == generations.DOUBLING:
        selection = body["reference"].get("selection", {})
        if "before_mjd" in selection:
            raise LayerError('[reference.generations] rule = "doubling" and [reference.selection] before_mjd'
                             " both say which frames a reference takes: give one")
        if selection.get("selection_type") != "coverage":
            raise LayerError('[reference.generations] rule = "doubling" needs [reference.selection]'
                             ' selection_type = "coverage"')
    difference = body.get("difference")
    if not isinstance(difference, dict):
        return
    if difference.get("reference_psf") == "precomputed" and not difference.get("reference_psf_set"):
        raise LayerError('[difference] reference_psf = "precomputed" needs a reference_psf_set,'
                         " the name of an imported reference PSF set")


#: How :func:`differences` and ``rapidpipe run diff`` show a key one body lacks.
ABSENT = "(absent)"


def differences(left: dict[str, Any], right: dict[str, Any]) -> list[str]:
    """One line per key on which two settings bodies differ, ``dotted.key: left -> right``, sorted.

    A key is a dotted path to a value that is not a table (an empty table holds none); a list
    is one value. Each side is the value as JSON, or :data:`ABSENT` where that body lacks the
    key. Values are compared as their JSON, as :func:`body_hash` reads them, so 1, 1.0 and
    ``true`` differ.
    """
    def leaves(body: dict[str, Any], path: tuple[str, ...] = ()) -> dict[str, Any]:
        found: dict[str, Any] = {}
        for key, value in body.items():
            if isinstance(value, dict):
                found.update(leaves(value, (*path, key)))
            else:
                found[".".join((*path, key))] = value
        return found

    def shown(values: dict[str, Any], key: str) -> str:
        return json.dumps(values[key], ensure_ascii=False, sort_keys=True) if key in values else ABSENT

    a, b = leaves(left), leaves(right)
    lines = []
    for key in sorted(a.keys() | b.keys()):
        before, after = shown(a, key), shown(b, key)
        if before != after:
            lines.append(f"{key}: {before} -> {after}")
    return lines
