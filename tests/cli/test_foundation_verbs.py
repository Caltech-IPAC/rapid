"""The foundation verbs: each one's exit code and output on one success
and one refusal, against the foundation database (``database/schema.sql``);
``exposure id``, the id a dataset holds for an exposure's name, the same
id again and another name's another; ``dataset create`` and ``dataset list``,
and ``run create`` refusing a dataset not registered.

Each verb is run in-process through ``rapidpipe.cli.main.main``, which
connects from the ``PG*`` environment like any invocation; a refusal is a
non-zero exit per ``rapidpipe.exitcodes`` with the reason on stderr.
"""

from __future__ import annotations

import json

import pytest

from rapidpipe.cli.main import main
from rapidpipe.exitcodes import ExitCode
from rapidpipe.foundation.publish import NOT_LIVE
from tests.db.foundation_helpers import (
    DATASET, FIELD_KEY, SURVEY, new_job, new_run, open_bindings, register_datasets,
)

WHO_WHY = ["--who", "tester", "--why", "verb test"]


@pytest.fixture()
def conn(connect):
    """A connection, with the module's dataset registered as ``run create`` requires."""
    connection = connect()
    register_datasets(connection, DATASET)
    return connection


def _run(capsys, *argv):
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def _group_file(tmp_path, items):
    path = tmp_path / "group.json"
    path.write_text(json.dumps(items))
    return str(path)


def test_run_create_prints_the_new_runs_id(capsys, conn, tmp_path):
    settings = tmp_path / "settings.toml"
    settings.write_text("[associate]\nradius = 1.0\n")
    code, out, err = _run(capsys, "run", "create", *WHO_WHY, "--revision", "abc123",
                          "--settings", str(settings), "--survey", SURVEY, "--dataset", DATASET)
    assert (code, err) == (ExitCode.SUCCESS, "")
    with conn.cursor() as cur:
        cur.execute("SELECT who, revision, settings, survey, dataset FROM runs WHERE id = %s",
                    (int(out),))
        assert cur.fetchone() == ("tester", "abc123", {"associate": {"radius": 1.0}}, SURVEY, DATASET)


def test_run_create_refuses_a_dataset_not_registered_naming_the_registered_and_records_nothing(
        capsys, conn, tmp_path):
    settings = tmp_path / "settings.toml"
    settings.write_text("[associate]\nradius = 1.0\n")
    code, out, err = _run(capsys, "run", "create", *WHO_WHY, "--revision", "abc123",
                          "--settings", str(settings), "--survey", SURVEY, "--dataset", "flihgt")
    assert (code, out) == (ExitCode.USAGE, "")
    assert err == ("rapidpipe run create: dataset 'flihgt' is not registered (rapidpipe dataset create);"
                   f" the registered datasets: {DATASET}, flight\n")
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM runs")
        assert cur.fetchone() == (0,)


def test_dataset_create_registers_a_name_once_and_dataset_list_prints_them(capsys, conn):
    code, out, err = _run(capsys, "dataset", "create", "--name", "flight-trial-1",
                          "--description", "a trial on flight data")
    assert (code, out, err) == (ExitCode.SUCCESS, "flight-trial-1\n", "")
    code, out, err = _run(capsys, "dataset", "create", "--name", "flight-trial-1",
                          "--description", "again")
    assert (code, out) == (ExitCode.FAILURE, "")
    assert "'flight-trial-1' is already registered" in err
    code, out, err = _run(capsys, "dataset", "list")
    assert (code, err) == (ExitCode.SUCCESS, "")
    listed = json.loads(out)
    assert [(d["name"], d["description"]) for d in listed] == [
        (DATASET, "a test dataset"), ("flight", "Flight, every program; the first, program 1049"),
        ("flight-trial-1", "a trial on flight data")]
    assert set(listed[0]) == {"name", "description", "created", "injected"}


def test_dataset_create_marks_a_dataset_of_injected_copies_and_refuses_a_version_there_is_no_catalogue_of(capsys, conn):
    create = ["dataset", "create", "--description", "injected copies", "--name"]
    assert _run(capsys, *create, "by-hand", "--injected", "1")[0] == ExitCode.SUCCESS       # a version kept as a record
    code, out, err = _run(capsys, *create, "mistyped", "--injected", "l")
    assert (code, out) == (ExitCode.USAGE, "") and "there is no catalogue version 'l'" in err
    code, out, err = _run(capsys, *create, "v9+injected", "--injected", "2")
    assert (code, out) == (ExitCode.FAILURE, "") and "injected side" in err
    listed = {d["name"]: d["injected"] for d in json.loads(_run(capsys, "dataset", "list")[1])}
    assert listed == {DATASET: None, "flight": None, "by-hand": "1"}


def test_run_create_stores_the_resolved_body_and_its_layers(capsys, conn, tmp_path):
    base = tmp_path / "base.toml"
    base.write_text("[associate]\nradius = 1.0\nmode = 'a'\n")
    overlay = tmp_path / "ds.toml"
    overlay.write_text("[associate]\nmode = 'b'\n")
    code, out, err = _run(capsys, "run", "create", *WHO_WHY, "--revision", "abc123",
                          "--settings", str(base), "--overlay", str(overlay),
                          "--set", "associate.radius=2.5", "--survey", SURVEY, "--dataset", DATASET)
    assert (code, err) == (ExitCode.SUCCESS, "")
    code, shown, err = _run(capsys, "run", "show", out.strip())
    shown = json.loads(shown)
    assert shown["settings"] == {"associate": {"radius": 2.5, "mode": "b"}}
    assert [layer["layer"] for layer in shown["layers"]["layers"]] == ["base", "overlay", "set"]
    assert shown["layers"]["settings_hash"].startswith("sha256:")


def test_run_create_refuses_an_overlay_key_the_base_lacks(capsys, conn, tmp_path):
    base = tmp_path / "base.toml"
    base.write_text("[associate]\nradius = 1.0\n")
    overlay = tmp_path / "ds.toml"
    overlay.write_text("[associate]\nradius_arcsec = 2.0\n")
    code, out, err = _run(capsys, "run", "create", *WHO_WHY, "--revision", "abc123",
                          "--settings", str(base), "--overlay", str(overlay),
                          "--survey", SURVEY, "--dataset", DATASET)
    assert (code, out) == (ExitCode.USAGE, "")
    assert "associate.radius_arcsec" in err
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM runs")
        assert cur.fetchone() == (0,)


def test_run_create_refuses_an_unreadable_settings_file(capsys, conn, tmp_path):
    code, out, err = _run(capsys, "run", "create", *WHO_WHY, "--revision", "abc123",
                          "--settings", str(tmp_path / "absent.toml"),
                          "--survey", SURVEY, "--dataset", DATASET)
    assert (code, out) == (ExitCode.USAGE, "")
    assert "absent.toml" in err
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM runs")
        assert cur.fetchone() == (0,)


def test_run_show_prints_the_run_with_its_live_binding_and_jobs(capsys, conn):
    run = new_run(conn, live=True)
    job = new_job(conn, run)
    code, out, err = _run(capsys, "run", "show", str(run))
    assert (code, err) == (ExitCode.SUCCESS, "")
    shown = json.loads(out)
    assert (shown["id"], shown["survey"], shown["live"] is not None) == (run, SURVEY, True)
    assert [j["id"] for j in shown["jobs"]] == [job]


def test_run_show_refuses_a_run_that_does_not_exist(capsys, conn):
    code, out, err = _run(capsys, "run", "show", "999999")
    assert (code, out) == (ExitCode.USAGE, "")
    assert "run 999999 does not exist" in err


def test_run_account_exits_0_on_a_run_with_nothing_to_report_2_while_a_job_is_pending_and_64_on_no_run(
        capsys, conn):
    run = new_run(conn, live=True)
    code, out, err = _run(capsys, "run", "account", "--run", str(run))
    assert (code, err) == (ExitCode.SUCCESS, "")
    assert (json.loads(out)["attention"], json.loads(out)["outstanding"]) == ([], [])
    new_job(conn, run)                                          # recorded, launched, not ended
    code, out, err = _run(capsys, "run", "account", "--run", str(run))
    assert code == ExitCode.INCOMPLETE and json.loads(out)["outstanding"] == ["1 jobs are launched or running"]
    code, out, err = _run(capsys, "run", "account", "--run", "999999")
    assert (code, out) == (ExitCode.USAGE, "") and "run 999999 does not exist" in err


def test_job_wait_fails_on_a_binding_refused_under_a_live_run_and_not_on_one_unbound_as_its_run_is_not_live(
        capsys, conn, monkeypatch):
    monkeypatch.setattr("rapidpipe.launch.batch_client", lambda: None)
    runs = {"live": new_run(conn, live=True), "not live": new_run(conn)}
    jobs = {name: new_job(conn, run) for name, run in runs.items()}
    with conn.cursor() as cur:
        for name, run in runs.items():
            cur.execute("UPDATE jobs SET state = 'published', published_attempt = 1, manifest = '{}', ended = now(),"
                        " refusal = %s WHERE id = %s", (NOT_LIVE.format(run=run), jobs[name]))
    conn.commit()
    code, out, err = _run(capsys, "job", "wait", "--job", str(jobs["not live"]))
    assert (code, err) == (ExitCode.SUCCESS, "")
    code, out, err = _run(capsys, "job", "wait", "--job", str(jobs["not live"]), str(jobs["live"]))
    assert code == ExitCode.FAILURE and f"job {jobs['live']} published, binding refused" in err
    assert f"job {jobs['not live']} " not in err


def test_job_show_prints_the_job_with_its_inputs(capsys, conn):
    run = new_run(conn)
    job = new_job(conn, run, expects=[{"product": "objects", "key": FIELD_KEY, "binding": None}])
    code, out, err = _run(capsys, "job", "show", str(job))
    assert (code, err) == (ExitCode.SUCCESS, "")
    shown = json.loads(out)
    assert (shown["id"], shown["run"], shown["state"]) == (job, run, "launched")
    assert [(i["kind"], i["product"]) for i in shown["inputs"]] == [("expects", "objects")]


def test_job_show_refuses_a_job_that_does_not_exist(capsys, conn):
    code, out, err = _run(capsys, "job", "show", "999999")
    assert (code, out) == (ExitCode.USAGE, "")
    assert "job 999999 does not exist" in err


def test_official_change_applies_the_group_and_prints_its_id(capsys, conn, tmp_path):
    job = new_job(conn, new_run(conn))
    group = _group_file(tmp_path, [{"open": {"product": "objects", "key": FIELD_KEY, "job": job}}])
    code, out, err = _run(capsys, "official", "change", "--group", group, *WHO_WHY)
    assert (code, err) == (ExitCode.SUCCESS, "")
    with conn.cursor() as cur:
        cur.execute("SELECT job, opened_by, opened_why FROM official WHERE opened_group = %s",
                    (int(out),))
        assert cur.fetchall() == [(job, "tester", "verb test")]


def test_official_change_refuses_a_closed_binding_naming_it(capsys, conn, tmp_path):
    job = new_job(conn, new_run(conn))
    opened = _group_file(tmp_path, [{"open": {"product": "objects", "key": FIELD_KEY, "job": job}}])
    assert _run(capsys, "official", "change", "--group", opened, *WHO_WHY)[0] == ExitCode.SUCCESS
    (binding, *_), = open_bindings(conn)
    close = _group_file(tmp_path, [{"close": binding}])
    assert _run(capsys, "official", "change", "--group", close, *WHO_WHY)[0] == ExitCode.SUCCESS
    code, out, err = _run(capsys, "official", "change", "--group", close, *WHO_WHY)
    assert (code, out) == (ExitCode.FAILURE, "")
    assert f"refused: binding {binding} is no longer open" in err


def test_official_undo_reverses_a_group_and_prints_the_new_groups_id(capsys, conn, tmp_path):
    job = new_job(conn, new_run(conn))
    group = _group_file(tmp_path, [{"open": {"product": "objects", "key": FIELD_KEY, "job": job}}])
    _, opened, _ = _run(capsys, "official", "change", "--group", group, *WHO_WHY)
    code, out, err = _run(capsys, "official", "undo", opened.strip(), *WHO_WHY)
    assert (code, err) == (ExitCode.SUCCESS, "")
    assert int(out) != int(opened)
    assert open_bindings(conn) == []


def test_official_undo_refuses_when_a_binding_has_since_moved(capsys, conn, tmp_path):
    run = new_run(conn)
    first, second = new_job(conn, run), new_job(conn, run)
    group = _group_file(tmp_path, [{"open": {"product": "objects", "key": FIELD_KEY, "job": first}}])
    _, opened, _ = _run(capsys, "official", "change", "--group", group, *WHO_WHY)
    (binding, *_), = open_bindings(conn)
    moved = _group_file(tmp_path, [{"close": binding,
                                    "open": {"product": "objects", "key": FIELD_KEY, "job": second}}])
    code, later, _ = _run(capsys, "official", "change", "--group", moved, *WHO_WHY)
    assert code == ExitCode.SUCCESS
    code, out, err = _run(capsys, "official", "undo", opened.strip(), *WHO_WHY)
    assert (code, out) == (ExitCode.FAILURE, "")
    assert f"refused: binding {binding} is no longer open" in err
    assert f"change group {later.strip()} closed it" in err and f"undo group {later.strip()} first" in err


class _Batch:
    def __init__(self):
        self.submitted = []

    def submit_job(self, **request):
        self.submitted.append(request)
        return {"jobId": "batch-1"}


def test_job_submit_records_the_job_and_submits_job_run_for_it(capsys, conn, monkeypatch):
    from rapidpipe import launch
    from rapidpipe.cli import main as cli

    batch = _Batch()
    monkeypatch.setattr(launch, "batch_client", lambda: batch)
    monkeypatch.setattr(cli, "_stage_run", lambda stage: None)
    monkeypatch.setenv("RAPIDPIPE_BATCH_JOB_QUEUE", "queue")
    monkeypatch.setenv("RAPIDPIPE_OUTPUTS_ROOT", "s3://products/foundation")
    run = new_run(conn, live=True)
    code, out, err = _run(capsys, "job", "submit", "--run", str(run), "--stage", "difference",
                          "--scope", "{}", "--job-definition", "rapid-pipeline:30")
    assert (code, err) == (ExitCode.SUCCESS, "")
    printed = json.loads(out)
    assert printed["batch_job"] == "batch-1"
    assert batch.submitted[0]["containerOverrides"]["command"] == ["job", "run", "--job",
                                                                    str(printed["job"])]
    with conn.cursor() as cur:
        cur.execute("SELECT run, stage, state, batch_job_id FROM jobs WHERE id = %s", (printed["job"],))
        assert cur.fetchone() == (run, "difference", "launched", "batch-1")


def test_loop_dry_run_plans_a_pass_from_the_database_and_records_nothing(capsys, conn, monkeypatch, tmp_path):
    from rapidpipe.cli import main as cli
    from tests.unit.test_loop import Pages, stem

    settings = tmp_path / "settings.toml"
    settings.write_text('[intake]\nsource_root = "s3://bucket/l2/"\n[reference.selection]\nmin_frames = 2\n'
                        '[packet]\ngaia_match = false\n')
    code, out, err = _run(capsys, "run", "create", *WHO_WHY, "--revision", "abc123",
                          "--settings", str(settings), "--survey", SURVEY, "--dataset", DATASET)
    assert (code, err) == (ExitCode.SUCCESS, "")
    run = out.strip()
    monkeypatch.setattr(cli.storage, "s3_client", lambda unsigned=False: Pages([stem(1, 1, 1) + "_cal.asdf"]))
    monkeypatch.setattr(cli.launch, "batch_client", lambda: pytest.fail("Batch asked"))
    code, out, err = _run(capsys, "loop", "--run", run, "--dry-run")
    assert (code, err) == (ExitCode.SUCCESS, "")
    plan = json.loads(out)
    assert [s["stage"] for s in plan["submissions"]] == ["psf"]        # no official PSF yet: that first
    assert plan["submissions"][0]["scope"] == {"dataset": DATASET, "file": stem(1, 1, 1)}
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM jobs WHERE run = %s", (int(run),))
        assert cur.fetchone()[0] == 0


def test_a_dry_run_over_an_exposure_never_seen_assigns_no_id_records_no_job_and_prints_its_plan(
        capsys, conn, monkeypatch, tmp_path):
    """The dry run's contract with the serial id: the pass would assign the exposure its id before it
    plans; the dry run assigns none, records nothing, asks Batch nothing, and still prints the intake
    the pass would submit, its ``expid`` null and the exposure named under ``unassigned``; an
    exposure the dataset already holds is planned with its id."""
    from rapidpipe.cli import main as cli
    from rapidpipe.foundation import change, create_job, loop, publish
    from tests.db.foundation_helpers import write_attempt
    from tests.unit.test_loop import Pages, stem

    settings = tmp_path / "settings.toml"
    settings.write_text('[intake]\nsource_root = "s3://bucket/l2/"\n[reference.selection]\nmin_frames = 2\n'
                        '[packet]\ngaia_match = false\n')
    code, out, err = _run(capsys, "run", "create", *WHO_WHY, "--revision", "abc123",
                          "--settings", str(settings), "--survey", SURVEY, "--dataset", DATASET)
    assert (code, err) == (ExitCode.SUCCESS, "")
    run = int(out.strip())
    change(conn, [{"open": {"survey": SURVEY, "dataset": DATASET, "run": run}}], "tester", "live")
    psf_key = {"dataset": DATASET, "fid": 8, "sca": 8, "kind": "science"}      # F146 (the table's W146), SCA 8
    psf = create_job(conn, run, "import", {}, expects=[{"product": "psfs", "key": psf_key, "binding": None}])
    publish(conn, psf, 1, write_attempt(tmp_path / "psf", {"psfs": [{
        **psf_key, "filename": "psf.fits", "checksum": "0" * 32, "status": 1}]}))
    seen, unseen = stem(1, 1, 1), stem(2, 1, 1)
    held = loop.exposure_ids(conn, DATASET, [loop.stem_ids(seen)["name"]])

    def state():
        with conn.cursor() as cur:
            cur.execute("SELECT (SELECT count(*) FROM exposure_ids WHERE dataset = %s),"
                        " (SELECT count(*) FROM jobs WHERE run = %s),"
                        " (SELECT last_value FROM exposure_ids_expid_seq)", (DATASET, run))
            found = cur.fetchone()
        conn.commit()
        return found

    before = state()
    monkeypatch.setattr(cli.storage, "s3_client",
                        lambda unsigned=False: Pages([seen + "_cal.asdf", unseen + "_cal.asdf"]))
    monkeypatch.setattr(cli.launch, "batch_client", lambda: pytest.fail("Batch asked"))
    code, out, err = _run(capsys, "loop", "--run", str(run), "--dry-run")
    assert (code, err) == (ExitCode.SUCCESS, "")
    assert state() == before                       # no id handed out, none consumed, no job recorded
    plan = json.loads(out)
    intakes = {s["scope"]["file"]: s for s in plan["submissions"]}
    assert set(intakes) == {seen, unseen} and all(s["stage"] == "intake" for s in intakes.values())
    assert intakes[seen]["scope"]["expid"] == held[loop.stem_ids(seen)["name"]]
    assert intakes[unseen]["scope"] == {"dataset": DATASET, "file": unseen, "expid": None}
    assert [e["product"] for e in intakes[unseen]["expects"]] == ["exposures", "l2files"]
    assert plan["unassigned"] == [loop.stem_ids(unseen)["name"]]


def test_job_submit_refuses_without_a_queue_naming_the_recorded_job(capsys, conn, monkeypatch):
    from rapidpipe.cli import main as cli

    monkeypatch.setattr(cli, "_stage_run", lambda stage: None)
    monkeypatch.delenv("RAPIDPIPE_BATCH_JOB_QUEUE", raising=False)
    monkeypatch.setenv("RAPIDPIPE_OUTPUTS_ROOT", "s3://products/foundation")
    run = new_run(conn, live=True)
    code, out, err = _run(capsys, "job", "submit", "--run", str(run), "--stage", "difference",
                          "--scope", "{}", "--job-definition", "rapid-pipeline")
    assert code == ExitCode.USAGE and out == ""
    assert "recorded, not submitted" in err and "RAPIDPIPE_BATCH_JOB_QUEUE" in err


def test_job_submit_with_job_submits_a_new_attempt_of_the_existing_job(capsys, conn, monkeypatch):
    from rapidpipe import launch

    batch = _Batch()
    monkeypatch.setattr(launch, "batch_client", lambda: batch)
    monkeypatch.setenv("RAPIDPIPE_BATCH_JOB_QUEUE", "queue")
    monkeypatch.setenv("RAPIDPIPE_OUTPUTS_ROOT", "s3://products/foundation")
    job = new_job(conn, new_run(conn, live=True))
    code, out, err = _run(capsys, "job", "submit", "--job", str(job), "--job-definition", "rapid-pipeline:37")
    assert (code, err) == (ExitCode.SUCCESS, "")
    assert json.loads(out) == {"job": job, "batch_job": "batch-1"}
    assert batch.submitted[0]["jobName"].endswith(f"-difference-{job}")
    with conn.cursor() as cur:
        cur.execute("SELECT count(*), max(batch_job_id) FROM jobs")
        assert cur.fetchone() == (1, "batch-1")


def test_exposure_id_prints_the_names_id_the_same_id_again_and_another_names_another(capsys, conn):
    name, other = "r0034201001001004001_0001", "r0034201001001004001_0002"
    code, first, err = _run(capsys, "exposure", "id", "--dataset", DATASET, "--name", name)
    assert (code, err) == (ExitCode.SUCCESS, "") and first.strip().isdigit()
    code, again, err = _run(capsys, "exposure", "id", "--dataset", DATASET, "--name", name)
    assert (code, again, err) == (ExitCode.SUCCESS, first, "")
    code, second, err = _run(capsys, "exposure", "id", "--dataset", DATASET, "--name", other)
    assert (code, err) == (ExitCode.SUCCESS, "") and second != first
    with conn.cursor() as cur:
        cur.execute("SELECT name, expid FROM exposure_ids WHERE dataset = %s ORDER BY expid", (DATASET,))
        assert cur.fetchall() == [(name, int(first)), (other, int(second))]


def test_who_is_the_login_name_when_left_out_and_root_is_refused_as_nobody(capsys, conn, tmp_path, monkeypatch):
    """``run create``, ``official change`` and ``official undo`` record the login name without ``--who``."""
    from rapidpipe.cli import main as cli

    settings = tmp_path / "settings.toml"
    settings.write_text("[associate]\nradius = 1.0\n")
    create = ["run", "create", "--why", "verb test", "--revision", "abc123", "--settings", str(settings),
              "--survey", SURVEY, "--dataset", DATASET]
    monkeypatch.setattr(cli.getpass, "getuser", lambda: "azalee")
    code, out, err = _run(capsys, *create)
    assert (code, err) == (ExitCode.SUCCESS, "")
    group = _group_file(tmp_path, [{"open": {"survey": SURVEY, "dataset": DATASET, "run": int(out)}}])
    code, opened, err = _run(capsys, "official", "change", "--group", group, "--why", "live")
    assert (code, err) == (ExitCode.SUCCESS, "")
    code, undone, err = _run(capsys, "official", "undo", opened.strip(), "--why", "not live")
    assert (code, err) == (ExitCode.SUCCESS, "")
    with conn.cursor() as cur:
        cur.execute("SELECT who FROM runs WHERE id = %s", (int(out),))
        assert cur.fetchone() == ("azalee",)
        cur.execute("SELECT opened_group, opened_by, closed_group, closed_by FROM official WHERE run = %s",
                    (int(out),))
        assert cur.fetchall() == [(int(opened), "azalee", int(undone), "azalee")]
        cur.execute("SELECT count(*) FROM runs")
        before = cur.fetchone()[0]
    for nobody in (lambda: "root", lambda: (_ for _ in ()).throw(OSError("no login name"))):
        monkeypatch.setattr(cli.getpass, "getuser", nobody)
        code, out, err = _run(capsys, *create)
        assert (code, out) == (ExitCode.USAGE, "") and "--who is required" in err
    code, out, err = _run(capsys, *create, "--who", "root")       # said outright, it stands
    assert (code, err) == (ExitCode.SUCCESS, "")
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM runs")
        assert cur.fetchone()[0] == before + 1


def test_revision_is_the_running_codes_commit_where_the_environment_names_it_and_required_where_not(
        capsys, conn, tmp_path, monkeypatch):
    settings = tmp_path / "settings.toml"
    settings.write_text("[associate]\nradius = 1.0\n")
    create = ["run", "create", *WHO_WHY, "--settings", str(settings), "--survey", SURVEY, "--dataset", DATASET]

    def revision_of(out: str) -> str:
        with conn.cursor() as cur:
            cur.execute("SELECT revision FROM runs WHERE id = %s", (int(out),))
            return cur.fetchone()[0]

    monkeypatch.setenv("RAPID_SOURCE_REVISION", "0123abc")
    code, out, err = _run(capsys, *create)
    assert (code, err) == (ExitCode.SUCCESS, "") and revision_of(out) == "0123abc"
    code, out, err = _run(capsys, *create, "--revision", "fedcba9")      # said outright, it wins
    assert (code, err) == (ExitCode.SUCCESS, "") and revision_of(out) == "fedcba9"
    monkeypatch.setenv("RAPID_SOURCE_REVISION", "")      # dev.sh: the checkout and the image disagree
    code, out, err = _run(capsys, *create)
    assert (code, out) == (ExitCode.USAGE, "") and "--revision is required" in err
    monkeypatch.delenv("RAPID_SOURCE_REVISION")
    code, out, err = _run(capsys, *create)
    assert (code, out) == (ExitCode.USAGE, "") and "--revision is required" in err


def test_run_show_toml_writes_a_base_that_run_create_stores_as_the_same_body_and_hash(capsys, conn, tmp_path):
    from rapidpipe.cli.main import _SHIPPED_SETTINGS

    overlay = _SHIPPED_SETTINGS.parent / "datasets" / "hlwas-r00342.toml"
    code, first, err = _run(capsys, "run", "create", *WHO_WHY, "--revision", "abc123", "--overlay", str(overlay),
                            "--set", 'intake.source_root="s3://bucket/l2/"',
                            "--set", "reference.selection.before_mjd=61591.0",
                            "--survey", SURVEY, "--dataset", DATASET)
    assert (code, err) == (ExitCode.SUCCESS, "")
    written = tmp_path / "run.toml"
    code, out, err = _run(capsys, "run", "show", first.strip(), "--toml", str(written))
    assert (code, out, err) == (ExitCode.SUCCESS, "", "")
    code, second, err = _run(capsys, "run", "create", *WHO_WHY, "--revision", "abc123",
                             "--settings", str(written), "--survey", SURVEY, "--dataset", DATASET)
    assert (code, err) == (ExitCode.SUCCESS, "")
    with conn.cursor() as cur:
        cur.execute("SELECT settings, layers ->> 'settings_hash' FROM runs WHERE id IN (%s, %s) ORDER BY id",
                    (int(first), int(second)))
        (body, digest), (again, digest_again) = cur.fetchall()
    assert again == body and digest_again == digest
    assert body["reference"]["selection"]["before_mjd"] == 61591.0
    code, out, err = _run(capsys, "run", "show", "999999", "--toml", str(tmp_path / "none.toml"))
    assert code == ExitCode.USAGE and not (tmp_path / "none.toml").exists()


def test_a_run_whose_layers_record_names_files_no_longer_shipped_is_shown_and_compared(capsys, conn):
    """The names in ``runs.layers`` are a record: no verb opens a layer by one."""
    from rapidpipe.cli.main import _SHIPPED_SETTINGS
    from rapidpipe.foundation import create_run
    from rapidpipe.foundation.layers import resolve

    recipe = _SHIPPED_SETTINGS.parent / "recipes" / "flight.toml"
    body, record = resolve(_SHIPPED_SETTINGS, recipe)
    for layer, name in zip(record["layers"], ("foundation-thin.toml", "rally-kepler.toml"), strict=True):
        assert not list(_SHIPPED_SETTINGS.parent.rglob(name))
        layer["name"] = name
    run = str(create_run(conn, "tester", "made before the files were renamed", "abc123", body, SURVEY, DATASET,
                         layers=record))
    code, out, err = _run(capsys, "run", "show", run)
    shown = json.loads(out)
    assert (code, err) == (ExitCode.SUCCESS, "") and (shown["settings"], shown["layers"]) == (body, record)
    assert _run(capsys, "run", "diff", run, "--overlay", str(recipe)) == (ExitCode.SUCCESS, "", "")
    assert _run(capsys, "run", "diff", run, run) == (ExitCode.SUCCESS, "", "")


def _never_batch():
    raise AssertionError("Batch was asked")


def test_a_stopped_runs_loop_and_job_verbs_submit_nothing_and_say_who_stopped_it_and_why(
        capsys, conn, tmp_path, monkeypatch):
    run = new_run(conn)
    monkeypatch.setenv("RAPIDPIPE_OUTPUTS_ROOT", tmp_path.as_uri())
    monkeypatch.setattr("rapidpipe.launch.batch_client", _never_batch)
    monkeypatch.setattr("rapidpipe.cli.main._stage_run", lambda stage: _never_batch)
    code, out, err = _run(capsys, "run", "stop", "--run", str(run), "--who", "tester", "--why", "wrong overlay")
    stopped = json.loads(out)
    assert (code, err) == (ExitCode.SUCCESS, "")
    assert (stopped["stopped_by"], stopped["stopped_why"], stopped["already"]) == ("tester", "wrong overlay", False)

    for argv in (["loop", "--run", str(run), "--job-definition", "definition:1"],
                 ["loop", "--run", str(run), "--local"],
                 ["job", "local", "--run", str(run), "--stage", "import", "--scope", "{}"],
                 ["job", "submit", "--run", str(run), "--stage", "import", "--scope", "{}",
                  "--job-definition", "definition:1"]):
        code, out, err = _run(capsys, *argv)
        assert (code, out) == (ExitCode.FAILURE, ""), argv
        assert f"refused: run {run} was stopped by tester" in err and "(wrong overlay)" in err, argv
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM jobs WHERE run = %s", (run,))
        assert cur.fetchone()[0] == 0
    conn.commit()
    assert list(tmp_path.iterdir()) == []


def test_run_cleanup_lists_without_removing_and_removes_with_delete(capsys, conn, tmp_path, monkeypatch):
    run = new_run(conn)
    job = new_job(conn, run)
    with conn.cursor() as cur:          # a job that ended failed, with a file under its attempt
        cur.execute("UPDATE jobs SET state = 'failed', ended = now() WHERE id = %s", (job,))
    conn.commit()
    left = tmp_path / str(run) / "difference" / str(job) / "1" / "diff.fits"
    left.parent.mkdir(parents=True)
    left.write_text("left behind")
    monkeypatch.setenv("RAPIDPIPE_OUTPUTS_ROOT", tmp_path.as_uri())
    monkeypatch.setattr("rapidpipe.launch.batch_client", _never_batch)

    code, out, err = _run(capsys, "run", "cleanup", "--run", str(run))
    assert (code, out) == (ExitCode.FAILURE, "") and f"refused: run {run} is not stopped" in err
    assert _run(capsys, "run", "stop", "--run", str(run), *WHO_WHY)[0] == ExitCode.SUCCESS

    code, out, err = _run(capsys, "run", "cleanup", "--run", str(run))
    listed = json.loads(out)
    assert (code, err, listed["files"]) == (ExitCode.SUCCESS, "", 1)
    assert [(a["job"], a["attempt"], a["prefix"]) for a in listed["attempts"]] == [
        (job, 1, left.parent.as_uri() + "/")]
    assert left.is_file()

    code, out, err = _run(capsys, "run", "cleanup", "--run", str(run), "--delete")
    assert (code, err, json.loads(out)["deleted"]) == (ExitCode.SUCCESS, "", 1)
    assert not left.exists() and not (tmp_path / str(run)).exists()


def _fake_stage(job) -> None:
    """A stand-in for intake, difference and packet: its stage's minimal rows on its file's key, and manifest."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    from rapidpipe.foundation import loop
    from tests.db.test_reprocess import key_of, stage_outputs

    sca = job.scope["sca"] if "sca" in job.scope else loop.stem_ids(job.scope["file"])["sca"]
    tables, empty = stage_outputs(job.stage, key_of(sca))
    for table, rows in tables.items():
        pq.write_table(pa.Table.from_pylist(rows), job.path / f"{table}.parquet")
    job.write_manifest([(table, f"{table}.parquet") for table in tables], empty_ok=empty)


def test_reprocess_dry_run_prints_the_chain_and_records_nothing_and_an_unknown_stem_exits_64(
        capsys, connect, tmp_path, monkeypatch):
    from rapidpipe.cli import main as cli
    from tests.db.test_reprocess import STEM, world

    w, run, _ = world(connect, tmp_path)
    monkeypatch.setattr(cli.launch, "batch_client", _never_batch)
    code, out, err = _run(capsys, "reprocess", "--run", str(run), "--stem", STEM, "--dry-run")
    assert (code, err) == (ExitCode.SUCCESS, "")
    assert [s["stage"] for s in json.loads(out)["submissions"]] == ["intake", "difference", "packet"]
    code, out, err = _run(capsys, "reprocess", "--run", str(run), "--stem", STEM, "--skip-intake", "--dry-run")
    assert [s["stage"] for s in json.loads(out)["submissions"]] == ["difference", "packet"]
    assert w.rows("SELECT count(*) FROM jobs WHERE run = %s", (run,)) == [(5,)]

    code, out, err = _run(capsys, "reprocess", "--run", str(run), "--stem", "r0034201001001004001_0001_wfi09_f184",
                          "--dry-run")
    assert (code, out) == (ExitCode.USAGE, "")
    assert "no official l2files row" in err
    code, out, err = _run(capsys, "reprocess", "--run", str(run), "--stem", STEM)
    assert code == ExitCode.USAGE and "--job-definition is required" in err


def test_reprocess_local_runs_the_chain_here_and_binds_each_job_under_the_live_run(
        capsys, connect, tmp_path, monkeypatch):
    from rapidpipe.cli import main as cli
    from tests.db.test_reprocess import KEY, STEM, world

    w, run, _ = world(connect, tmp_path)
    monkeypatch.setenv("RAPIDPIPE_OUTPUTS_ROOT", (tmp_path / "outputs").as_uri())
    monkeypatch.setattr(cli, "_stage_run", lambda stage: _fake_stage)
    monkeypatch.setattr(cli, "_send_own_set", lambda connect_job, job_id: {"held": True})   # no Kafka here
    code, out, err = _run(capsys, "reprocess", "--run", str(run), "--stem", STEM, "--local")
    assert code == ExitCode.SUCCESS, err
    result = json.loads(out)
    assert result["complete"] and [j["stage"] for j in result["jobs"]] == ["intake", "difference", "packet"]
    jobs = [j["job"] for j in result["jobs"]]
    assert w.rows("SELECT product, job FROM official WHERE closed_at IS NULL AND key = %s::jsonb"
                  " ORDER BY product", (json.dumps(KEY),)) == [
        ("diffimages", jobs[1]), ("l2files", jobs[0]), ("packets", jobs[2]), ("sources", jobs[1])]


def test_reprocess_a_selection_lists_its_files_on_a_dry_run_reprocesses_each_here_and_bad_terms_exit_64(
        capsys, connect, tmp_path, monkeypatch):
    from rapidpipe.cli import main as cli
    from tests.db.test_reprocess import STEM, world

    w, run, _ = world(connect, tmp_path, others=(4,))
    monkeypatch.setattr(cli.launch, "batch_client", _never_batch)
    code, out, err = _run(capsys, "reprocess", "--run", str(run), "--scas", "3,4", "--dry-run")
    assert (code, err) == (ExitCode.SUCCESS, "")
    plan = json.loads(out)
    assert plan["count"] == 2 and sorted(f["key"]["sca"] for f in plan["files"]) == [3, 4]
    assert w.rows("SELECT count(*) FROM jobs WHERE run = %s", (run,)) == [(9,)]
    for argv, said in ((("--stem", STEM, "--scas", "3"), "two ways"), ((), "name the file"),
                       (("--scas", "9"), "admits no official l2files row")):
        code, out, err = _run(capsys, "reprocess", "--run", str(run), *argv, "--dry-run")
        assert (code, out) == (ExitCode.USAGE, "") and said in err

    monkeypatch.setenv("RAPIDPIPE_OUTPUTS_ROOT", (tmp_path / "outputs").as_uri())
    monkeypatch.setattr(cli, "_stage_run", lambda stage: _fake_stage)
    monkeypatch.setattr(cli, "_send_own_set", lambda connect_job, job_id: {"held": True})   # no Kafka here
    code, out, err = _run(capsys, "reprocess", "--run", str(run), "--scas", "3,4", "--local")
    assert code == ExitCode.SUCCESS, err
    result = json.loads(out)
    assert [f["outcome"] for f in result["files"]] == ["complete", "complete"]
    for f in result["files"]:
        jobs = {j["stage"]: j["job"] for j in f["jobs"]}
        assert w.rows("SELECT product, job FROM official WHERE closed_at IS NULL AND key = %s::jsonb"
                      " ORDER BY product", (json.dumps(f["key"]),)) == [
            ("diffimages", jobs["difference"]), ("l2files", jobs["intake"]), ("packets", jobs["packet"]),
            ("sources", jobs["difference"])]
