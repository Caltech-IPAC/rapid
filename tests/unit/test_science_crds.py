"""``rapidpipe.science.crds``: the supply job's copy of a CRDS context into the reference store.

The server is replaced (``crds._open``) by one that serves mapping files
in CRDS's own format, the files' sizes and checksums, and the files, and
keeps every request. Contracts: a reference mapping's files are read with
what each applies to and from when, a match with no file left out; a first
run copies every ePSF, area, distortion and photometric reference the context names,
each under its kind, and writes the area index last, every detector's maps
with their dates; it asks the server for the context once, each mapping
once and the files' descriptions once, and never per detector; a second
run over the full store downloads nothing and writes no index; when the
selection changes, only the new file is downloaded and a new index is
written beside the old one, which stays; a file that is not the one CRDS
describes is not stored; a name already in the store with other bytes is
an error and is not replaced; a run that would download more than its
limit copies nothing.
"""

from __future__ import annotations

import hashlib
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from rapidpipe.foundation.prefix import get
from rapidpipe.science import crds, references
from rapidpipe.science.catalogs.store import Store

SERVER = "https://crds.example"

PMAP = "header = {\n    'mapping' : 'PIPELINE',\n    'name' : 'roman_0077.pmap',\n}\n\n" \
       "selector = {\n    'WFI' : 'roman_wfi_0075.imap',\n}\n"
IMAP = "header = {\n    'mapping' : 'INSTRUMENT',\n}\n\nselector = {\n" \
       "    'AREA' : 'roman_wfi_area_0006.rmap',\n    'DARK' : 'roman_wfi_dark_0012.rmap',\n" \
       "    'DISTORTION' : 'roman_wfi_distortion_0006.rmap',\n    'EPSF' : 'roman_wfi_epsf_0004.rmap',\n" \
       "    'PHOTOM' : 'roman_wfi_photom_0007.rmap',\n}\n"


def rmap(kind: str, parkey: str, selector: str) -> str:
    """A reference mapping in CRDS's format."""
    return (f"header = {{\n    'classes' : ('Match', 'UseAfter'),\n    'filekind' : '{kind}',\n"
            f"    'parkey' : ({parkey}, ('ROMAN.META.EXPOSURE.START_TIME',)),\n}}\n\n"
            f"selector = Match({{\n{selector}}})\n")


DETECTOR = "('ROMAN.META.INSTRUMENT.DETECTOR',)"
DETECTOR_ELEMENT = "('ROMAN.META.INSTRUMENT.DETECTOR', 'ROMAN.META.INSTRUMENT.OPTICAL_ELEMENT')"
AREA = rmap("area", DETECTOR, """\
    'WFI01' : UseAfter({
        '2020-01-01 00:00:00' : 'roman_wfi_area_0009.asdf',
        '2026-10-13 02:22:00' : 'roman_wfi_area_0088.asdf',
    }),
    'WFI02' : UseAfter({
        '2020-01-01 00:00:00' : 'roman_wfi_area_0017.asdf',
    }),
""")
AREA_LATER = AREA.replace("""        '2020-01-01 00:00:00' : 'roman_wfi_area_0017.asdf',
""", """        '2020-01-01 00:00:00' : 'roman_wfi_area_0017.asdf',
        '2027-03-01 00:00:00' : 'roman_wfi_area_0101.asdf',
""")
DISTORTION = rmap("DISTORTION", DETECTOR_ELEMENT, """\
    ('WFI01', 'DARK|F062|F146') : UseAfter({
        '2020-01-01 00:00:00' : 'roman_wfi_distortion_0014.asdf',
    }),
""")
EPSF = rmap("epsf", DETECTOR_ELEMENT, """\
    ('N/A', 'F062') : UseAfter({
        '2020-01-01 00:00:00' : 'roman_wfi_epsf_0044.asdf',
    }),
    ('WFI01', 'F146') : UseAfter({
        '2020-01-01 00:00:00' : 'roman_wfi_epsf_0098.asdf',
        '2000-01-01 00:00:00' : 'N/A',
    }),
    'N/A' : 'N/A',
""")
PHOTOM = rmap("photom", DETECTOR, """\
    'WFI01' : UseAfter({
        '2020-01-01 00:00:00' : 'roman_wfi_photom_0041.asdf',
        '2026-10-13 02:22:00' : 'roman_wfi_photom_0067.asdf',
    }),
""")
NAMED = {"area": ["roman_wfi_area_0009.asdf", "roman_wfi_area_0017.asdf", "roman_wfi_area_0088.asdf"],
         "distortion": ["roman_wfi_distortion_0014.asdf"],
         "epsf": ["roman_wfi_epsf_0044.asdf", "roman_wfi_epsf_0098.asdf"],
         "photom": ["roman_wfi_photom_0041.asdf", "roman_wfi_photom_0067.asdf"]}


def content(name: str) -> bytes:
    return f"the bytes of {name}".encode()


class Server:
    """A CRDS server in memory: its mapping files, and each reference's bytes by name."""

    def __init__(self):
        self.mappings = {"roman_0077.pmap": PMAP, "roman_wfi_0075.imap": IMAP,
                         "roman_wfi_area_0006.rmap": AREA, "roman_wfi_distortion_0006.rmap": DISTORTION,
                         "roman_wfi_epsf_0004.rmap": EPSF, "roman_wfi_photom_0007.rmap": PHOTOM}
        self.served: dict[str, bytes] = {}          # a name here is served with these bytes, not its own
        self.requests: list[str] = []

    def open(self, request, timeout):
        url = request.full_url
        assert url.startswith(SERVER + "/") and request.get_header("User-agent") == crds.USER_AGENT
        if request.data is not None:
            body = json.loads(request.data)
            self.requests.append(body["method"])
            if body["method"] == "get_default_context":
                assert body["params"] == ["roman", "operational"]
                return io.BytesIO(json.dumps({"result": "roman_0077.pmap", "error": None}).encode())
            assert body["method"] == "get_file_info_map" and body["params"][0] == "roman"
            info = {name: {"size": str(len(content(name))), "sha1sum": hashlib.sha1(content(name)).hexdigest()}
                    for name in body["params"][1]}
            return io.BytesIO(json.dumps({"result": info, "error": None}).encode())
        kind, name = url.removeprefix(SERVER + "/unchecked_get/").split("/roman/")
        self.requests.append(f"{kind}/{name}")
        if kind == "mappings":
            return io.BytesIO(self.mappings[name].encode())
        return io.BytesIO(self.served.get(name, content(name)))

    def downloads(self) -> list[str]:
        return [r.removeprefix("references/") for r in self.requests if r.startswith("references/")]


@pytest.fixture()
def server(monkeypatch):
    served = Server()
    monkeypatch.setattr(crds, "_open", served.open)
    clock = iter(datetime(2027, 1, 1, 14, 20, tzinfo=timezone.utc) + timedelta(days=n) for n in range(100))

    class Clock:
        @staticmethod
        def now(tz):
            return next(clock)

    monkeypatch.setattr(crds, "datetime", Clock)     # each run a day after the last, as the daily job
    return served


def stored(dest: Path) -> dict[str, list[str]]:
    """The store's file names per kind, the local store's checksum sidecars left out."""
    return {kind: [n for n in references.names((dest / kind).as_uri()) if not n.endswith(".md5")]
            for kind in references.KINDS}


def test_a_reference_mappings_files_are_read_with_what_each_applies_to_and_from_when():
    found = crds.entries(*crds.parse_mapping(EPSF))
    assert found == [
        {"match": {"DETECTOR": "N/A", "OPTICAL_ELEMENT": "F062"}, "useafter": "2020-01-01T00:00:00",
         "name": "roman_wfi_epsf_0044.asdf"},
        {"match": {"DETECTOR": "WFI01", "OPTICAL_ELEMENT": "F146"}, "useafter": "2020-01-01T00:00:00",
         "name": "roman_wfi_epsf_0098.asdf"}]


def test_text_that_is_not_a_mapping_is_an_error_and_is_never_run():
    with pytest.raises(crds.CRDSError, match="not a CRDS mapping"):
        crds.parse_mapping("header = {}\nselector = __import__('os').getcwd()\n")


def test_a_first_run_copies_every_named_reference_under_its_kind_and_writes_the_area_index_last(tmp_path, server):
    record = crds.sync(str(tmp_path), server=SERVER)
    held = stored(tmp_path)
    index_name = record["index"]
    assert held == {"epsf": NAMED["epsf"], "area": [index_name, *NAMED["area"]], "distortion": NAMED["distortion"],
                    "photom": NAMED["photom"]}
    assert all((tmp_path / kind / name).read_bytes() == content(name) for kind in NAMED for name in NAMED[kind])
    assert record["context"] == "roman_0077.pmap" and record["index_written"]
    assert {kind: (r["named"], r["present"], r["copied"]) for kind, r in record["kinds"].items()} == {
        "epsf": (2, 0, 2), "area": (3, 0, 3), "distortion": (1, 0, 1), "photom": (2, 0, 2)}
    assert record["kinds"]["area"]["copied_bytes"] == sum(len(content(n)) for n in NAMED["area"])
    index, name = references.area_index((tmp_path / "area").as_uri(), get)
    assert name == index_name == "index-20270101T142000Z-" + index_name[23:] and len(index_name) == 40
    assert index["maps"] == [
        {"detector": "WFI01", "useafter": "2020-01-01T00:00:00", "name": "roman_wfi_area_0009.asdf"},
        {"detector": "WFI01", "useafter": "2026-10-13T02:22:00", "name": "roman_wfi_area_0088.asdf"},
        {"detector": "WFI02", "useafter": "2020-01-01T00:00:00", "name": "roman_wfi_area_0017.asdf"}]
    # one request for the context, one per mapping, one for the files' descriptions, one per file
    assert server.requests == [
        "get_default_context", "mappings/roman_0077.pmap", "mappings/roman_wfi_0075.imap",
        "mappings/roman_wfi_epsf_0004.rmap", "mappings/roman_wfi_area_0006.rmap",
        "mappings/roman_wfi_distortion_0006.rmap", "mappings/roman_wfi_photom_0007.rmap", "get_file_info_map",
        *(f"references/{name}" for kind in references.KINDS for name in NAMED[kind])]


def test_a_second_run_over_a_full_store_downloads_nothing_and_writes_no_index(tmp_path, server):
    first = crds.sync(str(tmp_path), server=SERVER)
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    server.requests.clear()
    second = crds.sync(str(tmp_path), server=SERVER)
    assert server.downloads() == []
    assert {kind: (r["named"], r["present"], r["copied"]) for kind, r in second["kinds"].items()} == {
        "epsf": (2, 2, 0), "area": (3, 3, 0), "distortion": (1, 1, 0), "photom": (2, 2, 0)}
    assert (second["index"], second["index_written"]) == (first["index"], False)
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == before


def test_a_store_kept_before_photom_gains_only_the_photom_files_and_keeps_its_index(tmp_path, server):
    first = crds.sync(str(tmp_path), server=SERVER)
    for path in (tmp_path / "photom").iterdir():
        path.unlink()                               # the store as it was before photom was a kind
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    server.requests.clear()
    second = crds.sync(str(tmp_path), server=SERVER)
    assert server.downloads() == NAMED["photom"] and stored(tmp_path)["photom"] == NAMED["photom"]
    assert (second["index"], second["index_written"]) == (first["index"], False)
    assert {path: path.read_bytes() for path in before} == before


def test_a_changed_selection_downloads_only_the_new_file_and_writes_a_new_index_beside_the_old(tmp_path, server):
    first = crds.sync(str(tmp_path), server=SERVER)
    old_index = (tmp_path / "area" / first["index"]).read_bytes()
    server.mappings["roman_wfi_area_0006.rmap"] = AREA_LATER
    server.requests.clear()
    second = crds.sync(str(tmp_path), server=SERVER)
    assert server.downloads() == ["roman_wfi_area_0101.asdf"]
    assert second["index_written"] and second["index"] > first["index"]
    assert (tmp_path / "area" / first["index"]).read_bytes() == old_index
    index, name = references.area_index((tmp_path / "area").as_uri(), get)
    assert name == second["index"]
    assert references.area_map_at(index, "WFI02", "2027-02-28T23:59:59") == "roman_wfi_area_0017.asdf"
    assert references.area_map_at(index, "WFI02", "2027-03-01T00:00:00") == "roman_wfi_area_0101.asdf"


def test_a_file_that_is_not_the_one_crds_describes_is_not_stored(tmp_path, server):
    server.served["roman_wfi_epsf_0044.asdf"] = b"cut short"
    with pytest.raises(crds.CRDSError, match="roman_wfi_epsf_0044.asdf: fetched 9 bytes"):
        crds.sync(str(tmp_path), server=SERVER)
    assert stored(tmp_path) == {"epsf": [], "area": [], "distortion": [], "photom": []}


def test_a_name_already_in_the_store_with_other_bytes_is_an_error_and_is_not_replaced(tmp_path):
    store = Store(str(tmp_path))
    store.put_bytes("epsf/roman_wfi_epsf_0044.asdf", b"what the store holds")
    crds._create(store, "epsf/roman_wfi_epsf_0044.asdf", b"what the store holds")     # the same bytes: left
    with pytest.raises(crds.CRDSError, match="other bytes"):
        crds._create(store, "epsf/roman_wfi_epsf_0044.asdf", b"what CRDS serves now")
    assert (tmp_path / "epsf" / "roman_wfi_epsf_0044.asdf").read_bytes() == b"what the store holds"


def test_a_run_that_would_download_more_than_its_limit_copies_nothing(tmp_path, server):
    with pytest.raises(crds.CRDSError, match="over the limit of 10; nothing copied"):
        crds.sync(str(tmp_path), server=SERVER, max_bytes=10)
    assert server.downloads() == [] and stored(tmp_path) == {"epsf": [], "area": [], "distortion": [], "photom": []}


def test_the_command_line_runs_the_copy_and_prints_its_record(tmp_path, server, capsys):
    from rapidpipe.science.catalogs import store

    assert store.main(["sync-crds", "--dest", str(tmp_path), "--server", SERVER]) == 0
    assert json.loads(capsys.readouterr().out)["kinds"]["epsf"]["copied"] == 2
