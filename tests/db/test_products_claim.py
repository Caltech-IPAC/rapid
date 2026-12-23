"""One intake carries an exposure's claim across a retry, and no image is lost to it (keep-current-fixes).

The planner gives the expectation of an exposure's ``exposures`` row to one intake of the exposure,
and the publisher refuses the whole binding of a second job that expects the same key. So a failed
intake that carried it, run again beside a sister detector, must not leave two expecting it. The
duty, its database and its Batch are :mod:`tests.db.test_products_stuck`'s: real passes, the real
planner, snapshot and publisher.
"""

from __future__ import annotations

import pytest

from tests.db.proof.fixture import CURRENT, DATASET
from tests.db.test_products_retry import BROKEN, OTHER, by_hand, retried
from tests.db.test_products_stuck import BOUNDS, FID, SEEN, duty, stem, submitted  # noqa: F401 (duty: a fixture)

SISTER = 2                              # the exposure's other detector


def sister(n: int) -> str:
    return stem(n).replace("_wfi01_", f"_wfi{SISTER:02d}_")


@pytest.fixture()
def two(duty):  # noqa: F811
    """The duty with the science PSF of the sister detector official too, so its intake is planned."""
    duty.world.job(duty.run_id, "import", {"psf": SISTER}, {"psfs": [{
        "psfid": SISTER, "dataset": DATASET, "fid": FID, "sca": SISTER, "kind": "science", "psf_set": None,
        "filename": "psf2.fits", "checksum": "0" * 32, "status": 1}]},
        expects=[{"product": "psfs", "key": {"dataset": DATASET, "fid": FID, "sca": SISTER, "kind": "science"},
                  "binding": CURRENT}])
    return duty


def arrive(duty, name: str) -> None:  # noqa: F811
    duty.sql("INSERT INTO arrivals (file_set, delivered, catalogue_rows, filter, first_seen, baseline, mark, rule,"
             " rule_date, marked_at) VALUES (%s, '2026-12-14', 1, 'F184', %s, false, 'process', 'process', '2026-12-20', %s)",
             (name, SEEN, SEEN))


def intake(duty, name: str) -> int:  # noqa: F811
    (job,) = [j for j, _, _, scope in duty.jobs("intake") if scope["file"] == name]
    return job


def claimants(duty) -> list[int]:  # noqa: F811
    """The run's intakes that expect an ``exposures`` row."""
    return [j for (j,) in duty.sql("SELECT i.job FROM job_inputs i JOIN jobs j ON j.id = i.job WHERE j.run = %s"
                                   " AND i.kind = 'expects' AND i.product = 'exposures' ORDER BY 1", (duty.run_id,))]


def exposure_rows(duty) -> int:  # noqa: F811
    return duty.sql("SELECT count(*) FROM official WHERE product = 'exposures' AND closed_at IS NULL")[0][0]


def frames(duty) -> int:  # noqa: F811
    """How many frames the run's one reference job was given."""
    ((job, *_),) = duty.jobs("reference")
    return len(duty.sql("SELECT 1 FROM job_inputs WHERE job = %s AND kind = 'input' AND product = 'l2files'", (job,)))


def both_kept(duty, *names: str) -> None:  # noqa: F811
    """Each named image's intake published and bound, none failed, and a further pass doing nothing."""
    assert [(state, refusal) for _, state, refusal, scope in duty.jobs("intake") if scope["file"] in names] \
        == [("published", None)] * len(names)
    assert exposure_rows(duty) == len({n.rsplit("_wfi", 1)[0] for n in names})
    assert not [s for s, _ in duty.states().values() if s in ("failed", "admitted")]
    did = duty.one_pass()
    assert did["admitted"] == submitted(did) == 0 and retried(did) == [] and did["states"]["failed"] == 0


@pytest.mark.parametrize("first", ["the retried intake", "the sister"])
def test_a_retried_intake_and_a_sister_new_in_its_pass_both_publish_and_the_reference_waits_for_both(two, first):
    duty = two
    arrive(duty, stem(1)), arrive(duty, stem(2))        # the claimant, and a frame of the field from another exposure
    duty.one_pass()
    claimant, other = intake(duty, stem(1)), intake(duty, stem(2))
    assert claimants(duty) == [claimant, other]
    duty.take_in(other)
    duty.end(claimant, BROKEN), duty.age(claimant)

    arrive(duty, sister(1))                             # new in the pass that retries the claimant
    did = duty.one_pass()
    assert did["submitted"]["intake"] == 1 and retried(did) == [claimant]
    assert claimants(duty) == [claimant, other]         # one claim an exposure: the sister was given none
    assert did["submitted"]["reference"] == 0           # no reference without the frame still to come

    order = [claimant, intake(duty, sister(1))]
    for job in order if first == "the retried intake" else reversed(order):
        did = duty.one_pass()                           # an intake is out: nothing planned, nothing retried twice
        assert submitted(did) == 0 and retried(did) == [] and duty.jobs("reference") == []
        duty.take_in(job)
    assert duty.one_pass()["submitted"]["reference"] == 1 and frames(duty) == 3
    both_kept(duty, stem(1), stem(2), sister(1))


def test_an_intake_owed_a_retry_it_has_no_room_for_keeps_its_claim_and_holds_the_reference(two):
    duty = two
    arrive(duty, stem(1)), arrive(duty, stem(2))
    duty.one_pass()
    claimant = intake(duty, stem(1))
    duty.take_in(intake(duty, stem(2)))
    duty.end(claimant, BROKEN), duty.age(claimant)
    arrive(duty, sister(1))
    did = duty.one_pass(bounds={**BOUNDS, "max_outstanding": 1})             # room for the sister alone
    assert did["submitted"]["intake"] == 1 and retried(did) == [] and did["backlog"] == 3
    assert claimant in claimants(duty) and intake(duty, sister(1)) not in claimants(duty)
    duty.take_in(intake(duty, sister(1)))
    did = duty.one_pass()                               # the retry, and still no reference: its frame is to come
    assert retried(did) == [claimant] and did["submitted"]["reference"] == 0
    duty.take_in(claimant)
    assert duty.one_pass()["submitted"]["reference"] == 1 and frames(duty) == 3
    both_kept(duty, stem(1), stem(2), sister(1))


@pytest.mark.parametrize("sister_has", ["been planned", "published"])
def test_a_failed_claimant_a_person_names_after_its_sister_took_the_claim_runs_without_it(two, sister_has):
    duty = two
    arrive(duty, stem(1))
    duty.one_pass()
    claimant = intake(duty, stem(1))
    duty.end(claimant, OTHER)                           # not a passing cause: the duty leaves it, and plans on
    arrive(duty, sister(1))
    assert retried(duty.one_pass()) == []
    other = intake(duty, sister(1))
    assert claimants(duty) == [claimant, other]
    if sister_has == "published":                       # the sister first; else the named intake first
        duty.take_in(other)

    assert retried(by_hand(duty, claimant)) == [claimant]
    assert claimants(duty) == [other]                   # the named job gave the claim up before it was submitted
    assert submitted(duty.one_pass()) == 0              # the named intake is out: no reference yet
    duty.take_in(claimant)
    if sister_has == "been planned":
        duty.take_in(other)
    assert duty.one_pass()["submitted"]["reference"] == 1 and frames(duty) == 2
    both_kept(duty, stem(1), sister(1))
