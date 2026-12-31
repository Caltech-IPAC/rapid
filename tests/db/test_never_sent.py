"""Nothing of an injected dataset is sent to any topic, and no dataset holds injected pixels without its mark.

At the send boundary, on ``tests.db.test_send_once``'s rows and producer, sending switched on and a topic named
everywhere one can be. Contracts: for a run whose dataset carries a catalogue version, a label's injected side and
one made by hand alike, the packet job's own send, the sweep and the copy, by the function and by the command, send
nothing, record nothing and say the dataset is injected, whatever the label's row or the settings say; the same
run's sets go out once the mark is not there, so the mark alone refuses; and an intake whose file's mark is not its
dataset's is a failed job naming both.
"""

from __future__ import annotations

import contextlib
import json

import pytest

from rapidpipe.cli import main as cli
from rapidpipe.exitcodes import CommandExit, ExitCode
from rapidpipe.foundation import create_dataset, create_job, create_run, loop, publish_kafka
from rapidpipe.foundation.local import run_job
from rapidpipe.stages import intake
from tests.db.test_send_once import Producer, Sets, sets  # noqa: F401 (sets: a fixture)
from tests.unit.test_injection_mark import VERSION, marked_source
from tests.unit.test_intake import SETTINGS, STEM, source  # noqa: F401 (source: a fixture)

SENDING = {"kafka": {"send": True}}


def by_hand(sets: Sets) -> tuple[str, int]:  # noqa: F811
    """A dataset marked by ``dataset create``, with a run of its own and no label."""
    create_dataset(sets.conn, "by-hand", "injected copies", injected=VERSION)
    return "by-hand", sets.run("by-hand", settings=SENDING)


def of_a_label(sets: Sets) -> tuple[str, int]:  # noqa: F811
    """The injected side of the current label, whose own topic is ``T``."""
    sets.run("v1", "v1", "current", "T", settings=SENDING)
    create_dataset(sets.conn, "v1+injected", "injected copies", injected=VERSION, side=True)
    run = sets.run("v1+injected", settings=SENDING)
    sets.sql("UPDATE processing_versions SET injected = %s, injected_run = %s WHERE label = 'v1'", (VERSION, run))
    return "v1+injected", run


def a_labels_own_run(sets: Sets) -> tuple[str, int]:  # noqa: F811
    """A marked dataset whose run is a current label's own, with a topic: the label's row does not matter."""
    create_dataset(sets.conn, "odd", "injected copies", injected=VERSION)
    return "odd", sets.run("odd", "odd", "current", "T", settings=SENDING)


@pytest.fixture()
def command(sets, monkeypatch, capsys):  # noqa: F811
    """``rapidpipe publish ...`` on a cluster that is ``producer``: its exit code and what it said."""
    def run(producer: Producer, *argv: str) -> tuple[int, str]:
        monkeypatch.setattr(publish_kafka, "producer", lambda servers, size: producer)
        for name, value in zip(publish_kafka.ENVIRONMENT.values(), ("b:9098", "scratch", "4194304")):
            monkeypatch.setenv(name, value)
        capsys.readouterr()
        code = cli.main(["publish", *argv])
        said = capsys.readouterr()
        return code, said.out + said.err
    return run


@pytest.mark.parametrize("made", [by_hand, of_a_label, a_labels_own_run])
def test_no_way_of_sending_sends_a_set_of_an_injected_dataset(sets, monkeypatch, command, made):  # noqa: F811
    dataset, run = made(sets)
    job, producer = sets.packet_set(run, "x"), Producer()
    why = f"{dataset}, is injected (catalogue version {VERSION})"

    assert why in sets.last_act(job, producer, monkeypatch)["silent"]
    for sender in ("job", "sweep", "copy"):
        assert why in publish_kafka.deliver(sets.conn, job, producer, "named", sender=sender)["silent"]
    swept = sets.sweep(run, producer, "named")
    assert why in swept["silent"] and swept["sets"] == []
    with pytest.raises(publish_kafka.PublishError) as refused:
        sets.copy(dataset, producer, "named")
    assert why in str(refused.value)

    code, said = command(producer, "--run", str(run))
    assert code == ExitCode.SUCCESS and why in json.loads(said)["silent"]
    code, said = command(producer, "--dataset", dataset, "--topic", "named")
    assert code != ExitCode.SUCCESS and why in said
    assert producer.sent == [] and sets.record() == [] and sets.stamped() == set()


def test_the_mark_alone_refuses_a_run_whose_dataset_carries_none_sends_as_before(sets, command):  # noqa: F811
    dataset, run = by_hand(sets)
    job, producer = sets.packet_set(run, "x"), Producer()
    sets.sql("UPDATE datasets SET injected = NULL WHERE name = %s", (dataset,))
    assert command(producer, "--run", str(run))[0] == ExitCode.SUCCESS
    assert command(producer, "--dataset", dataset, "--topic", "named")[0] == ExitCode.SUCCESS
    assert producer.sets("scratch") == [job] and producer.sets("named") == [job]


@pytest.mark.parametrize("copied, mark, file_is, dataset_is", [
    (True, None, "an injected copy of catalogue version 1", "not marked injected"),
    (True, "2", "an injected copy of catalogue version 1", "marked injected, catalogue version 2"),
    (False, "1", "a delivered file", "marked injected, catalogue version 1")],
    ids=["a copy in an unmarked dataset", "a copy of another version", "a delivered file in a marked dataset"])
def test_an_intake_whose_files_mark_is_not_its_datasets_is_a_failed_job_naming_both(
        connect, tmp_path, source, copied, mark, file_is, dataset_is):  # noqa: F811
    conn = connect()
    root = marked_source(source, tmp_path / "copy") if copied else source
    create_dataset(conn, "D", "a test", injected=mark)
    settings = {**SETTINGS, "intake": {**SETTINGS["intake"], "source_root": root.as_uri() + "/"}}
    run = create_run(conn, "t", "t", "r", settings, "S", "D")
    name = loop.stem_ids(STEM)["name"]
    job = create_job(conn, run, "intake", {"dataset": "D", "file": STEM, "expid": loop.exposure_ids(conn, "D", [name])[name]})
    conn.commit()
    with pytest.raises(CommandExit):
        run_job(lambda: contextlib.nullcontext(conn), job, (tmp_path / "outputs").as_uri(), intake.run)
    with conn.cursor() as cur:
        cur.execute("SELECT state, exit_code, refusal FROM jobs WHERE id = %s", (job,))
        state, code, refusal = cur.fetchone()
        cur.execute("SELECT count(*) FROM l2files")
        assert cur.fetchone() == (0,)
    conn.commit()
    assert (state, code) == ("failed", ExitCode.INPUT_REJECTED)
    assert file_is in refusal and f"dataset D is {dataset_is}" in refusal
