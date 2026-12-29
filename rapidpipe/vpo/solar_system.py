"""The solar-system duty: each day's solar-system catalogue, as the job ``ingest-ss`` writes it.

The work is ``ingest-ss``'s, called: :func:`rapidpipe.science.alerts.kona.ingest_day` writes
``<catalogs bucket>/ss/<day>/`` from one request to JPL's small-body API and leaves a day already
written alone. The day is today's (UTC), as the job's.

Whether a pass may ask JPL
--------------------------
JPL is asked no more often than the job asked it, one request a day, whoever starts the pass. A
pass decides from what is recorded:

- the day already written (its ``ss.json``): nothing to do, no request;
- a request already made today by this duty, whether it worked or not: no request until the next
  day. A failed request leaves nothing under ``ss/``, so the duty records the time of each request
  in its own state (``asked`` in ``vpo/solar-system.json``) before making it; that one value is
  all it adds;
- otherwise one request.

The contact address the request's User-Agent gives JPL is the job's: the environment's
``host/ingest-contact`` parameter (``/<environment>/host/ingest-contact``); with no address there,
no request is made and the pass fails, as the job did.

The backlog
-----------
What is outstanding is today's catalogue once the day's pass is due (the duty's hour, 13:20 UTC)
and not yet written: ``backlog`` is 1 then, else 0, and ``oldest_hours`` the hours since that hour.
Past days are never written (a day's catalogue is read for exposures on either side of it,
:func:`rapidpipe.science.alerts.kona.day_to_read`), so nothing older is ever outstanding.
"""

from __future__ import annotations

import datetime
import json
from typing import Any

from rapidpipe.vpo import failing
from rapidpipe.vpo.store import Store

NAME = "solar-system"
AT = "13:20"          # the hour the job ingest-ss ran at


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _stamp(t: datetime.datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def destination() -> str:
    """The ``ss`` root the job wrote to: ``s3://<the environment's catalogs bucket>/ss``."""
    from rapidpipe.science import references
    return f"s3://{references.bucket(references.DEFAULTS['bucket_parameter'], references.BUCKET_VARIABLE)}/ss"


def contact(ssm: Any = None) -> str:
    """The address JPL is given, from the parameter the job read; an error when it holds none."""
    from rapidpipe.products import parameters
    name = parameters.full_name("host/ingest-contact")
    if ssm is None:
        import boto3
        ssm = boto3.client("ssm")
    value = ssm.get_parameter(Name=name)["Parameter"]["Value"].strip()
    if "@" not in value:
        raise ValueError(f"{name} is {value!r}, not an address; nothing asked of JPL")
    return value


def written(dest: str, day: str) -> dict | None:
    """The day's record, or None when the day is not written."""
    from rapidpipe.science.alerts.kona import SS_INFO, _root
    from rapidpipe.science.catalogs.store import Store as CatalogStore
    store = CatalogStore(_root(dest))
    return json.loads(store.read_text(f"{day}/{SS_INFO}")) if store.exists(f"{day}/{SS_INFO}") else None


def ingest(dest: str, day: str, contact: str) -> dict:
    """The job's work: ``ingest-ss --dest DEST --day DAY --contact CONTACT``."""
    from rapidpipe.science import references
    from rapidpipe.science.alerts.kona import ingest_day
    return ingest_day(dest, day, kernels=references.kernel_set({}), contact=contact)


def backlog(done: bool, now: datetime.datetime) -> dict:
    hour, minute = map(int, AT.split(":"))
    due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if done or now < due:
        return {"backlog": 0, "oldest_hours": None}
    return {"backlog": 1, "oldest_hours": round((now - due).total_seconds() / 3600, 1)}


def work(store: Store, dry: bool) -> dict:
    """One pass: write today's catalogue unless it is written or JPL was already asked today."""
    from rapidpipe import vpo
    now = _now()
    day, dest = now.strftime("%Y%m%d"), destination()
    record = written(dest, day)
    if record is not None:
        return {"day": day, "asked": False, "why": "the day is written", "objects": record.get("n_objects"),
                "failing": {}, **backlog(True, now)}
    asked = vpo.state(store, NAME).get("asked")
    if asked and asked[:10] == now.strftime("%Y-%m-%d"):
        return {"day": day, "asked": False, "why": f"JPL was asked at {asked} today; the next request is tomorrow's",
                "failing": failing.summary(["the day is not written and JPL was already asked today"]), **backlog(False, now)}
    if dry:
        return {"day": day, "would_ask": True, "failing": {}, **backlog(False, now)}
    address = contact()
    vpo._record(store, NAME, asked=_stamp(now))   # before the request: a failed one counts too
    record = ingest(dest, day, address)
    return {"day": day, "asked": True, "objects": record.get("n_objects"), "table_bytes": record.get("table_bytes"),
            "failing": {}, **backlog(True, now)}
