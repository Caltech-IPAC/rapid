"""The products duty: every arrival marked process taken to finished products at the current
version of the processing, with nobody asking, and the time it took recorded.

The duty
--------
``products``, group ``plan``, due at every question of the timer (60 s), the next after it ends where a pass is longer: ``rapidpipe vpo run products``, the command a person runs and
the one the timer runs. It reads the arrivals record (``arrivals``, the ``arrivals`` duty's table),
the version labels (``processing_versions``) and the current version's run, and works off the
difference with the pipeline's own planner, :func:`rapidpipe.foundation.loop.run_pass`: no second
planner. It writes the table ``admissions`` and, through the planner, the run's jobs. It calls no
other duty.

One database: the arrivals record, the version's run, its label
(``processing_versions``) and ``admissions`` are in the pipeline database, the one
:func:`rapidpipe.db.connection.connect` reaches (``RAPID_PARAMETER_PATH``'s where the duties run),
and each job works in it as any job a process launches does (``launch.job_environment``).

The current version
-------------------
The current marker is the ``processing_versions`` row with ``current_since`` set and
``retired_at`` null. A label binds three things: the image (``image_digest``, and
``job_definition``, the Batch revision every job of the label runs on), the settings body (its
run's ``settings`` and ``revision``) and the calibration inputs ("The calibration inputs"; its
``calibration`` also says which kept copies its image reads, "The copy a job reads"). A pass that finds no
current label makes one, once every calibration input it names is there, from ``vpo-products.toml`` and the
environment's ``[first_label]`` (:mod:`rapidpipe.vpo.settings`; an environment with none has no first label
made, and the pass says so under ``no_label``): the dataset,
the run (the recipe over the shipped base, the intake reading the fetch duty's kept copies), its
live binding and the label, made current. The revision chosen is the newest ACTIVE revision of
the settings' ``job_definition`` whose image is the production definition's, so the version's
image is production's when it is made, and stays the label's after any later build or promotion,
until a person replaces it ("Another image for a label").
Each pass then finds or makes what the run's dataset needs before anything is admitted: the
catalogs (one import job on Batch) and, for each filter an eligible arrival has, the science
PSFs and the reference PSF set (imported in this process), those the label names. Nothing of the
dataset is set up by hand, so a fresh start of the stores is a pass that makes them again.

The calibration inputs
----------------------
A label names every calibration input its jobs and its
dataset's imports read, and they read those, never the newest or the installed: the pixel-area
index, the PSF set, the reference PSF set and the copies of Gaia, NED and LVS
(:mod:`rapidpipe.science.inputs`). The names are in its run's settings (``[calibration]``, frozen with
the run), which is what a job reads; the label's ``calibration`` is the
readable copy, with ``crds_context``, the context the named index was written from.

- The first label takes the store's newest index and the sets and copies ``vpo-products.toml`` names. While
  one is not there no label is made, and a pass says which under ``awaits``. The index is written by
  the ``calibration`` duty; the PSF sets and the catalogue copies are put there by a person.
- A candidate copies the current label's. ``--set`` names another, by its keys in ``[calibration]``
  (``area_index``, ``psf_set.name`` and ``.prefix``, ``gaia.version`` and ``.prefix``; the reference set's name
  is ``difference.reference_psf_set``), an empty ``area_index`` asking for the newest. The digest is the
  command's to take, never a person's. One that is not there is refused, naming it.
- A PSF set or a copy is named by a prefix, which nothing fixes, so the label carries a digest of the
  prefix's listing. A candidate that would copy a name whose contents changed is refused; an import
  that meets one fails its job (``ChangedInput: ...``), and the pass goes on saying so under ``setup``,
  admitting nothing more at the label, until the contents are put back or another label is made.
  An intake whose named index is gone or changed fails, its image with it.
- A label may name none, its image reading none by name. An import it
  needs is not made (``setup`` says so), and its cure is a candidate with a newer image, which
  is given its inputs as a first label is.

Not named: the solar-system copy (``ss``), the day's positions, written daily and meant to roll, and
the CRDS context, which no job reads: a job takes each CRDS file by the name its L2 file or the index
gives, and a name in CRDS is one content.

An older image may ignore the names. A candidate given such a one (``--image DIGEST``, to go back)
reads the newest index whatever it names; each intake's manifest records the index it read.

The store and the root
----------------------
A label's products are under one prefix of their own,
``s3://<the bucket of its store>/<label>/``, each job's under ``<run>/<stage>/<job>/<attempt>/`` there.
The store is one of the four working ones (:data:`STORES`), chosen when the label is made and recorded in
``processing_versions.store``: the first label's by ``[first_label]``, a candidate's by ``vpo candidate
--store``, which has no default, since rows hold full URLs and a label's files cannot move. The two
``flight`` stores are for flight inputs, the two ``other`` ones for injected or simulated inputs. A
``kept`` store is for a label meant to become current: nothing expires there and only an
administrator deletes. An ``expiring`` one, for a trial, loses each object at the age the
environment gives it. A bucket's name is the environment's parameter ``pipeline/s3/<store>-bucket``, read by the
launcher, which gives each job its root; no job reads it. For a label with no store recorded
no job is made: its cure is a new candidate.

A label in a ``kept`` store has a second root, the same directory of that
store's expiring twin (:data:`TWINS`), where a job puts what :mod:`rapidpipe.products.stores` does not
keep. It follows from the store, so no column holds it. A label whose image does not read the second
root (``RAPIDPIPE_EXPIRING_ROOT``) keeps everything. A label in an ``expiring`` store has one
root, and everything it writes expires.

One pass
--------
1. Find or make the current label; find or make the dataset's imports. While an import is in
   work, nothing is admitted (``setup`` says what is awaited).
2. Admit: the arrivals eligible at the label, those marked ``process`` and those whose
   ``approved_for`` names it, not yet admitted, in order of first sight then delivery, at most
   ``admit_per_pass``. One delivery of a file set is admitted at a label, and once admitted no
   other ever is: the approved one where there is one, else the first ("The approval"). Each
   admitted arrival is a row of ``admissions`` with its ``admitted_at``.
3. Submit: the planner's pass over every admitted file set, its stems the record's ``file_set``,
   on the label's job definition: a failed job holds only what depends on it and is not planned
   again, save the two the planner plans again: a job never submitted and a reference refused for
   its coverage. Then, in the room left, the failed jobs owed another try ("A failed job"). At most
   ``max_outstanding`` jobs of the run are launched or running after the pass: the planner's own
   per-pass limit (``[batch] max_submissions_per_pass``, ``plan``'s ``max_submissions``) is
   lowered to the remainder, every stage counted, the next stages of earlier admissions included.
   The planner's ``max_intake`` is ``admit_per_pass``, so one pass takes in all it admits. Bulk work
   goes to Spot ("Spot").
4. Record each admitted image's state (:func:`states`): ``admitted`` (no job yet), ``working``
   (a job of its chain in work, or its next job not yet submitted), ``waiting`` (no reference for
   its field and filter, with the reason: not yet planned, in work, held by the planner, or
   refused for its coverage, the job and its count of frames named), ``finished`` (its packet set made: published, sent or held) with ``finished_at``, the packet job's end, or ``failed`` with the refusal of its own job or
   of its field's reference (one failed for any cause but coverage, which no later frame cures); or
   ``not searched`` ("Under the rule doubling"). A
   row is written only when its state, reason or end changed.

The pipeline's rule for a reference (``rapidpipe.foundation.loop``): with no
``[reference.selection] before_mjd``, as here, a reference is planned for a (field, filter) that
a selected official L2 row has, once no intake of the run is pending, from every selected row
under it (``coverage`` selection, the recipe's), and every row, those it was built from included,
is differenced against it. A field whose estimated coverage is short is held by the planner and
planned again each pass, so it is built when enough frames have arrived; a frame with no
reference waits and is not failed. A reference once official is never rebuilt by the pass.

A reference refused for its coverage (the coadd measured short of what the estimate allowed) is
planned again once the rule gives it a frame the refused job did not have, and not before.

Under the rule doubling
-----------------------
A label whose run says ``[reference.generations] rule = "doubling"`` has its references built in
generations, each image searched against one of them or not at all, and its settled images differenced
again against the newest (:mod:`rapidpipe.foundation.generations`). The planner decides all of it; the
pass asks it what each image is searched against (``loop.image_searches``) and records the answer:

- an image it does not search is ``not searched``, with the planner's reason: an end, like ``finished``,
  so it is in no backlog and waits for nothing. It is what the planner says now: an earlier pass taken in
  later can give such an image a search, and its state then goes on from there;
- an image whose generation is not built yet is ``waiting``, and ``failed`` when a reference job of its
  tile failed for any cause but coverage, since none is built after it. A generation refused for its
  coverage is passed over by the rule and is no image's wait;
- an image whose search was refused, its reference covering too little of the frame (``[difference]
  reference_covered_fraction_min``), is ``not searched`` with that reason, and a history difference so refused
  is no failure and is not owed again against that reference;
- a history difference changes no image's state. They are counted apart, under ``history``;
- a failed history difference, and a failed reference no image waits for, hold history alone. They are
  tried again by the one rule for a failed job, the images whose history they hold waiting on them.

The label's injected side follows its delivered side (``loop.hand_over``):

- each generation the delivered side built is built there too, lowest first, one at a time, from the same
  frames, once they are all taken in, however far ahead the delivered side is; where the label replays, at the
  clock the delivered side built it at and not before;
- each image is searched against the generation of the n its delivered twin is searched against, waits while
  the twin does, and is ``not searched`` when the twin is not, for the same reason;
- a generation that cannot be built there is passed over, its images ``not searched`` with the reason: one with a
  frame whose intake failed and will not be tried again, or refused for its coverage. So is an image whose twin
  failed its intake, or waits on a reference that failed. A reference that failed on the injected side itself
  fails its images, as on the delivered side;
- history is by the same rule, from its own generations, and not while the delivered side may build another
  where this side's clock stands.

With ``[reference.generations] injected_at_second_pass`` a tile's injected side begins at its second pass. Each
pass of the planner over the whole of the delivered lane says which images have an injected side by then, at the
replay's clock where the run has one (its counts' ``injected_side``): every image of a tile on which one has an
earlier pass, and every frame of a generation such a tile hands over, a neighbouring tile's among them. The duty writes
:data:`OWES_COPY` as the ``injected_reason`` of each one not taken in there yet, which is what the ``injected-copies``
duty reads, and never takes it back. Any other admitted image has ``no injected side`` (:data:`NO_SIDE`): it is counted
so among the injected side's ``states``, is in no backlog there, and is not taken in even where another label had its
copy made. A delivered image that failed its intake is on no tile, so it is one of them.

With ``[reference.generations] replay_step_days`` the delivered run is a replay (``rapidpipe.foundation.loop``, "The
replay"): an image taken at or after its clock is ``waiting`` with :data:`AFTER_CLOCK`, on either side and whatever it
will be searched against, until the clock has passed it. The injected side keeps a clock of its own, never past the
delivered side's, so that its work is in the delivered side's order (``loop``, "The replay"); its lane is read by the
delivered side's all the same. Each lane's figures then have ``replay``: the ``clock`` [MJD], null while the first
intakes are not all in;
``present``, whether it has reached the time now; and ``after``, how many of the lane's images wait for it.

With ``replay_areas`` too the run keeps a clock for each sky area, and an image is read by its own area's: whether it
waits, and on the injected side whether it is owed a copy and what is handed over. ``clock`` is then the earliest
still behind the time now, ``present`` is true once every one has reached it, and ``after`` counts the images that
wait for their own area's. No one image's state is read from these three.

A label at ``once``, or whose run was stored without the key, has none of this, and its figures are as they
were.

A failed job
------------
A job that failed for a passing cause is submitted once more, by the
pass or by a person's ``rapidpipe vpo retry RUN`` (:func:`retry`), whichever comes first: the same row on
the label's own job definition, its output a new attempt's. A passing cause (:data:`PASSING`) is one that
has been seen to pass: a read from S3 that broke off, or a container that died without recording why.
Every other cause is a person's to read first, and is not retried. One rule serves both
(:func:`_retry`): the job is what an admitted, unfinished image, or an image's history, waits on, whatever that image's mark
has become since (an arrival admitted to a label finishes there, and a hold stops only admissions);
its run is not stopped; it has had no try beyond its first
(``attempts.tries``: one Batch took, one it refused and one that cannot be told count alike, whoever
asked); Batch has ended its last submission; and there is room under the lane's ceiling, new work
first. A person who names a job goes past the cause and the count, and past nothing else. A pass
reports ``retried``, each with its ``cause`` and earlier ``tries``.

Three things hold across a retry:

- an intake the pass is still to submit again counts as pending when the pass plans
  (:meth:`Pipeline.owed`, ``loop.run_pass``'s ``owed``): no reference is planned without its frame,
  and it keeps its exposure's claim, the expectation of the ``exposures`` row one intake of an
  exposure carries, so a sister detector new in the pass is given none;
- an intake submitted again gives the claim up where another holds it (``loop.yield_claim``, in
  :meth:`Pipeline.resubmit`), which is how a job a person names runs beside a sister planned since
  it failed: two jobs expecting the one row would have the second to publish refused its whole
  binding, and its image lost;
- a resubmission Batch refuses (:class:`Refused`) does not fail the duty's pass: the pass names it
  under ``refused`` and goes on, the job's other try spent and its image failed under Batch's
  words, a person's ``vpo retry RUN --job N`` still open. To a person's command it is an error.
  After the first refusal the pass resubmits nothing more, in that lane or a later
  one: the other jobs owed a try keep it and stay in the backlog for
  the next pass, so one spell of refusals costs one job its try. The pass's other work, admission,
  new submissions and the record, goes on in every lane.

Spot
----
Every lane, the current label's among them, sends its bulk work to the Spot queue by the planner's own rule
(``loop.assign_queues``): while more than ``backlog`` of a stage's jobs are still to submit, those put off for want of
room included, each goes to Spot, and the rest to the prompt queue. So a lane far behind runs on Spot but for
each stage's last ``backlog`` jobs, and one that has caught up runs on demand. The ``queue`` and the ``backlog``
are the run's ``[batch.spot]`` where it has one, else the duty's own (``vpo-products.toml``); with neither,
every job goes to the prompt queue.

A Spot submission is one attempt. A job whose Spot submission ended unpublished, reclaimed or failed for any cause
but a refusal for coverage, is submitted once more on the prompt queue by the planner's pass, before it plans, so that
no reference is planned and no replay's clock moves without it. It is that job's other try ("A failed job"): it
is reported under ``retried``, its ``cause`` a reclaim's ``Batch FAILED: Host EC2 (instance ...) terminated.``, and
what it fails of then is the image's failure. It takes the place of a job that was in work, so it does not wait for
room. After a resubmission Batch refused, in this lane or an earlier one, the rest wait for the next pass.

The figures have ``spot``: ``submitted``, this pass's first submissions to the Spot queue; ``reclaims``, the Spot
jobs this pass found reclaimed; and ``run``, the run's totals so far: ``submissions`` by queue, ``reclaims`` and
``lost_job_hours``, the hours of every submission that did not publish.

A pass that was cut off
-----------------------
One pass runs at a time (:func:`only_pass`, a lock in the
pipeline's database held for the pass); a second does nothing and says so under ``nothing_done``. So a job
still ``launched`` with no Batch job id when a pass begins is one a dead pass left, and each lane
first settles its run's (:meth:`Pipeline.recover`, reported under ``recovered``):

- Batch holds a job of its name, its command and its database, or its container recorded itself:
  the id is written on the row, which is then read as any job;
- Batch holds none, and the row is between two minutes and seven days old, so that Batch would list
  one: it was never submitted. It is marked failed (``NeverSubmitted: ...``), takes no room, and the planner
  plans its work again, holding the run's references until a lost intake is made again;
- an import this process ran for a pass that is gone published nothing (publication is one
  transaction): the same, and the imports step makes it again;
- it cannot be told: marked failed (``SubmissionUnknown: ...``) and not planned again;
- it is newer than two minutes: left for the next pass.

The candidate
-------------
The candidate is the
``processing_versions`` row with ``current_since`` and ``retired_at`` both null. A new version of
the processing goes one route, each step one command a person runs, with ``--why`` and ``--dry``,
refused while a pass runs (:func:`only_pass`); who, when and why are added to the label's ``why``.

1. ``rapidpipe vpo candidate LABEL --store STORE`` makes it beside the current one (:func:`make_candidate`): the
   current label's image and run (its revision, settings body, the calibration inputs among them, and
   layers, copied to a run of its own, the live run of dataset ``LABEL``) under the new name, but for what is named:
   ``--image``, ``production`` (the production definition's) or a digest, and ``--set
   TABLE.key=value``. What differs is written in the ``why`` of the label and its run, a calibration
   input that differs as one line. A ``--set``
   is refused, naming the key and the image, unless the candidate's image reads the key
   (:func:`_override`): the key is in the settings base that image ships, which is known only for
   the image the command itself runs in, so ``--set`` goes with that image (``--image production``
   where the duties run production's); a key the copied body alone has does not count.
   ``--injected VERSION`` names the version of the synthetic catalogue the label's arrivals get injected
   copies of (``processing_versions.injected``, which the ``injected-copies`` duty reads), one the package
   draws, and ``none`` names none; without it the candidate takes the current label's. A label that names
   one is made with an injected side ("The injected side").
2. ``rapidpipe vpo approve LABEL`` gives it arrivals (:func:`approve_arrivals`, "The approval").
   Each pass, after the current label's work and never ahead of it, admits them at the candidate's
   own run, under bounds of its own (``[candidate]``'s ``admit_per_pass`` and ``max_outstanding``),
   so the current label's are untouched. What a candidate is given is a batch, so two things differ
   from the current label's work:

   - while any admitted stem awaits its intake (none yet, or one in Batch), the planner is given only
     those stems and makes their intakes and nothing else, so no reference or difference is planned
     from part of the batch, neither while a ceiling cuts its intakes across passes nor where the
     last of them end between the duty's read of them and the planner's; where the label replays
     its data, such a pass's line reads the clock from the run's jobs;
   - its bounds replace its run's own per-pass limit (``[batch] max_submissions_per_pass``) instead of
     only lowering it, so a pass submits up to the room under ``max_outstanding``.
3. ``rapidpipe vpo current LABEL`` moves the current marker to it (:func:`move_current`), the old label
   closed in the same transaction; or ``rapidpipe vpo retire LABEL`` closes the candidate
   (:func:`retire_candidate`). A closed label is worked no more; its products and rows stay.

A label is closed only when none of its jobs is launched or running, and what its ended jobs did is
written to its admissions first, so no outcome is lost: where arrivals never let that happen, pause
``products``, let the jobs end, move the marker and resume. Going back is a new candidate made with
the old image.

The injected side
-----------------
A label that names a catalogue version has a second run on its one row, ``processing_versions.injected_run``, the
label's injected side: the label's images again, from their injected copies. It is made with the label
(:meth:`Pipeline.make_side`) and :func:`injected_side` gives it as a version of its own, which the planner takes as it
takes any. A label that names none has none, and is worked as if there were no such thing.

A pass works it as one more lane, after the current label's and the candidate's, the current label's injected side
before the candidate's:

- *In the room left.* The label's two sides share its one ``max_outstanding``: the jobs of both count against it, and in a
  pass the injected side submits at most what the delivered side left after its own submissions and retries.
- *What it takes in*: the arrivals admitted at the label whose injected copy, at the label's catalogue version, is
  recorded (``injected_copies``, a row ``made``), each from that copy, which its intake's scope names as it names a kept
  one. The others wait for theirs, but those with no injected side (``injected_at_second_pass``). It admits nothing
  itself, and has no bound of its own on what it takes in.
- *Its references are given, never chosen* (:meth:`Pipeline.given`, ``loop.run_pass``'s ``given``): for each field and filter
  the delivered side has an official reference of, the frames that one was built from. So each comes after its
  delivered twin, from the same frames, once those are all taken in here; until then an image that needs it waits.
  At ``doubling`` it is given the delivered side itself ("Under the rule doubling").
- *Behind.* A failed job is tried again by the one rule ("A failed job"), in that room. An error in the lane ends the lane
  alone, said under its ``error``, and is met again by the next pass; a run a person stopped is not worked (``stopped``).

A pass gives its figures under ``injected``, beside the label's own (``did["injected"]`` and
``did["candidate"]["injected"]``): the same ones, but over the arrivals admitted at the label, so ``not admitted`` among the
``states`` and in the ``backlog`` are those whose copy is not recorded yet.

- Its run is a copy of the label's: the revision, the settings body and so the calibration inputs, but for
  ``[kafka] send``, which is false (:data:`UNSENT`).
  Its jobs run on the label's own job definition, read from the one row, so an image replaced is replaced for both.
- Its dataset is its own, the label's name with ``bookkeeping.INJECTED_SIDE`` after it, which no label can be named
  and no other dataset is given. The dataset carries the catalogue version (``datasets.injected``), the one authority for
  what is injected, and a run of a dataset so marked is sent to no topic (``publish_kafka.route``).
  An image built before that refusal does not read the mark, and a label may be given such a one, so the run's
  own ``[kafka] send`` is false as well: every image sends nothing of a run that says so.
  A candidate whose name is that of a dataset with a mark is refused.
- Its store follows the label's (:data:`INJECTED_STORES`): ``other-kept`` for ``flight-kept``, with its expiring twin
  as the second root, and ``other-expiring`` for ``flight-expiring``. A label in an ``other`` store may name no version.
- The state of each image on it is in the ``injected_`` columns of the image's one ``admissions`` row (:func:`of_side`).

Every command on a label is on both its sides. An approval is of the arrival, for the label. ``current`` and
``retire`` refuse while a job of either side of the label to be closed is launched or running, and write what the
ended jobs of both did; ``current --dry`` counts what the new label's injected side has not finished apart, under
``unfinished``. ``retry RUN`` takes the run of either side, and the two share the label's ceiling on outstanding jobs.
The topic is the delivered side's alone.

Another image for a label
-------------------------
``rapidpipe vpo image LABEL --image IMAGE`` replaces the image of the current label or the candidate
(:func:`replace_image`), a command of the candidate's form. Its ``--why`` is the operator's declaration that the
new image performs the same calculation, and says what that rests on; nothing checks it. A change that
cannot be declared so takes the candidate route.

The label's ``image_digest`` and ``job_definition`` become the new image's, and its ``why`` gains who, when,
the declaration and both digests. Jobs submitted later, a failed job's other try among them, run on the new
image; one submitted earlier ends on the image it was given, and each job's row names its own. Nothing made is
made again. What else on the label is tied to its image:

- its run's ``revision`` stays the code the run was made with. So a copy of the label takes the revision
  of the label's image from its job definition, and ``--set`` is judged by that (:meth:`Pipeline.copy_version`);
- its note ``kept_copy`` stays, as its run's ``[intake] reader`` does: a new image that is not known to read
  as much is refused, and one that reads more is used as the note says. So the note holds for the image replaced
  too, and an image gone back to is still known by it (:meth:`Pipeline._noted`);
- the second root follows from the store, so it stays: for a label that has one, an image not known to
  read it is refused. The one image known to is the one the command runs in;
- its calibration inputs stay named. Whether the new image honours the names is part of the declaration:
  an older one may ignore them, and is not refused for it.

What a label owes is one rule, :meth:`Record.eligible`'s: of the arrivals marked ``process`` and
those approved for it, one delivery a file set, its chosen one ("The approval"). Admission,
``backlog``, ``oldest_hours`` and ``current --dry`` all count from that, so a label whose chosen
delivery of a file set is finished owes nothing more for it. The current label is given all of it, so
a candidate made current goes on to what it was not approved for; ``current --dry`` counts that. A
candidate is given only the approved.

``did["candidate"]`` holds its ``label`` and ``run`` and, once it was given any arrival, the figures of
its work as the current label's (``states``, ``hours``, ``backlog``, ``oldest_hours`` and the rest).

The topic
---------
An image's alerts go to a given Kafka topic once, whichever
version makes them, and each label names its topic or none: ``processing_versions.topic``, which
the one send boundary reads for every packet set of the label's run
(:func:`rapidpipe.foundation.publish_kafka.route`), in place of the run's ``[kafka]`` topic. The
boundary keeps the once, by its record ``alert_sends``.

- A candidate has no topic, so it sends nothing while under test; a person may copy its sets to a
  topic they name (``rapidpipe publish --dataset LABEL --topic T``).
- ``rapidpipe vpo current LABEL`` gives the label a topic of its own, named for it (the settings'
  ``[topic] name``), ``--topic T`` another and ``--topic none`` none, and makes the topic where the
  cluster lacks it, as ``[topic]`` sizes it
  (:func:`rapidpipe.foundation.publish_kafka.make_topic`); ``--dry`` shows the topic and, as
  ``topic_made``, whether it would be made. An arrival after the move is sent once. The images
  the label has already are sent to a new topic, once each, by a sweep of its run (``rapidpipe
  publish --run N``): the packet sets made before the move were not sent when they were made. A
  label given the topic of another (``--topic``) does not send again an image that topic was sent.
  A topic that could not be made refuses the command, and no label is changed.
- The same command on the label that is current already changes its topic alone, and must name it.
- The first label, which a pass makes where there is none, has no topic: the record of sends is
  the pipeline database's and is emptied with it, so after a fresh start nothing here remembers
  what a topic was sent before, and sending starts when a person names the topic.
- No duty sends a set its own job did not: a failed or cut-off send, a set the gate let go later
  and every set made before a topic was named wait for a person's sweep. So each pass says, under
  ``sends`` and so in ``vpo status``, the current label's ``topic`` (``none`` for none) and how
  many of its official packet sets are ``unsent`` there, counting apart those ``cut_off`` (claimed,
  not completed, and past the send's settle window), those ``never_claimed`` (where a topic is
  named) and those that ``cannot_send`` (a cut-off claim whose own set is no longer official,
  which blocks the image until a person deletes the row named), with the first
  five such rows and their reasons
  (:func:`rapidpipe.foundation.publish_kafka.unsent`). A label that sends nothing therefore shows
  ``topic=none`` and its whole count. A database without the record's table makes ``unsent`` say
  so; the pass goes on.

The approval
------------
``rapidpipe vpo approve LABEL`` takes arrivals by ``--rule``, ``--program`` and ``--file-set`` (all
that are given must hold) and writes the label into their ``approved_for``. An arrival marked
``process`` may be approved, and one held by the rule ``first-version``, a later delivery, when that
rule is named and its copy is kept; the newest, where a file set has several. An arrival any other
rule holds is that rule's to change. An approval is for the candidate, never the current label, whose run already holds its choice.

**One delivery a file set and run.** An approval of another delivery than the one already approved
or admitted at the label is refused, whole.

**The chosen delivery.** A label has one chosen delivery of a file
set (:func:`one_delivery`): the one a person approved for it; else the one chosen for the label that
was current when it was made; else the first. The choice is the label's name in the delivery's
``approved_for``, and it is carried there: when the marker moves, the new label's name is written on
each held later delivery approved for the old one whose file set has none approved for the new
(:meth:`Record.carry`, before the move, finished or not), so a later delivery once chosen stays
chosen through every version after, and a retired candidate's choice, never the current label's, is
carried nowhere. Only a later delivery is carried
(:data:`HELD_LATER`): its approval is a person's decision to process it, which a hold rule written
afterwards does not undo. A first delivery needed no approval, so one approved while marked
``process`` and held since keeps its place at the label it was approved for alone: a hold rule
written after an approval applies to every later label, and no candidate is given it. A candidate follows the same rule before the move: approved by ``--program`` or
``--file-set`` with no ``--rule``, it is given the current label's held choice of a file set in place
of the first. A later delivery nobody approved stays held.

**Cut-off commands.** An approval writes its reason on the label first, then the approval in one
transaction: a command cut between them has approved nothing, and the same command run again
completes it. A marker move carries the old label's choices and moves the marker in one transaction
(:meth:`Record.move`): cut off, it has done neither, and no candidate is left holding approvals it
was not yet given the marker for.

**The copy a job reads.** A file set with a later delivery has more than one kept copy. An intake's
scope names the one chosen (``source``, the arrival's ``kept_url``) where the label's image reads
it. What it reads is on the label, ``calibration``'s ``kept_copy``:

- ``either``: the copy named, of either kind, the SOC's ASDF or RAPID's FITS conversion.
  Written when the label is made with the image of the code that
  makes it, its run's ``[intake] reader`` then ``kept``;
- ``named``: the copy named, FITS alone: a label whose image reads no ASDF;
- nothing: not known to read by name, so the newest, FITS alone.

A label made with another image (``--image DIGEST``, to go back) takes what an earlier label with
that image says, and nothing where none does; the reader is then ``kept-fits`` unless it is ``either``.
An arrival not yet taken in whose copy the label's image cannot read, an ASDF where it reads FITS
alone, or several copies where it reads the newest, gets no intake job: it is ``waiting``, with that
reason (:func:`unreadable`), and a candidate with a newer image takes it in.

``--dry`` says what the pass would make, admit and submit, and changes nothing.

``did``: ``label``, ``run`` (or, with no label yet, ``awaits``, the calibration inputs the first one
waits for), ``setup`` (what is awaited, empty when ready), ``admitted`` (this
pass), ``submitted`` (by stage), ``outstanding`` (jobs launched or running after it) and
``room``, ``injected`` (the injected side's own figures, where the label has one), ``recovered``
(when a cut-off pass left jobs), ``states`` (images by state),
``waiting_on`` (the waiting images by what they wait for: ``reference``, a copy the label's image cannot
read, ``kept asdf`` or ``several copies``, which only a label with a newer image ends, or, where there are any, the
replay's ``clock``), ``replay`` (at a label that replays its data: "Under the rule doubling"), ``sends`` (the current
label's alerts: "The topic"),
``spot`` (of a pass that asked the planner, where a Spot queue is named: "Spot"),
``retried``, ``refused`` (resubmissions Batch refused, when there are any), ``failed_on`` (failed images, by whether their own job or their reference failed),
``not_retried`` (failed images nothing will retry),
``failing`` (the failed images by reason, :mod:`rapidpipe.vpo.failing`; each one's full reason is its admissions row's),
``references`` (official, held, refused, failed), and for a label at ``doubling`` ``images`` (the planner's
count: ``searched``, those given a search whether or not it has ended, ``waiting`` for their generation, and ``not_searched`` by reason) and ``history``
(``owed``, the planner's count of history differences still to be made, those in work or failed among them;
``in_work``; ``failed``), the planner's counts left out of a pass that gave it only a part of the lane (a candidate's, while intakes are
in work) or nothing, ``hours`` (first sight to
finished products, admission to finished products and first sight to admission, each as
``n``, ``p50``, ``p90`` and ``max`` over finished images), ``backlog`` and ``oldest_hours``.

The backlog figure
------------------
``backlog`` is the number of arrivals eligible at the current label, neither finished nor ``not searched`` and still to be
worked: admitted or not, waiting, working, or failed and owed another try. A failed image nothing
will retry is in ``not_retried`` instead, a person's to read. ``oldest_hours`` is the age of the
backlog's oldest from its first sight. With no current label, every arrival marked process.
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime
import json
import os
import re
import tempfile
import tomllib
from pathlib import Path
from typing import Any, Callable, Iterator

from rapidpipe.foundation import generations
from rapidpipe.products import parameters, storage
from rapidpipe.products.storage import BROKEN_READ_NAMES
from rapidpipe.science import inputs, references
from rapidpipe.vpo import failing
from rapidpipe.vpo import settings as environments
from rapidpipe.vpo.store import Store

SETTINGS = Path(__file__).resolve().parents[1] / "settings" / "vpo-products.toml"
#: An image the reference rule does not search: see "Under the rule doubling".
NOT_SEARCHED = "not searched"
STATES = ("admitted", "waiting", "working", "finished", NOT_SEARCHED, "failed")
#: What an admitted image is on the injected side of a label at ``injected_at_second_pass`` while it has none: never
#: written, but what its row's empty ``injected_`` columns say ("Under the rule doubling").
NO_SIDE = "no injected side"
#: The ``injected_reason`` of one that has, until it is taken in there.
OWES_COPY = "its injected copy is not recorded yet"
#: Why an image waits that was taken at or after the clock of its label's replay ("Under the rule doubling").
AFTER_CLOCK = "taken after the replay's clock"
#: The states an image ends in, its work done.
DONE = ("finished", NOT_SEARCHED)
#: What an ``admissions`` row says of an image, and with ``injected_`` before it, of it on the label's injected side.
ADMISSION = ("admitted_at", "state", "reason", "finished_at")
WHO = "rapidpipe-vpo-products"
PENDING = ("launched", "running")
#: The start of a failed image's reason when what failed is its field's reference, not a job of its own.
ON_REFERENCE = "reference job "
#: What sets one failed image's reason apart from another's that failed the same way: its job, its field and filter.
_WHICH = re.compile(r"^(\w+) job \d+(?: of field \S+ filter \S+)?: ")
#: The start of the ``refusal`` of a job whose submission cannot be told either way; it is not planned again.
UNKNOWN = "SubmissionUnknown: "
#: The ``refusal`` of a job that failed for a passing cause: a broken read from S3, whatever its exit
#: code, or a container that ended without recording itself (``loop.reconcile``'s reason).
PASSING = re.compile(rf"(?:{'|'.join(BROKEN_READ_NAMES)}): |Batch ")
#: How many times a job that failed for a passing cause is submitted beyond its first.
EXTRA_TRIES = 1


class Refused(RuntimeError):
    """Batch did not take a failed job's resubmission; the row is failed again, under the error named here."""

#: How old a row must be, and may be, for Batch's not listing its job to show there was none, in
#: seconds: Batch documents no delay before a job is listed, and keeps an ended one at least 7 days.
LISTED = (120, 7 * 86400)
#: The rule of ``vpo-arrivals.toml`` that holds a file set's later deliveries, which a person may approve.
LATER = "first-version"
#: An arrival ``a`` that is held and is not its file set's first delivery (the earliest first sight, then
#: delivery, as the ``arrivals`` duty has it): the only kind a label's choice is carried by. A first
#: delivery needed no approval to be processed, so a hold written after one was given ends it at the
#: next label; a later delivery's approval is a person's decision and stands over a later hold.
HELD_LATER = ("(a.mark <> 'process' AND EXISTS (SELECT 1 FROM arrivals f WHERE f.file_set = a.file_set"
              " AND (f.first_seen, f.delivered) < (a.first_seen, a.delivered)))")
#: Why a first delivery is not approved: the candidate follows the current label's choice.
OTHER = "the current label was given another delivery of it, which is approved by --program or --file-set without --rule"
#: The reason an image is not taken in while its label's image cannot be told which kept copy to read.
SEVERAL = "several copies of it are kept and the label's image reads the newest, chosen or not: not taken in"
#: The reason while its label's image reads only the FITS copies and the copy kept is the SOC's ASDF.
ASDF_KEPT = "its kept copy is the SOC's ASDF and the label's image reads only FITS copies: not taken in"


#: The working stores a label's products may be in: see "The store and the root".
STORES = ("flight-kept", "flight-expiring", "other-kept", "other-expiring")
#: The expiring store beside each kept one.
TWINS = {"flight-kept": "flight-expiring", "other-kept": "other-expiring"}
#: The store of a label's injected side, by the label's: see "The injected side".
INJECTED_STORES = {"flight-kept": "other-kept", "flight-expiring": "other-expiring"}
#: A label is one component of an S3 key, and not one that holds the SOC's copies, the duties' store or the injected copies.
LABEL = re.compile(r"(?!(?:l2|soc|injected)$)[A-Za-z0-9][A-Za-z0-9._-]*")

#: The start of the ``refusal`` of an import that met an input other than the label named.
CHANGED = f"{references.ChangedInput.__name__}: "


class Awaited(ValueError):
    """Calibration inputs a label would name are not there; ``inputs`` says which, a line each."""

    def __init__(self, missing: list[str]):
        super().__init__("not there to be named: " + "; ".join(missing))
        self.inputs = missing


def check_place(label: str, store: str | None) -> None:
    """Refuse a new label whose products could not be put under a root of its own: "The store and the root"."""
    if store not in STORES:
        raise ValueError(f"{store!r} is not a store: name one of {', '.join(STORES)}")
    if not LABEL.fullmatch(label):
        raise ValueError(f"{label!r} cannot be a label: it names a directory of its store, so letters, digits, '.', '_' and"
                         " '-', and none of l2, soc and injected")


def injected_side(version: dict) -> dict | None:
    """The injected side of the label ``version``, as a version the planner takes: the label's own fields but for
    its run, that run's dataset, survey, settings and stop, its store, and no topic, with ``side`` ``injected`` and the
    label's own dataset and run as ``delivered_dataset`` and ``delivered_run``. None for a label with none. See "The injected side"."""
    if version.get("injected_run") is None:
        return None
    return {**version, **{k: version[f"injected_{k}"] for k in ("run", "dataset", "survey", "settings", "stopped")},
            "store": INJECTED_STORES[version["store"]], "topic": None, "injected_run": None, "side": "injected",
            "delivered_dataset": version["dataset"], "delivered_run": version["run"]}


def sides(version: dict) -> list[dict]:
    """The label ``version`` and, where it has one, its injected side."""
    return [v for v in (version, injected_side(version)) if v is not None]


def of_side(rows: list[dict], side: dict) -> list[dict]:
    """The arrivals ``rows`` of a label, each with its admission, as the label's ``side`` has them: as they are for the
    delivered side, and with the ``injected_`` fields in the place of the delivered side's for the injected one, the
    ``state`` of an admitted one that has none there :data:`NO_SIDE`."""
    if side.get("side") != "injected":
        return rows
    late = generations.injected_at_second_pass(side.get("settings") or {})

    def there(row: dict) -> dict:
        said = {k: row.get(f"injected_{k}") for k in ADMISSION}
        none = late and row.get("admitted_at") and said["state"] is None and said["reason"] is None
        return {**row, **said, **({"state": NO_SIDE} if none else {})}
    return [there(r) for r in rows]


def has_side(admission: str, run: str) -> str:
    """In SQL, whether the arrival of an ``admissions`` row has an injected side at its label, by the row's alias and
    that of the label's ``runs`` row: what :func:`of_side` says of it with :data:`NO_SIDE`."""
    return (f"({admission}.injected_state IS NOT NULL OR {admission}.injected_reason IS NOT NULL OR NOT"
            f" coalesce(({run}.settings #>> '{{reference,generations,injected_at_second_pass}}')::boolean, false))")


def _runs(version: dict) -> dict[str, int]:
    """The label's ``run``, and its ``injected_run`` where it has one, as a command or a pass names them."""
    return {k: version[k] for k in ("run", "injected_run") if k == "run" or version.get(k) is not None}


def doubling(version: dict) -> bool:
    """Whether the label ``version``'s run builds its references in generations: "Under the rule doubling"."""
    return generations.rule_of(version.get("settings") or {}) == generations.DOUBLING


def replaying(version: dict) -> bool:
    """Whether the label ``version``'s run replays its data in steps of observing time: "Under the rule doubling"."""
    return generations.replay_step(version.get("settings") or {}) > 0


def load_settings(name: str | None = None) -> dict:
    """The duty's settings with the first label of the environment's settings file, or of the one named;
    refused when a bound is missing or under 1."""
    body = tomllib.loads(SETTINGS.read_text()) | environments.load(name)["first_label"]
    for part, where in ((body, ""), (body.get("candidate", {}), "[candidate] ")):
        for key in ("admit_per_pass", "max_outstanding"):
            if int(part.get(key, 0)) < 1:
                raise ValueError(f"{SETTINGS}: {where}{key} must be 1 or more")
    return body


# --- what a pass decides, from its arguments alone -------------------------------------------------

def choose(rows: list[dict], admitted: set[tuple], label: str, bound: int) -> list[dict]:
    """The arrivals to admit: of ``rows`` (``file_set``, ``delivered``, ``first_seen``, ``mark``,
    ``approved_for``), those marked ``process`` or approved for ``label`` and not in ``admitted``
    (``(file_set, delivered)``), in order of first sight, delivery and name, at most ``bound``. One
    delivery a file set: none where one is admitted already, the approved one where there is one,
    else the first met."""
    taken = {f for f, _ in admitted}
    chosen = {r["file_set"] for r in rows if label in (r.get("approved_for") or [])}
    out = []
    for row in sorted(rows, key=lambda r: (r["first_seen"], r["delivered"], r["file_set"])):
        approved = label in (row.get("approved_for") or [])
        if row["file_set"] in taken or not (approved or (row["mark"] == "process" and row["file_set"] not in chosen)):
            continue
        if len(out) == bound:
            break
        out.append(row)
        taken.add(row["file_set"])
    return out


def one_delivery(rows: list[dict], label: str, carrying: str | None = None) -> list[dict]:
    """Of the arrivals ``rows``, each file set's chosen delivery at ``label`` and no other: the one
    admitted under it; else the one approved for it; else, with ``carrying``, the held later
    delivery (``held_later``, :data:`HELD_LATER`) approved for that label, which a label made
    current takes from the one it follows (:meth:`Record.carry`); else the first, the one marked
    ``process``. A row that is none of these, a first delivery approved for ``carrying`` and since
    held, is nobody's choice and is left out. See "The approval"."""
    def rank(row: dict) -> int | None:
        approved = row.get("approved_for") or []
        if row.get("admitted_at"):
            return 0
        if label in approved:
            return 1
        if carrying in approved and row.get("held_later"):
            return 2
        return 3 if row["mark"] == "process" else None
    ranked = [(rank(r), r) for r in rows]
    best: dict[str, int] = {}
    for at, row in ranked:
        if at is not None:
            best[row["file_set"]] = min(best.get(row["file_set"], 3), at)
    return [r for at, r in ranked if at is not None and at == best[r["file_set"]]]


def states(admitted: list[str], jobs: list[dict], l2: dict, refs: dict, held: dict,
           unplanned: str = "planned once no intake of the run is pending",
           searches: dict | None = None, later: frozenset[str] = frozenset()) -> dict[str, tuple]:
    """Each admitted file set's ``(state, reason, finished_at, job)``, ``job`` the failed job a
    ``failed`` one waits on, else None.

    ``jobs`` are the run's (``id``, ``stage``, ``state``, ``scope``, ``refusal``, ``ended``);
    ``l2`` the dataset's official L2 rows by the stem their intake read, each ``(key, field)``
    with ``key`` ``(expid, sca, fid)``; ``refs`` the official references by ``(field, fid)``;
    ``held`` the planner's reasons for references it holds, by ``(field, fid)``; ``unplanned`` when one
    neither held nor planned will be; ``searches``, for a run at ``doubling``, what each official L2 row is
    searched against by its key (``loop.image_searches``), which then says what ``refs`` says at ``once``:
    whether the image has a reference. A job never submitted (``loop.never_submitted``) is no job of its
    image's chain, nor is a history difference, nor one refused because its reference covers too little of the
    frame (``loop.coverage_refused``): the image is then what ``searches`` says, not searched. ``later`` are the file
    sets taken after the clock of the run's replay, which wait for it (:data:`AFTER_CLOCK`)."""
    from rapidpipe.foundation.loop import coverage_refused, never_submitted
    latest: dict[tuple, dict] = {}
    for job in sorted((j for j in jobs if not never_submitted(j)), key=lambda j: j["id"]):
        scope = job["scope"]
        if job["stage"] == "intake":
            latest["intake", scope["file"]] = job
        elif job["stage"] in ("difference", "packet"):
            if scope.get("purpose") == generations.HISTORY or coverage_refused(job, "difference"):
                continue
            latest[job["stage"], (int(scope["expid"]), int(scope["sca"]), int(scope["fid"]))] = job
        elif job["stage"] == "reference":
            latest["reference", (int(scope["field"]), int(scope["fid"]))] = job

    def bad(job: dict) -> bool:
        return job["state"] == "failed" or (job["state"] == "published" and bool(job.get("refusal")))

    def failed(job: dict) -> tuple:
        return "failed", f"{job['stage']} job {job['id']}: {job.get('refusal') or 'failed'}", None, job["id"]

    out = {}
    for stem in admitted:
        intake = latest.get(("intake", stem))
        if intake is None:
            out[stem] = ("admitted", "not yet taken in", None, None)
            continue
        if bad(intake):
            out[stem] = failed(intake)
            continue
        if intake["state"] != "published" or stem not in l2:
            out[stem] = ("working", f"intake job {intake['id']} {intake['state']}", None, None)
            continue
        key, field = l2[stem]
        packet, difference = latest.get(("packet", key)), latest.get(("difference", key))
        search = None if searches is None else searches[key]
        if packet is not None and packet["state"] == "published" and not packet.get("refusal"):
            out[stem] = ("finished", None, packet["ended"], None)
        elif packet is not None and bad(packet):
            out[stem] = failed(packet)
        elif packet is not None:
            out[stem] = ("working", f"packet job {packet['id']} {packet['state']}", None, None)
        elif difference is not None and bad(difference):
            out[stem] = failed(difference)
        elif difference is not None:
            out[stem] = ("working", f"difference job {difference['id']} {difference['state']}"
                         + ("; its packet job next" if difference["state"] == "published" else ""), None, None)
        elif stem in later:
            out[stem] = ("waiting", AFTER_CLOCK, None, None)
        elif search is not None and search.state == generations.NOT_SEARCHED:
            out[stem] = (NOT_SEARCHED, search.reason, None, None)
        elif search is not None and search.state == generations.SEARCH:
            out[stem] = ("working", f"generation {search.n} of field {field} built; its difference job next", None, None)
        elif search is None and (field, key[2]) in refs:
            out[stem] = ("working", f"reference of field {field} official; its difference job next", None, None)
        else:
            reference = latest.get(("reference", (field, key[2])))
            if search is not None and reference is not None and (
                    coverage_refused(reference) or (reference["state"] == "published" and not bad(reference))):
                reference = None        # an earlier generation, built or passed over: not what the image waits for
            if reference is not None and coverage_refused(reference):
                why = (f"reference job {reference['id']} refused with {len(reference['frames'])} frames"
                       f" ({reference['refusal']}): planned again once the reference rule gives it a frame it did not have")
            elif reference is not None and bad(reference):
                out[stem] = ("failed", f"{ON_REFERENCE}{reference['id']} of field {field} filter {key[2]}:"
                             f" {reference.get('refusal') or 'failed'}", None, reference["id"])
                continue
            elif (field, key[2]) in held:
                why = f"held by the planner: {held[field, key[2]]}"
            elif reference is not None:
                why = f"reference job {reference['id']} {reference['state']}"
            else:
                missing = ("no reference" if search is None else "its delivered twin not taken in" if search.n is None
                           else f"generation {search.n} not built")
                why = f"{missing} yet: {unplanned}"
            out[stem] = ("waiting", f"field {field} filter {key[2]}: {why}", None, None)
    return out


def history(jobs: list[dict], l2: dict, refs: dict, differences: dict) -> dict:
    """What a run at ``doubling`` has of history: how many history differences are ``in_work`` and have
    ``failed``, and ``waits``, the failed jobs that hold any, each with the file sets whose history it holds.

    ``jobs``, ``l2`` and ``refs`` are :func:`states`'s and ``differences`` the snapshot's. A failed history
    difference counts while it is its image's latest difference and against its tile's official reference,
    since the planner makes another against a newer one, and not when it was refused for its coverage; a failed reference, for any cause but coverage,
    while it is its tile's latest."""
    from rapidpipe.foundation.loop import coverage_refused, never_submitted
    stems = {key: (stem, field) for stem, (key, field) in l2.items()}
    on_tile: dict[tuple, set[str]] = {}
    for key, (stem, field) in stems.items():
        on_tile.setdefault((field, key[2]), set()).add(stem)
    latest: dict[tuple, dict] = {}
    for job in sorted((j for j in jobs if not never_submitted(j)), key=lambda j: j["id"]):
        scope = job["scope"]
        if job["stage"] == "difference":
            latest["difference", (int(scope["expid"]), int(scope["sca"]), int(scope["fid"]))] = job
        elif job["stage"] == "reference":
            latest["reference", (int(scope["field"]), int(scope["fid"]))] = job
    out: dict[str, Any] = {"in_work": 0, "failed": 0, "waits": {}}
    for (stage, key), job in latest.items():
        ended_badly = job["state"] == "failed" or (job["state"] == "published" and bool(job.get("refusal")))
        if stage == "reference":
            if ended_badly and not coverage_refused(job):
                out["waits"][job["id"]] = on_tile.get(key, set())
            continue
        made = differences.get(job["id"])
        if made is None or made.purpose != generations.HISTORY:
            continue
        stem, field = stems[key]
        if job["state"] in PENDING:
            out["in_work"] += 1
        elif ended_badly and not coverage_refused(job, "difference") and made.reference == refs.get((field, key[2])):
            out["failed"] += 1
            out["waits"][job["id"]] = {stem}
    return out


def _spread(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    v = sorted(values)

    def at(q: float) -> float:
        return round(v[min(len(v) - 1, int(q * (len(v) - 1) + 0.5))], 2)
    return {"n": len(v), "p50": at(0.5), "p90": at(0.9), "max": round(v[-1], 2)}


def figures(rows: list[dict], now: datetime.datetime, owed: frozenset[str] = frozenset()) -> dict:
    """``states``, ``waiting_on`` (the waiting ones by what for, read from each one's recorded reason:
    a copy its label's image cannot read, :data:`ASDF_KEPT` or :data:`SEVERAL`, the replay's clock,
    :data:`AFTER_CLOCK`, else its field's reference), ``failed_on`` (the failed ones, by whose job failed), ``not_retried`` (the failed
    ones not in ``owed``, the file sets whose failed job is still to be tried again), ``failing``
    (the failed ones by reason, the job and field that tell one from another left out), ``hours``,
    ``backlog`` and ``oldest_hours`` from the eligible arrivals, each with ``first_seen`` and, once
    admitted, ``admitted_at``, ``state``, ``reason`` and ``finished_at``."""
    def h(a, b):
        return (a - b).total_seconds() / 3600
    done = [r for r in rows if r.get("state") == "finished" and r.get("finished_at")]
    def lost(row):
        return row.get("state") == "failed" and row["file_set"] not in owed
    left = [r for r in rows if r.get("state") not in (*DONE, NO_SIDE) and not lost(r)]
    counts = {s: sum(1 for r in rows if r.get("state") == s) for s in (*STATES, NO_SIDE)}
    for rare in (NOT_SEARCHED, NO_SIDE):    # a label whose rules give it none is not told of it
        if not counts[rare]:
            del counts[rare]
    counts["not admitted"] = sum(1 for r in rows if r.get("state") is None)
    on_reference = sum(1 for r in rows if r.get("state") == "failed" and (r.get("reason") or "").startswith(ON_REFERENCE))
    waits = [r.get("reason") for r in rows if r.get("state") == "waiting"]
    named = {"kept asdf": waits.count(ASDF_KEPT), "several copies": waits.count(SEVERAL),
             **({"clock": n} if (n := waits.count(AFTER_CLOCK)) else {})}
    return {"states": counts,
            "waiting_on": {**named, "reference": len(waits) - sum(named.values())},
            "failed_on": {"own job": counts["failed"] - on_reference, "reference": on_reference},
            "not_retried": sum(map(lost, rows)),
            "failing": failing.summary(_WHICH.sub(r"\1: ", r.get("reason") or "") for r in rows if r.get("state") == "failed"),
            "hours": {"sight_to_products": _spread([h(r["finished_at"], r["first_seen"]) for r in done]),
                      "admission_to_products": _spread([h(r["finished_at"], r["admitted_at"]) for r in done]),
                      "sight_to_admission": _spread([h(r["admitted_at"], r["first_seen"]) for r in rows
                                                     if r.get("admitted_at")])},
            "backlog": len(left),
            "oldest_hours": round(max(h(now, r["first_seen"]) for r in left), 1) if left else None}


def run(record: Any, planner: Any, settings: dict, dry: bool, now: datetime.datetime | None = None) -> dict:
    """One pass against ``record`` (the record's tables: :class:`Record`, or a test's stand-in) and
    ``planner`` (the pipeline: :class:`Pipeline`, or a test's): see the module's text."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    version = record.current()
    if version is None:
        if "label" not in settings:
            return {"label": None, "no_label": "the environment's settings name no first label", **figures([], now)}
        try:
            made, awaits = planner.make(settings, dry), []
        except Awaited as missing:
            awaits = missing.inputs
        if awaits or dry:
            rows = record.eligible(settings["label"])
            return {"label": None, **({"awaits": awaits} if awaits else {"would_make": settings["label"]}), **figures(rows, now)}
        version = record.make_current(made)
    label = version["label"]
    refused: list[dict] = []             # the resubmissions Batch refused in this pass, every lane's
    did: dict[str, Any] = {"label": label, **_runs(version),
                           **_lane(record, planner, version, settings, dry, now, refused)}
    did["sends"] = planner.sends(version)
    behind = [(version, did, settings, False)]
    candidate = record.candidate()
    if candidate is not None:
        did["candidate"] = {"label": candidate["label"], **_runs(candidate)}
        if candidate.get("stopped"):
            did["candidate"]["stopped"] = str(candidate["stopped"])
        elif approved_only(record.eligible(candidate["label"]), candidate["label"]):
            did["candidate"].update(_lane(record, planner, candidate, settings["candidate"], dry, now, refused, batch=True))
            behind.append((candidate, did["candidate"], settings["candidate"], True))
    for label, done, bounds, batch in behind:
        clocks = {"clocks": done.pop("clocks")} if "clocks" in done else {}     # for the injected side, and no figure of the line
        side = injected_side(label)
        if side is not None:
            done["injected"] = _behind(record, planner, side, bounds, dry, now, refused, batch,
                                       done["room"] - sum(done["submitted"].values()) - len(done["retried"]),
                                       {**done["replay"], **clocks} if "replay" in done else None)
    return did


def _behind(record: Any, planner: Any, side: dict, bounds: dict, dry: bool, now: datetime.datetime, refused: list[dict],
            batch: bool, room: int, replay: dict | None) -> dict:
    """The lane of a label's injected ``side``, in the ``room`` its delivered side left and at its ``replay``. An error in it ends this lane
    alone, said under ``error``: the pass's other lanes and its line stand."""
    if side.get("stopped"):
        return {"stopped": str(side["stopped"])}
    try:
        return _lane(record, planner, side, bounds, dry, now, refused, batch, room, replay)
    except Exception as exc:  # noqa: BLE001 - whatever it is, it is not the delivered side's
        return {"error": failing.cut(f"{type(exc).__name__}: {exc}", 300)}


def approved_only(rows: list[dict], label: str) -> list[dict]:
    """A candidate's share of the arrivals eligible at ``label``: those approved for it, or admitted."""
    return [r for r in rows if r.get("admitted_at") or label in (r.get("approved_for") or [])]


def names_copy(version: dict) -> bool:
    """Whether the label's image reads the kept copy an intake's scope names: see "The approval"."""
    return (version.get("calibration") or {}).get("kept_copy") in ("named", "either")


def unreadable(record: Any, version: dict, rows: list[dict], stems: list[str]) -> dict[str, str]:
    """Of ``stems``, those whose chosen copy the label's image cannot read, or cannot be told to, each
    with the reason; ``rows`` are the lane's arrivals, one delivery a file set. See "The approval"."""
    barred = {} if names_copy(version) else dict.fromkeys(record.several_kept(stems), SEVERAL)
    if (version.get("calibration") or {}).get("kept_copy") != "either":
        asdf = {r["file_set"] for r in rows if (r.get("kept_url") or "").endswith(".asdf")}
        barred |= dict.fromkeys(asdf & set(stems), ASDF_KEPT)
    return barred


def _lane(record: Any, planner: Any, version: dict, bounds: dict, dry: bool, now: datetime.datetime,
          refused: list[dict], batch: bool = False, spare: int | None = None, replay: dict | None = None) -> dict:
    """Admit, submit and record one lane of a pass, the current label's work, the candidate's or
    that of the injected side of either: the arrivals eligible at ``version``'s label, admitted at its run within ``bounds``
    (``admit_per_pass``, ``max_outstanding``). With ``batch``, a candidate's work, only the approved
    are taken, the planner is given only the admitted stems that await their intake while any does,
    of which it then makes the intakes alone, and the room under ``max_outstanding`` replaces the
    run's per-pass limit. ``refused`` is
    the pass's list of resubmissions Batch refused, the earlier lane's in it and this lane's added:
    after the first no lane resubmits anything more ("A failed job"). For an injected side ``spare`` is the
    room its delivered side left in this pass, and its arrivals are those admitted at the label, each
    with its injected copy in the place of its kept one: those that have one are taken in, all of them
    ("The injected side"); ``replay`` is its delivered side's, whose clock it is read by."""
    key, injected = version["label"], version.get("side") == "injected"
    did: dict[str, Any] = {}
    before = len(refused)
    recovered = planner.recover(version, dry)
    if recovered:
        did["recovered"] = recovered

    def eligible() -> list[dict]:
        found = record.eligible(key)
        if injected:
            copies = record.copies(key, version["injected"])
            return of_side([{**r, "kept_url": copies.get((r["file_set"], r["delivered"]))} for r in found if r.get("admitted_at")],
                           version)
        return approved_only(found, key) if batch else found
    rows = eligible()
    wanted = sorted({r["filter"] for r in rows if r.get("filter")})
    did["setup"] = planner.setup(version, wanted, dry or spare == 0) if rows or not injected else []
    new = []
    if not did["setup"]:
        admitted = {(r["file_set"], r["delivered"]) for r in rows if r.get("admitted_at")}
        new = ([r for r in rows if r["kept_url"] and not r.get("admitted_at") and r["state"] != NO_SIDE] if injected
               else choose(rows, admitted, key, int(bounds["admit_per_pass"])))
        if not dry and new:
            (record.take if injected else record.admit)(key, new, now)
    did["admitted"] = len(new)
    stems = sorted({r["file_set"] for r in rows if r.get("admitted_at")} | {r["file_set"] for r in new})
    barred = unreadable(record, version, rows, stems)
    unread = set(planner.awaiting_intake(version, sorted(barred)) if barred else ())
    ready = [s for s in stems if s not in unread]
    # an injected side's references are given, so none can be planned from part of a batch
    asked = (planner.awaiting_intake(version, ready) or ready) if batch and ready and not injected else ready
    part = asked != ready               # the stems that awaited their intake at this read: the planner reads again, later
    sources = {r["file_set"]: r["kept_url"] for r in [*(r for r in rows if r.get("admitted_at")), *new]
               if r.get("kept_url")} if names_copy(version) else {}
    outstanding = planner.outstanding(version)
    beside = sum(map(planner.outstanding, sides(version)[1:]))         # the jobs of its injected side
    room = spare if injected else max(0, int(bounds["max_outstanding"]) - outstanding - beside)
    again = set(stems) - set(barred)

    def to_retry(jobs: list[dict]) -> set[int]:
        return planner.owed(version, jobs, again)
    counts = (planner.submit(version, asked, room, int(bounds["admit_per_pass"]), dry, batch, sources, to_retry, refused,
                             intakes_only=part)
              if asked and not did["setup"] else {})
    again_from_spot = counts.get("retried", [])
    did["submitted"] = counts.get("submitted", {})
    did["outstanding"] = outstanding + sum(did["submitted"].values())
    did["room"] = room
    if "spot" in counts:
        did["spot"] = counts["spot"]
    if replaying(version) and replay is None:
        replay = None if part else counts.get("replay")       # a pass given a part of the lane knows a part of the sky
        if replay is not None and "clocks" in counts:
            replay = {**replay, "clocks": counts["clocks"]}
        elif replay is None or generations.replay_areas(version["settings"]):
            replay = planner.replay(version)

    def look() -> dict[str, tuple]:
        found = planner.states(version, stems, counts.get("held", []), **({"replay": replay} if replay else {}))
        return {f: ("waiting", barred[f], None, None) if f in unread and v[0] == "admitted" else v for f, v in found.items()}
    found = look()
    past = planner.history(version) if doubling(version) else None
    retried, left = _retry(planner, version, found, room - sum(did["submitted"].values()) - len(again_from_spot), dry,
                           barred=barred, refused=refused, waits=past and past["waits"])
    did["retried"] = again_from_spot + retried
    if refused[before:]:
        did["refused"] = refused[before:]
    did["outstanding"] += len(did["retried"])
    owed = frozenset(f for f, v in found.items() if v[3] in left["owed"])
    if not dry:
        if retried or refused[before:]:
            found = look()
            past = past and planner.history(version)
        record.update(key, {f: v[:3] for f, v in found.items()}, now, **({"injected": True} if injected else {}))
        rows = eligible()
        did["references"] = planner.references(version, counts.get("held", []))
    else:
        for r in new:
            r["admitted_at"], r["state"] = now, "admitted"
    if replay:
        did["replay"] = {"clock": replay["clock"], "present": replay["present"],
                         "after": sum(v[1] == AFTER_CLOCK for v in found.values())}
        if not injected and "clocks" in replay:
            did["clocks"] = replay["clocks"]
    if past is not None:
        whole = not part and "images" in counts              # else the planner was given a part of the lane, or nothing
        did.update({"images": counts["images"]} if whole else {})
        if whole and not dry and injected_side(version) and counts.get("injected_side"):
            record.owe_copies(key, counts["injected_side"])
        did["history"] = {**({"owed": counts["history_owed"]} if whole else {}), "in_work": past["in_work"], "failed": past["failed"]}
    return {**did, **figures(rows, now, owed)}


def _retry(planner: Any, version: dict, found: dict[str, tuple], room: int, dry: bool,
           named: list[int] | None = None, barred: dict[str, str] | None = None,
           refused: list[dict] | None = None, waits: dict[int, set[str]] | None = None) -> tuple[list[dict], dict]:
    """Submit again the failed jobs of ``version``'s run that are owed it, at most ``room``, or
    those of ``named``: see the module's text, "A failed job". ``found`` are the states of the lane's
    admitted arrivals and ``barred`` those whose intake is never repeated, with the reason
    (:func:`unreadable`). Returns those submitted (those that would be, with ``dry``)
    and the rest as ``{"owed": ids still to be tried, "why": {id: the reason not}}``. A resubmission
    Batch refuses (:class:`Refused`) is added to ``refused`` where a list is given, the duty's, and
    while that list holds any, from this lane or an earlier one of the pass, nothing more is
    resubmitted: the jobs left are still owed, their try unspent. Without a list, a person's
    command, the refusal is raised. ``waits`` are the failed jobs an image's history waits on, each with
    the images (:func:`history`), for a run that has any."""
    waiting: dict[int, set[str]] = {job: set(stems) for job, stems in (waits or {}).items()}
    for stem, state in found.items():
        if state[3] is not None:
            waiting.setdefault(state[3], set()).add(stem)
    done, why, owed = [], {}, set()
    jobs = planner.job_rows(version, sorted(waiting) if named is None else named)
    asked = [j["job"] for j in jobs if j["state"] == "failed" and (named or j["exit_code"] == 75 or PASSING.match(j["cause"]))]
    active = planner.active(version, asked) if asked else set()
    for job in jobs:
        n = job["job"]
        if job["stopped"]:
            why[n] = "its run is stopped"
        elif job["state"] != "failed":
            why[n] = f"it is {job['state']}, not failed"
        elif n not in waiting:
            why[n] = "no unfinished image waits on it"
        elif job["stage"] == "intake" and (held := waiting[n] & set(barred or {})):
            why[n] = barred[min(held)]
        elif n in active:                       # Batch's own repeat of an exit 75, or an end not yet known
            why[n] = "Batch has not ended it"
            owed.add(n)
        elif named is None and not PASSING.match(job["cause"]):
            why[n] = "its cause is not a passing one"
        elif named is None and job["tries"] >= EXTRA_TRIES:
            why[n] = "it has had its other try"
        elif len(done) >= room:
            why[n] = "no room under the ceiling on outstanding jobs"
            owed.add(n)
        elif refused:                           # one spell of refusals spends one job's try, not every owed job's
            why[n] = "Batch refused a resubmission earlier in this pass: left, its try unspent, for the next"
            owed.add(n)
        else:
            try:
                taken = dry or planner.resubmit(version, n, job["stage"])
            except Refused as exc:
                if refused is None:
                    raise
                refused.append({"job": n, "stage": job["stage"], "refusal": str(exc)})
                why[n] = "Batch refused its resubmission"
                continue
            if taken:
                done.append({k: job[k] for k in ("job", "stage", "cause", "tries")})
            else:
                why[n] = "it is no longer failed"
    return done, {"owed": owed, "why": why}


# --- the record's tables ------------------------------------------------------------------------

class Record:
    """The arrivals record and the version's own tables, ``processing_versions``, ``runs`` and
    ``admissions``, on ``conn``. Each write commits."""

    def __init__(self, conn: Any):
        self.conn = conn

    def _rows(self, sql: str, params: tuple = ()) -> list[dict]:
        conn = self.conn
        with conn.cursor() as cur:
            cur.execute(sql, params)
            names = [d[0] for d in cur.description]
            found = [dict(zip(names, r)) for r in cur.fetchall()]
        conn.commit()                    # a read leaves no transaction open across the pass's Batch calls
        return found

    def _version(self, current: bool) -> dict | None:
        found = self._rows("SELECT v.label, v.run, v.job_definition, v.image_digest, v.calibration, v.topic, v.store, v.injected, v.injected_run,"
                           " r.dataset, r.survey, r.settings, r.stopped, i.dataset AS injected_dataset, i.survey AS injected_survey,"
                           " i.settings AS injected_settings, i.stopped AS injected_stopped"
                           " FROM processing_versions v JOIN runs r ON r.id = v.run LEFT JOIN runs i ON i.id = v.injected_run"
                           f" WHERE v.current_since IS {'NOT ' if current else ''}NULL AND v.retired_at IS NULL")
        return found[0] if found else None

    def current(self) -> dict | None:
        return self._version(True)

    def candidate(self) -> dict | None:
        return self._version(False)

    def labels(self) -> set[str]:
        return {r["label"] for r in self._rows("SELECT label FROM processing_versions")}

    def _insert(self, version: dict, current: bool, who: str) -> None:
        from psycopg2.extras import Json
        with self.conn.cursor() as cur:
            cur.execute("INSERT INTO processing_versions (label, run, made_by, why, current_since, job_definition,"
                        f" image_digest, calibration, store, injected, injected_run) VALUES (%s, %s, %s, %s,"
                        f" {'now()' if current else 'NULL'}, %s, %s, %s, %s, %s, %s)",
                        (version["label"], version["run"], who, version["why"], version["job_definition"],
                         version["image_digest"], Json(version["calibration"]), version["store"], version.get("injected"),
                         version.get("injected_run")))
        self.conn.commit()

    def make_current(self, version: dict) -> dict:
        self._insert(version, True, WHO)
        return self.current()

    def make_candidate(self, version: dict, who: str) -> dict:
        self._insert(version, False, who)
        return self.candidate()

    def _write(self, *statements: tuple[str, tuple]) -> None:
        """The statements in one transaction, each changing exactly one label; else none is made."""
        try:
            with self.conn.cursor() as cur:
                for sql, params in statements:
                    cur.execute(sql, params)
                    if cur.rowcount != 1:
                        raise ValueError("the labels are not as they were read: nothing changed")
        except BaseException:
            self.conn.rollback()
            raise
        self.conn.commit()

    def note(self, label: str, text: str) -> None:
        """Add a line to the label's ``why``."""
        self._write(("UPDATE processing_versions SET why = why || E'\\n' || %s WHERE label = %s", (text, label)))

    def move(self, old: str, new: str, text: str, topic: str | None) -> int:
        """Give the candidate ``new`` the choices of the current label ``old`` (:meth:`carry`), close
        ``old`` and make ``new`` current, its alerts going to ``topic`` (None: nowhere), in one
        transaction: all of it or none. How many choices were carried."""
        try:
            carried = self.carry(old, new)
        except BaseException:
            self.conn.rollback()
            raise
        self._write(("UPDATE processing_versions SET retired_at = now(), why = why || E'\\n' || %s"
                     " WHERE label = %s AND current_since IS NOT NULL AND retired_at IS NULL", (text, old)),
                    ("UPDATE processing_versions SET current_since = now(), topic = %s, why = why || E'\\n' || %s"
                     " WHERE label = %s AND current_since IS NULL AND retired_at IS NULL", (topic, text, new)))
        return carried

    def send_to(self, label: str, topic: str | None, text: str) -> None:
        """Give the current label ``label`` the topic ``topic`` (None: nowhere)."""
        self._write(("UPDATE processing_versions SET topic = %s, why = why || E'\\n' || %s"
                     " WHERE label = %s AND current_since IS NOT NULL AND retired_at IS NULL", (topic, text, label)))

    def replace_image(self, version: dict, made: dict, text: str) -> None:
        """Give the label ``version``, open and on the image it was read with, the image of ``made``."""
        self._write(("UPDATE processing_versions SET image_digest = %s, job_definition = %s, why = why || E'\\n' || %s"
                     " WHERE label = %s AND image_digest = %s AND retired_at IS NULL",
                     (made["image_digest"], made["job_definition"], text, version["label"], version["image_digest"])))

    def retire(self, label: str, text: str) -> None:
        """Close the candidate ``label``."""
        self._write(("UPDATE processing_versions SET retired_at = now(), why = why || E'\\n' || %s"
                     " WHERE label = %s AND current_since IS NULL AND retired_at IS NULL", (text, label)))

    def arrivals(self, rules: list[str], programs: list[int], file_sets: list[str]) -> list[dict]:
        """The arrivals of any of ``rules``, any of ``programs`` and any of ``file_sets``, an empty list no condition."""
        return self._rows("SELECT file_set, delivered, mark, rule, kept_url, approved_for FROM arrivals"
                          " WHERE (%s OR rule = ANY (%s)) AND (%s OR program = ANY (%s)) AND (%s OR file_set = ANY (%s))"
                          " ORDER BY file_set, delivered",
                          (not rules, rules, not programs, programs, not file_sets, file_sets))

    def approve(self, label: str, rows: list[dict]) -> None:
        """Write ``label`` into each arrival's ``approved_for``, in one transaction."""
        from psycopg2.extras import execute_values
        with self.conn.cursor() as cur:
            execute_values(cur, "UPDATE arrivals a SET approved_for = array_append(a.approved_for, v.label) FROM (VALUES %s)"
                                " AS v (label, file_set, delivered) WHERE a.file_set = v.file_set AND a.delivered = v.delivered"
                                " AND NOT v.label = ANY (a.approved_for)",
                           [(label, r["file_set"], r["delivered"]) for r in rows], template="(%s::text, %s::text, %s::timestamp)")
        self.conn.commit()

    def given(self, label: str) -> dict[str, datetime.datetime]:
        """The held later deliveries approved for ``label`` (:data:`HELD_LATER`), by file set: where its
        choice is not the first."""
        return {r["file_set"]: r["delivered"] for r in self._rows(
            f"SELECT file_set, delivered FROM arrivals a WHERE %s = ANY (approved_for) AND {HELD_LATER}", (label,))}

    def carry(self, old: str, new: str) -> int:
        """Give ``new`` the choices of ``old``: its name written into the ``approved_for`` of each held
        later delivery (:data:`HELD_LATER`) approved for ``old`` whose file set has none approved for
        ``new``; how many. Run again, it writes nothing. It is left in the caller's transaction
        (:meth:`move`)."""
        with self.conn.cursor() as cur:
            cur.execute("UPDATE arrivals a SET approved_for = array_append(a.approved_for, %(new)s)"
                        f" WHERE %(old)s = ANY (a.approved_for) AND {HELD_LATER} AND NOT EXISTS (SELECT 1"
                        " FROM arrivals b WHERE b.file_set = a.file_set AND %(new)s = ANY (b.approved_for))",
                        {"old": old, "new": new})
            return cur.rowcount

    def several_kept(self, file_sets: list[str]) -> set[str]:
        """Of ``file_sets``, those with more than one kept copy."""
        return {r["file_set"] for r in self._rows(
            "SELECT file_set FROM arrivals WHERE file_set = ANY (%s) GROUP BY file_set HAVING count(DISTINCT kept_url) > 1",
            (file_sets,))}

    def eligible(self, label: str, carrying: str | None = None) -> list[dict]:
        """What ``label`` owes: of the arrivals marked process or approved for it and those admitted
        under it, each file set's chosen delivery alone (:func:`one_delivery`), with its admission, if
        any. With ``carrying``, as it will be once ``label`` has that label's choices (:meth:`carry`),
        written or not."""
        names = [label, *([carrying] if carrying else [])]
        made = {(r["file_set"], r["delivered"]): r for r in self._rows(
            f"SELECT file_set, delivered, {', '.join(ADMISSION)}, {', '.join(f'injected_{c}' for c in ADMISSION)}"
            " FROM admissions WHERE label = %s", (label,))}
        columns = "file_set, delivered, first_seen, mark, approved_for, filter, rule, kept_url"
        rows = self._rows(f"SELECT {columns}, {HELD_LATER} AS held_later FROM arrivals a"
                          " WHERE mark = 'process' OR approved_for && %s::text[]", (names,))
        seen = {(r["file_set"], r["delivered"]) for r in rows}
        rest = sorted({f for f, d in made if (f, d) not in seen})
        if rest:
            rows += [r for r in self._rows(f"SELECT {columns}, {HELD_LATER} AS held_later FROM arrivals a WHERE file_set = ANY (%s)",
                                           (rest,))
                     if (r["file_set"], r["delivered"]) in made]
        return one_delivery([{**r, **made.get((r["file_set"], r["delivered"]), {})} for r in rows], label, carrying)

    def admit(self, label: str, rows: list[dict], now: datetime.datetime) -> None:
        from psycopg2.extras import execute_values
        with self.conn.cursor() as cur:
            execute_values(cur, "INSERT INTO admissions (label, file_set, delivered, admitted_at, state, reason,"
                                " changed_at) VALUES %s",
                           [(label, r["file_set"], r["delivered"], now, "admitted", "not yet taken in", now) for r in rows])
        self.conn.commit()

    def copies(self, label: str, version: str) -> dict[tuple, str]:
        """The injected copies recorded, at the catalogue ``version``, of the arrivals admitted at ``label``: each
        one's place by ``(file_set, delivered)``."""
        return {(r["file_set"], r["delivered"]): r["copy_url"] for r in self._rows(
            "SELECT c.file_set, c.delivered, c.copy_url FROM injected_copies c JOIN admissions m ON m.file_set = c.file_set"
            " AND m.delivered = c.delivered WHERE m.label = %s AND c.version = %s AND c.state = 'made'", (label, version))}

    def owe_copies(self, label: str, file_sets: list[str]) -> None:
        """Record that ``file_sets``, admitted at ``label``, have an injected side there, of those not known to."""
        with self.conn.cursor() as cur:
            cur.execute("UPDATE admissions SET injected_reason = %s WHERE label = %s AND file_set = ANY (%s)"
                        " AND injected_state IS NULL AND injected_reason IS NULL", (OWES_COPY, label, file_sets))
        self.conn.commit()

    def take(self, label: str, rows: list[dict], now: datetime.datetime) -> None:
        """Take the arrivals ``rows``, admitted at ``label``, in on its injected side."""
        from psycopg2.extras import execute_values
        with self.conn.cursor() as cur:
            execute_values(cur, "UPDATE admissions m SET injected_admitted_at = v.at, injected_state = 'admitted',"
                                " injected_reason = 'not yet taken in', injected_changed_at = v.at FROM (VALUES %s)"
                                " AS v (label, file_set, delivered, at) WHERE m.label = v.label AND m.file_set = v.file_set"
                                " AND m.delivered = v.delivered AND m.injected_state IS NULL",
                           [(label, r["file_set"], r["delivered"], now) for r in rows],
                           template="(%s, %s, %s::timestamp, %s::timestamptz)")
        self.conn.commit()

    def update(self, label: str, found: dict[str, tuple], now: datetime.datetime, injected: bool = False) -> int:
        """Write the states that changed; how many. A label has one delivery of a file set (:func:`choose`),
        so the file set names the row. With ``injected``, the states are of the label's injected side, of the images
        taken there."""
        from psycopg2.extras import execute_values
        c = "injected_" if injected else ""
        held = {r["file_set"]: (r["state"], r["reason"], r["finished_at"]) for r in self._rows(
            f"SELECT file_set, {c}state AS state, {c}reason AS reason, {c}finished_at AS finished_at FROM admissions"
            f" WHERE label = %s AND {c}state IS NOT NULL", (label,))}
        changed = [(label, f, *v, now) for f, v in found.items() if f in held and held[f] != v]
        if changed:
            with self.conn.cursor() as cur:
                execute_values(cur, f"UPDATE admissions m SET {c}state = v.state, {c}reason = v.reason,"
                                    f" {c}finished_at = v.finished_at, {c}changed_at = v.changed_at FROM (VALUES %s) AS v (label, file_set, state, reason,"
                                    " finished_at, changed_at) WHERE m.label = v.label AND m.file_set = v.file_set",
                               changed, template="(%s, %s, %s, %s, %s::timestamptz, %s::timestamptz)")
        self.conn.commit()
        return len(changed)


# --- the pipeline: the planner, Batch and the imports ---------------------------------------------

@contextlib.contextmanager
def only_pass(connect: Callable[[], Any], name: str = WHO) -> Iterator[bool]:
    """Whether this is the one pass of ``name``, the products duty or another, on the database, held until the block ends.

    A transaction's advisory lock on a connection of its own, its transaction left open: the
    pipeline's login reaches the server through a pooler that gives a connection to a client for one
    transaction, so a session's lock would stay with a server connection others are given. The
    server drops the lock when the pass ends or its process dies."""
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_xact_lock(hashtext(%s))", (name,))
            held = cur.fetchone()[0]
        try:
            yield held
        finally:
            conn.rollback()


class Pipeline:
    """The pipeline as the pass uses it: :func:`rapidpipe.foundation.loop.run_pass` on Batch, the
    run's jobs and products as the planner's snapshot reads them, and the dataset's imports."""

    def __init__(self, connect: Callable[[], Any], store: Store, env: str, batch: Any = None, settings: dict | None = None):
        self.connect, self.store, self.env = connect, store, env
        self._batch, self._settings = batch, settings

    @property
    def settings(self) -> dict:
        """The duty's settings: those given (a pass's or a command's, read once), else the shipped file's."""
        return load_settings() if self._settings is None else self._settings

    @property
    def batch(self) -> Any:
        if self._batch is None:
            from rapidpipe import launch
            self._batch = launch.batch_client()
        return self._batch

    def _name(self, template: str) -> str:
        return template.format(env=self.env)

    def spot(self, version: dict) -> dict | None:
        """The ``[batch.spot]`` the label's work goes by: its run's, else the duty's; None with neither. See "Spot"."""
        from rapidpipe import launch
        shipped = launch.spot(self.settings)
        return launch.spot(version["settings"]) or (shipped and {**shipped, "queue": self._name(shipped["queue"])})

    def _bucket(self, parameter: str) -> str:
        import boto3
        return boto3.client("ssm").get_parameter(Name=parameters.full_name(parameter))["Parameter"]["Value"]

    def roots(self, version: dict) -> tuple[str, str | None]:
        """Where the version's jobs write, and where they write what expires, ``None`` for a label
        whose own store does: see "The store and the root"."""
        if not version.get("store"):
            raise ValueError(f"{version['label']} has no store recorded: make a new candidate (vpo candidate)")

        def root(store: str) -> str:
            return f"s3://{self._bucket(f'pipeline/s3/{store}-bucket')}/{version['label']}"
        twin = TWINS.get(version["store"])
        return root(version["store"]), root(twin) if twin else None

    def _live(self, conn: Any, name: str) -> int | None:
        """The live run of the dataset (and survey) ``name``."""
        with conn.cursor() as cur:
            cur.execute("SELECT run FROM official WHERE survey = %s AND dataset = %s AND run IS NOT NULL"
                        " AND closed_at IS NULL", (name, name))
            row = cur.fetchone()
        conn.commit()
        return row[0] if row else None

    def _body(self, conn: Any, run: int) -> tuple[str, dict, dict | None]:
        """A run's revision, settings body and layers."""
        with conn.cursor() as cur:
            cur.execute("SELECT revision, settings, layers FROM runs WHERE id = %s", (run,))
            row = cur.fetchone()
        conn.commit()
        return row

    def _copy(self, conn: Any, of: tuple[str, dict, dict | None], name: str, why: str, who: str = WHO,
              injected: str | None = None) -> int:
        """A run with ``of``'s revision, settings body and layers (:meth:`_body`), the live run of dataset
        (and survey) ``name``, made with the dataset when it is missing, which is marked with the catalogue
        version ``injected``; the run's id. A live run left by a command that was cut off is used when it is the
        one asked for, and refused when it is not, as a dataset with another mark is."""
        from rapidpipe.foundation import bookkeeping, layers, official
        revision, body, record = of
        marks = {d["name"]: d["injected"] for d in bookkeeping.list_datasets(conn)}
        if name not in marks:
            bookkeeping.create_dataset(conn, name, why, injected, side=injected is not None)
        elif marks[name] != injected:
            raise ValueError(f"dataset {name} is there already, of {f'catalogue version {marks[name]}' if marks[name] else 'delivered data'},"
                             f" and this is to be of {f'catalogue version {injected}' if injected else 'delivered data'}: choose another label")
        run = self._live(conn, name)
        if run is None:
            run = bookkeeping.create_run(conn, who, why, revision, body, name, name, layers=record)
            official.change(conn, [{"open": {"survey": name, "dataset": name, "run": run}}], who, f"run {run} live: {why}")
        held, made, _ = self._body(conn, run)
        if held != revision or layers.differences(made, body):
            raise ValueError(f"dataset {name} has a live run already, {run}, of another revision or other"
                             " settings: choose another label")
        return run

    def make_side(self, version: dict, who: str) -> int:
        """The run of the injected side of the label ``version``, a copy of the label's own but for :data:`UNSENT`, on a
        dataset of its own marked with the catalogue version the label names: see the module's text, "The injected side"."""
        from rapidpipe.foundation import layers
        from rapidpipe.foundation.bookkeeping import INJECTED_SIDE
        with self.connect() as conn:
            why = (f"{version['label']}: its injected side, a copy of run {version['run']}, from the arrivals' injected"
                   f" copies at catalogue version {version['injected']}")
            revision, body, record = self._body(conn, version["run"])
            body, record = layers.override(body, record, [UNSENT], _base())
            return self._copy(conn, (revision, body, record), version["label"] + INJECTED_SIDE, why, who, version["injected"])

    def copy_version(self, version: dict, label: str, why: str, who: str, dry: bool, image: str | None = None,
                     sets: tuple | list = (), differs: tuple | list = ()) -> dict:
        """``version``'s image and run (:meth:`_copy`, the live run of dataset ``label``), the
        calibration inputs it names among its settings, under ``label``, but for ``image``
        (``production`` or a digest) and the settings ``sets`` names, as the fields of a
        ``processing_versions`` row with what ``differs``, after what the caller says does; with ``dry`` the run is not made and ``run`` is None. A run of dataset ``label`` left by a command
        that was cut off is used when it is the one asked for, and refused when it is not."""
        definition, digest = version["job_definition"], version["image_digest"]
        kept = {k: v for k, v in (version["calibration"] or {}).items() if k == "kept_copy"}
        run, differs = None, list(differs)
        with self.connect() as conn:
            revision, body, record = self._body(conn, version["run"])
            before = body
            if image:
                definition, digest, revision = self._definition(self.settings, None if image == "production" else image)
                kept = _kept_copy(revision) or self._noted(conn, digest)
                if (body.get("intake") or {}).get("reader") in KEPT_READERS:      # the reader is the image's
                    body, record = _with_reader(body, record, kept)
                if digest != version["image_digest"]:
                    differs.append(f"image {version['image_digest'][:19]} ({version['job_definition']}) ->"
                                   f" {digest[:19]} ({definition}, revision {revision[:12]})")
            else:                                   # the run's own names the image the label was made with, since replaced or not
                revision = self._definition(self.settings, digest)[2]
            was = inputs.named(before)
            if not was and digest == version["image_digest"]:
                raise ValueError(f"{version['label']} names no calibration inputs and its image reads none by name:"
                                 " a candidate of it needs a newer --image")
            if sets:
                body, record = _override(body, record, sets, revision, f"{digest[:19]} ({definition}, revision {revision[:12]})")
            body, record = self._bind(self.settings, body, record, was)
            differs += _differences(before, body)
            why = f"{why} (a copy of {version['label']}, run {version['run']}; differs in: {'; '.join(differs) or 'nothing'})"
            if not dry:
                run = self._copy(conn, (revision, body, record), label, f"{label}: {why}", who)
        return {"label": label, "run": run, "why": why, "job_definition": definition, "image_digest": digest,
                "calibration": {**self._note(body), **kept}, "differs": differs,
                **_fits_only(kept, revision if image else None, version["label"])}

    def other_image(self, version: dict, image: str) -> dict:
        """The image ``image`` (``production`` or a digest) as the fields of ``version``'s row it would replace;
        a ``ValueError`` when it is the label's already, or is not known to read what the row shows the label's
        jobs wrote or were given: see the module's text, "Another image for a label"."""
        definition, digest, revision = self._definition(self.settings, None if image == "production" else image)
        if digest == version["image_digest"]:
            raise ValueError(f"{version['label']} is on the image {digest} already")
        with self.connect() as conn:
            reads = (_kept_copy(revision) or self._noted(conn, digest)).get("kept_copy")
        noted, unread = (version["calibration"] or {}).get("kept_copy"), []
        if KEPT_COPY.index(reads) < KEPT_COPY.index(noted):
            unread.append(f"the kept copies (the label's note is {noted!r}, the image's {reads or 'nothing'!r})")
        if version.get("store") in TWINS and not _own(revision):
            unread.append(f"the second root (the store {version['store']} has one, {TWINS[version['store']]})")
        if unread:
            raise ValueError(f"the image {digest[:19]} ({definition}, revision {revision[:12] or 'unknown'}) is not known to read"
                             f" {' or '.join(unread)}: the image this command runs in is (revision"
                             f" {(os.environ.get('RAPID_SOURCE_REVISION') or 'unknown')[:12]})")
        return {"job_definition": definition, "image_digest": digest, "revision": revision}

    @staticmethod
    def _noted(conn: Any, digest: str) -> dict[str, str]:
        """The ``kept_copy`` an earlier label that has, or had, the image ``digest`` has on it, as a label's; empty when none has."""
        with conn.cursor() as cur:
            cur.execute("SELECT calibration ->> 'kept_copy' FROM processing_versions WHERE (image_digest = %s OR strpos(why, %s) > 0)"
                        " AND calibration ->> 'kept_copy' IS NOT NULL ORDER BY made_at DESC LIMIT 1", (digest, IN_PLACE_OF + digest))
            row = cur.fetchone()
        return {"kept_copy": row[0]} if row else {}

    def reconcile(self, version: dict) -> int:
        """Mark failed the run's jobs whose container ended without recording itself, as a pass does; how
        many failed ones Batch is repeating."""
        from rapidpipe.foundation import loop
        with self.connect() as conn:
            return len(loop.reconcile(conn, version["run"], self.batch)["retrying"])

    def recover(self, version: dict, dry: bool) -> dict[str, list[int]]:
        """The run's jobs with no Batch job id that have not ended, or that a container ended, each settled (only said, with ``dry``); see the
        module's text, "A pass that was cut off". The jobs by what was found: ``never_submitted``,
        ``found`` (Batch holds it: its id is recorded, and it is read as any job), ``unknown`` and
        ``too_new`` (left for the next pass); empty when there are none. Called holding
        :func:`only_pass`, so no such row is one a live pass is submitting."""
        from rapidpipe import launch
        from rapidpipe.foundation import attempts, loop
        with self.connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT id, stage, state, scope ? 'source_dir', attempts, launched,"
                        " extract(epoch FROM now() - launched)::float8 FROM jobs WHERE run = %s"
                        " AND batch_job_id IS NULL AND (state IN ('launched', 'running')"
                        " OR (state = 'failed' AND attempts <> '{}'::jsonb)) ORDER BY id", (version["run"],))
            rows = cur.fetchall()
            conn.commit()
        did: dict[str, list[int]] = {}
        for job, stage, state, here, entries, launched, age in rows:
            batch_id, queue, submitted, refusal = None, None, None, None
            if stage == "import" and here:       # run in the pass's own process, which is gone; publication is one commit
                verdict, refusal = "never_submitted", "the import was cut off with its pass before it published anything"
            elif own := {b: e for b, e in entries.items() if "retried" not in e}:   # its container started, and recorded itself
                verdict, batch_id = "found", max(own, key=lambda b: own[b].get("started") or "")
            elif state == "failed":             # a retry Batch refused: there is no job to name
                continue
            elif state == "running":            # a person's own `job local`: no submission to tell of
                continue
            elif age < LISTED[0]:
                verdict = "too_new"
            else:
                held, sure = self._find(version, job, stage, launched)
                if held:
                    verdict, batch_id, queue = "found", held["jobId"], held["jobQueue"].rsplit("/", 1)[-1]
                    submitted = datetime.datetime.fromtimestamp(held["createdAt"] / 1000, datetime.timezone.utc)
                elif not sure:
                    verdict, refusal = "unknown", "Batch holds a job of its name that does not say whose it is"
                elif age > LISTED[1]:
                    verdict, refusal = "unknown", (f"no Batch job id was recorded and {age / 86400:.0f} days have passed;"
                                                   " Batch keeps an ended job 7")
                else:
                    verdict, refusal = "never_submitted", "its launcher died before the submission; Batch holds no job of it"
            did.setdefault(verdict, []).append(job)
            if dry or verdict == "too_new":
                continue
            with self.connect() as conn:
                with conn.cursor() as cur:
                    if batch_id:
                        cur.execute("UPDATE jobs SET batch_job_id = %s WHERE id = %s AND batch_job_id IS NULL", (batch_id, job))
                        if submitted:
                            attempts.record(cur, job, batch_id, {
                                "queue": queue, "submitted": submitted.isoformat(timespec="seconds"), "why": "first"})
                    else:
                        cur.execute("UPDATE jobs SET state = 'failed', ended = now(), refusal = %s WHERE id = %s AND state = %s"
                                    " AND batch_job_id IS NULL",
                                    ((loop.NEVER_SUBMITTED if verdict == "never_submitted" else UNKNOWN) + refusal, job, state))
                conn.commit()
        return did

    def _find(self, version: dict, job: int, stage: str, launched: datetime.datetime) -> tuple[dict | None, bool]:
        """The Batch job of a row that names none (:func:`rapidpipe.launch.find`)."""
        from rapidpipe import launch
        given = launch.job_environment(version["settings"])
        spot = self.spot(version)
        queues = [self._name(self.settings["queue"]), *([spot["queue"]] if spot else [])]
        return launch.find(job, stage, launched, queues=queues, database=given.get("PGDATABASE"), client=self.batch)

    def job_rows(self, version: dict, ids: list[int]) -> list[dict]:
        """The run's jobs of ``ids``, in order: ``job``, ``stage``, ``state``, ``cause`` (its refusal),
        ``exit_code``, ``tries`` (``attempts.tries``) and whether the run is ``stopped``."""
        from rapidpipe.foundation import attempts
        with self.connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT j.id, j.stage, j.state, coalesce(j.refusal, ''), j.exit_code, j.attempts,"
                        " r.stopped IS NOT NULL"
                        " FROM jobs j JOIN runs r ON r.id = j.run WHERE j.run = %s AND j.id = ANY(%s) ORDER BY j.id",
                        (version["run"], ids))
            rows = cur.fetchall()
            conn.commit()
        return [{"job": job, "stage": stage, "state": state, "cause": cause, "exit_code": code,
                 "tries": attempts.tries(entries), "stopped": stopped}
                for job, stage, state, cause, code, entries, stopped in rows]

    def active(self, version: dict, ids: list[int]) -> set[int]:
        """Of the run's jobs ``ids``, those Batch has not ended, or cannot be told of; one it no longer
        describes has ended."""
        from rapidpipe.foundation.loop import BATCH_ACTIVE
        with self.connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT id, stage, launched, batch_job_id FROM jobs WHERE run = %s AND id = ANY(%s)", (version["run"], ids))
            rows = cur.fetchall()
            conn.commit()
        named = {r[3]: r[0] for r in rows if r[3]}
        out, batch_ids = set(), list(named)
        for i in range(0, len(batch_ids), 100):
            out |= {named[b["jobId"]] for b in self.batch.describe_jobs(jobs=batch_ids[i:i + 100])["jobs"]
                    if b["status"] in BATCH_ACTIVE}
        for job, stage, launched, batch_id in rows:
            if not batch_id:                    # its last submission was refused, or its answer never came
                held, sure = self._find(version, job, stage, launched)
                if not sure or (held and held["status"] in BATCH_ACTIVE):
                    out.add(job)
        return out

    def owed(self, version: dict, jobs: list[dict], stems: set[str]) -> set[int]:
        """Of the planner's snapshot ``jobs``, the failed intakes of ``stems`` the pass's retry is still
        to submit (:func:`_retry`'s rule for them): each its stem's latest, failed for a passing cause,
        with no try beyond its first."""
        asked = [j["id"] for stem, j in _intakes(jobs).items()
                 if stem in stems and j["state"] == "failed" and PASSING.match(j.get("refusal") or "")]
        return {r["job"] for r in self.job_rows(version, asked) if r["tries"] < EXTRA_TRIES} if asked else set()

    def resubmit(self, version: dict, job: int, stage: str, connect: Callable[[], Any] | None = None) -> bool:
        """Submit a failed job's own row once more, on the prompt queue (``attempts.claim``, then ``launch.submit``); False
        when the row is no longer failed. An intake first gives up its exposure's claim where another
        holds it (``loop.yield_claim``). :class:`Refused` when Batch does not take it, the row
        failed again by ``launch.submit`` and its try spent."""
        from rapidpipe.foundation import attempts, loop
        from rapidpipe.foundation.local import failure_reason
        settings = self.settings
        roots = self.roots(version)
        with (connect or self.connect)() as conn:
            with conn.cursor() as cur:
                claimed = attempts.claim(cur, job)
                if claimed and stage == "intake":
                    loop.yield_claim(cur, job)
            conn.commit()                       # recorded before Batch is asked
            if claimed:
                try:
                    self._launch(conn, version, settings, roots, job, stage, name_suffix=loop.RERUN_SUFFIX)
                except Exception as exc:
                    raise Refused(failure_reason(exc)) from exc
        return claimed

    def awaiting_intake(self, version: dict, stems: list[str]) -> list[str]:
        """Of ``stems``, those with no intake job of the run yet or one in Batch; one never submitted is none."""
        snap = self._snapshot(version)
        latest = _intakes(snap.jobs)
        return [s for s in stems if s not in snap.published_stems and (s not in latest or latest[s]["state"] in PENDING)]

    def _definition(self, settings: dict, digest: str | None = None) -> tuple[str, str, str]:
        """``(name:revision, digest, source revision)``: the newest ACTIVE revision of the settings'
        definition whose image is ``digest``, the production definition's newest when none is given."""
        def described(name):
            pages = self.batch.get_paginator("describe_job_definitions").paginate(jobDefinitionName=name, status="ACTIVE")
            return sorted((d for p in pages for d in p["jobDefinitions"]), key=lambda d: d["revision"])
        if digest is None:
            production = described(self._name(settings["production_definition"]))
            if not production:
                raise ValueError(f"no ACTIVE {self._name(settings['production_definition'])}: no production image to bind")
            digest = production[-1]["containerProperties"]["image"].rpartition("@")[2]
        for d in reversed(described(self._name(settings["job_definition"]))):
            if d["containerProperties"]["image"].rpartition("@")[2] == digest:
                env = {e["name"]: e["value"] for e in d["containerProperties"].get("environment", [])}
                return f"{d['jobDefinitionName']}:{d['revision']}", digest, env.get("RAPID_RELEASE_IDENTITY", "")
        raise ValueError(f"no ACTIVE revision of {self._name(settings['job_definition'])} runs the image {digest}")

    def _url(self, kind: str, prefix: str) -> str:
        """Where the calibration input ``kind`` named by ``prefix`` is, in the environment's bucket for it."""
        bucket = self._bucket("pipeline/s3/catalogs-bucket" if kind in inputs.CATALOGS else "pipeline/s3/inputs-bucket")
        return f"s3://{bucket}/{prefix.strip('/')}/"

    def _bind(self, settings: dict, body: dict, record: dict | None, was: dict) -> tuple[dict, dict | None]:
        """A label's settings ``body`` and its layers with every calibration input it needs named: one
        ``body`` names already, else the store's newest index and what ``settings`` name. ``was``
        is what the label it copies names. :class:`Awaited` when any is not there; a ``ValueError``
        when a name copied no longer holds what it held."""
        from rapidpipe.foundation import layers
        entries, installed = inputs.named(body), settings["imports"]
        sets, missing = [], []
        for kind in inputs.needed(body):
            entry = entries.get(kind)
            if kind == "area_index":
                store = references.location(body, "area")
                held = references.names(store)
                name = entry or references.newest_index(held)
                if name not in held or not references.HASHED_INDEX.fullmatch(name):
                    missing.append(f"area_index {entry or '(the newest)'}: not in {store}")
                elif not entry:
                    sets.append(f"calibration.area_index={json.dumps(name)}")
                continue
            if entry is None:
                entry = ({"prefix": installed["psf_prefix"], **({"name": installed["psf_set"]} if kind == "psf_set" else {})}
                         if kind not in inputs.CATALOGS else dict(installed["catalogs"][kind]))
                sets += [f"calibration.{kind}.{key}={json.dumps(value)}" for key, value in entry.items()]
            old, url = was.get(kind), self._url(kind, entry["prefix"])
            if old and "name" in old and (old["name"] != entry["name"]) != (old["prefix"] != entry["prefix"]):
                raise ValueError(f"calibration input {kind}: a set's name and prefix change together, and only one of"
                                 f" {entry['name']!r} and {entry['prefix']!r} is new")
            digest = inputs.digest(kind, url)
            if digest is None:
                missing.append(f"{kind} {entry.get('name') or entry.get('version') or ''}: nothing under {url}")
            elif old and old["prefix"] == entry["prefix"] and old["digest"] != digest:
                raise ValueError(f"calibration input {kind} {inputs.shown(old)}: what {url} holds changed since it was named;"
                                 " put it back, or name another prefix")
            elif digest != entry.get("digest"):
                sets.append(f"calibration.{kind}.digest={json.dumps(digest)}")
        if missing:
            raise Awaited(missing)
        return layers.override(body, record, sets, _base()) if sets else (body, record)

    def _note(self, body: dict) -> dict:
        """The readable copy of the inputs a label's settings ``body`` names, with the CRDS context its index was written from."""
        from rapidpipe.foundation.prefix import get
        named = inputs.named(body)
        if "area_index" not in named:
            return named
        index, _ = references.area_index(references.location(body, "area"), get, named["area_index"])
        return {"crds_context": index.get("context"), **named}

    def make(self, settings: dict, dry: bool = False) -> dict | None:
        """The dataset, the run and its live binding for the settings' label; the label's fields.
        :class:`Awaited` while a calibration input it would name is not there; with ``dry``, that is
        all that is looked at."""
        from rapidpipe.foundation import bookkeeping, layers, official
        from rapidpipe.vpo import fetch
        check_place(settings["label"], settings.get("store"))
        base = SETTINGS.parent / "base.toml"
        source = fetch._parent(self.store.root).rstrip("/") + "/l2/"
        sets = [*settings.get("sets", []), f'intake.source_root="{source}"']
        body, record = layers.resolve(base, SETTINGS.parent / "recipes" / f"{settings['recipe']}.toml", sets)
        body, record = self._bind(settings, body, record, {})
        if dry:
            return None
        definition, digest, revision = self._definition(settings)
        kept = _kept_copy(revision)
        body, record = _with_reader(body, record, kept)
        why = f"{settings['label']}: {settings['why']} ({definition}, {digest[:19]})"
        with self.connect() as conn:
            if settings["dataset"] not in {d["name"] for d in bookkeeping.list_datasets(conn)}:
                bookkeeping.create_dataset(conn, settings["dataset"], why)
            run = bookkeeping.create_run(conn, WHO, why, revision, body, settings["survey"], settings["dataset"], layers=record)
            official.change(conn, [{"open": {"survey": settings["survey"], "dataset": settings["dataset"], "run": run}}],
                            WHO, f"run {run} live: {why}")
        return {"label": settings["label"], "run": run, "why": settings["why"], "job_definition": definition,
                "image_digest": digest, "calibration": {**self._note(body), **kept}, "store": settings["store"]}

    def _snapshot(self, version: dict) -> Any:
        from rapidpipe.foundation import loop
        with self.connect() as conn:
            return loop.snapshot(conn, version["run"])

    def setup(self, version: dict, filters: list[str], dry: bool) -> list[str]:
        """What the dataset still awaits before anything is admitted; makes what is missing unless
        ``dry``, from the calibration inputs the label's run names (``ss`` alone from the settings)."""
        from rapidpipe.foundation import loop
        from rapidpipe.science.catalogs.readers import CATALOG_KINDS
        settings = self.settings
        snap = self._snapshot(version)
        waits = []
        with self.connect() as conn, conn.cursor() as cur:   # the snapshot holds the planner's stages, not imports
            cur.execute("SELECT id, state, scope, refusal FROM jobs WHERE run = %s AND stage = 'import' ORDER BY id",
                        (version["run"],))
            imports = [j for r in cur.fetchall()
                       if not loop.never_submitted(j := dict(zip(("id", "state", "scope", "refusal"), r)))]
            conn.commit()
        named = inputs.named(snap.settings)

        def refused(jobs: list[dict]) -> bool:
            return any(j["state"] == "failed" and (j["refusal"] or "").startswith(CHANGED) for j in jobs)
        wanted = [n for n in CATALOG_KINDS if snap.settings["packet"].get(f"{n}_match", False)]
        missing = [n for n in wanted if n not in snap.catalogs]
        if unnamed := [n for n in missing if n != "ss" and n not in named]:
            waits.append(_unnamed(version, unnamed))
        elif missing:
            catalog_jobs = [j for j in imports if set(j["scope"]) & set(missing)]
            pending = any(j["state"] in PENDING for j in catalog_jobs)
            changed = None
            if not pending and refused(catalog_jobs[-1:]):
                changed = self._changed(named, missing)
            elif any(j["state"] == "failed" for j in catalog_jobs) and not pending:
                raise RuntimeError(f"the catalogs import of run {version['run']} failed: "
                                   f"{[j.get('refusal') for j in catalog_jobs if j['state'] == 'failed'][-1]}")
            if not pending and not changed and not dry:
                self._import_catalogs(version, settings, {n: named[n] if n != "ss" else settings["imports"]["catalogs"]["ss"]
                                                          for n in missing})
            waits.append(f"catalogs {', '.join(missing)}" + (f": {changed}" if changed else ""))
        for band in filters:
            fid = loop._fid(band, snap.fids)
            lacking = [sca for sca in range(1, 19) if (fid, sca, "science", None) not in snap.psfs]
            reference = snap.settings["difference"].get("reference_psf_set", "")
            lacking_ref = [sca for sca in range(1, 19) if reference and (fid, sca, "reference", reference) not in snap.psfs]
            sets = [*(["psf_set"] if lacking else []), *(["reference_psf_set"] if lacking_ref else [])]
            if unnamed := [n for n in sets if n not in named]:
                waits.append(_unnamed(version, unnamed))
                continue
            changed = self._changed(named, sets) if sets and refused([j for j in imports if "psf" in j["scope"]]) else None
            if sets and not changed and not dry:
                try:
                    self._import_psfs(version, settings, named, band, fid, lacking, lacking_ref)
                except references.ChangedInput as exc:          # the job that met it is failed under it
                    changed = str(exc)
                snap = self._snapshot(version)
                lacking = [s for s in lacking if (fid, s, "science", None) not in snap.psfs]
                lacking_ref = [s for s in lacking_ref if (fid, s, "reference", reference) not in snap.psfs]
            if lacking or lacking_ref:
                waits.append(f"{band} psfs: science {len(lacking)} and reference {len(lacking_ref)} of 18 SCAs not official"
                             + (f": {changed}" if changed else ""))
        return waits

    def _changed(self, named: dict, kinds: list[str]) -> str | None:
        """The first of the inputs ``kinds`` that is not what the label named, said; None when all are."""
        for kind in kinds:
            if kind in named:
                entry = named[kind]
                try:
                    inputs.check(kind, entry.get("name") or entry.get("version"), self._url(kind, entry["prefix"]), entry["digest"])
                except references.ChangedInput as exc:
                    return str(exc)
        return None

    def _submit(self, version: dict, settings: dict, roots: tuple[str, str | None], item: dict,
                connect: Callable[[], Any] | None = None) -> int:
        from rapidpipe import foundation
        with (connect or self.connect)() as conn:
            job = foundation.create_job(conn, version["run"], item["stage"], item["scope"], item["inputs"], item["expects"])
            self._launch(conn, version, settings, roots, job, item["stage"], item.get("queue"))
        return job

    def _launch(self, conn: Any, version: dict, settings: dict, roots: tuple[str, str | None], job: int, stage: str,
                spot: str | None = None, name_suffix: str = "") -> None:
        """A job's submission as the label's: its definition, resources, environment and database; one
        attempt on the queue ``spot`` when given, else the prompt queue."""
        from rapidpipe import launch
        launch.submit(job, stage, job_definition=version["job_definition"], conn=conn,
                      memory_mib=launch.memory_mib(version["settings"], stage), vcpus=launch.vcpus(version["settings"], stage),
                      environment_extra=launch.job_environment(version["settings"]),
                      queue=spot or self._name(settings["queue"]), one_attempt=spot is not None,
                      name_suffix=name_suffix, client=self.batch, outputs_root=roots[0], expiring_root=roots[1])

    def _import_catalogs(self, version: dict, settings: dict, copies: dict[str, dict]) -> int:
        """One import job of the catalogue ``copies``, each a ``version``, a ``prefix`` and, for one the label names, its ``digest``."""
        bucket = self._bucket("pipeline/s3/catalogs-bucket")
        scope = {n: {**c, "prefix": f"s3://{bucket}/{c['prefix']}"} for n, c in copies.items()}
        expects = [{"product": "catalogs", "key": {"dataset": version["dataset"], "name": n, "version": s["version"]},
                    "binding": None} for n, s in scope.items()]
        return self._submit(version, settings, self.roots(version),
                            {"stage": "import", "scope": scope, "inputs": [], "expects": expects})

    def _import_psfs(self, version: dict, settings: dict, named: dict, band: str, fid: int, science: list[int],
                     reference: list[int]) -> None:
        """The filter's science PSFs and reference set, those the label names, from the inputs bucket,
        imported here, as ``job local`` runs a job. Each job compares its set with the label's digest
        after the files are taken, so a file changed or gone (left out here) fails it by name."""
        from rapidpipe import foundation
        from rapidpipe.foundation.local import run_job
        from rapidpipe.stages import import_products
        s3, bucket = storage.s3_client(), self._bucket("pipeline/s3/inputs-bucket")
        root, expiring = self.roots(version)
        bound = {kind: {"input": kind, "name": named[kind]["name"], "prefix": self._url(kind, named[kind]["prefix"]),
                        "digest": named[kind]["digest"]} for kind in ("psf_set", "reference_psf_set") if kind in named}
        with tempfile.TemporaryDirectory(prefix="rapidpipe-vpo-products-") as scratch:
            for kind, sub, names in (("psf_set", f"phavg/{band}/", [f"sciimage_psf_phavg_fid{fid}_sca{s:02d}.fits" for s in science]),
                                     ("psf_set", f"oversampled/{band}/", [f"epsf_os3_{band.lower()}_sca{s:02d}.fits" for s in science]),
                                     ("reference_psf_set", f"phavg_ref/{band}/", [f"refimage_psf_fid{fid}_sca{s:02d}.fits" for s in reference])):
                (Path(scratch) / sub).mkdir(parents=True, exist_ok=True)
                for name in names:
                    try:
                        s3.download_file(bucket, f"{named[kind]['prefix'].strip('/')}/{sub}{name}", str(Path(scratch) / sub / name))
                    except Exception as exc:  # noqa: BLE001 - ClientError-shaped
                        if not storage.is_not_found(exc):
                            raise
            jobs = []
            for sca in science:
                scope = {"source_dir": scratch, "psf": {"kind": "science", "psf_set": named["psf_set"]["name"], "bound": bound["psf_set"],
                                                        "path": f"phavg/{band}/sciimage_psf_phavg_fid{fid}_sca{sca:02d}.fits",
                                                        "oversampled": f"oversampled/{band}/epsf_os3_{band.lower()}_sca{sca:02d}.fits"}}
                jobs.append((scope, [{"product": "psfs", "key": {"dataset": version["dataset"], "fid": fid, "sca": sca,
                                                                  "kind": "science"}, "binding": None}]))
            if reference:
                name = named["reference_psf_set"]["name"]
                scope = {"source_dir": str(Path(scratch) / f"phavg_ref/{band}"),
                         "psf": {"kind": "reference", "psf_set": name, "dir": ".", "bound": bound["reference_psf_set"],
                                 "files": [f"refimage_psf_fid{fid}_sca{s:02d}.fits" for s in reference]}}
                jobs.append((scope, [{"product": "psfs", "key": {"dataset": version["dataset"], "psf_set": name, "fid": fid,
                                                                  "sca": s, "kind": "reference"}, "binding": None}
                                     for s in reference]))
            for scope, expects in jobs:
                with self.connect() as conn:
                    job = foundation.create_job(conn, version["run"], "import", scope, [], expects)
                run_job(self.connect, job, root, import_products.run, expiring_root=expiring)

    def sends(self, version: dict) -> dict:
        """What became of the label's packet sets at the send boundary
        (:func:`rapidpipe.foundation.publish_kafka.unsent`); see the module's text, "The topic"."""
        from rapidpipe.foundation import publish_kafka
        with self.connect() as conn:
            return publish_kafka.unsent(conn, version["run"])

    def outstanding(self, version: dict) -> int:
        with self.connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM jobs WHERE run = %s AND state IN ('launched', 'running')", (version["run"],))
            n = int(cur.fetchone()[0])
            conn.commit()
        return n

    def submit(self, version: dict, stems: list[str], room: int, max_intake: int, dry: bool,
               own_bound: bool = False, sources: dict[str, str] | None = None,
               owed: Callable[[list[dict]], set[int]] | None = None, refused: list[dict] | None = None,
               intakes_only: bool = False) -> dict:
        """The planner's pass over ``stems``, at most ``room`` submissions (in place of the run's
        per-pass limit with ``own_bound``, else under it); its counts. With ``intakes_only`` it makes the intakes it plans
        and nothing else (``loop.cut_to_stage``): ``stems`` are a part of a lane, and no other job is planned from a part.
        Where a Spot queue is named (:meth:`spot`) it is
        given to the planner, which has the jobs that ended on it unpublished submitted again (:meth:`resubmit`): they are
        the counts' ``retried``, as :func:`_retry` gives its own, and one Batch does not take is added to ``refused``, after
        which none is. Without one, or for a stopped run, nothing is rerun. An intake's scope
        names the copy ``sources`` gives for its stem. ``owed`` is ``loop.run_pass``'s: the failed
        jobs the pass will itself submit again, planned around as pending. An injected side's pass is
        handed its references (:meth:`given`), none included; at ``doubling``, its delivered side."""
        from rapidpipe.foundation import loop
        settings = self.settings
        selection = loop.Selection.parse(reader="kept", stems=stems)
        given = self.given(version) if version.get("side") == "injected" else None
        stage = "intake" if intakes_only else None
        if dry:
            plan = loop.dry_run(self.connect, version["run"], selection, stems, max_intake, stage=stage,
                                max_submissions=room, own_bound=own_bound, owed=owed, given=given)
            plan["submitted"] = dict(zip(plan["submitted"], _cut(list(plan["submitted"].values()), room)))
            return plan
        roots = self.roots(version)

        def submit(item: dict) -> int:
            source = (sources or {}).get(item["scope"]["file"]) if item["stage"] == "intake" else None
            return self._submit(version, settings, roots, {**item, "scope": {**item["scope"], "source": source}} if source else item,
                                own)
        spot, again = self.spot(version), set()
        refused = [] if refused is None else refused

        def rerun(job: int, stage: str) -> None:
            if refused:
                return
            try:
                if self.resubmit(version, job, stage, own):
                    again.add(job)
            except Refused as exc:
                refused.append({"job": job, "stage": stage, "refusal": str(exc)})
        with loop.own_connections(self.connect) as own:
            counts = loop.run_pass(self.connect, version["run"], selection, stems, submit, max_intake, self.batch,
                                   rerun=rerun if spot and not version.get("stopped") else None, spot=spot,
                                   stage=stage, max_submissions=room, own_bound=own_bound, owed=owed, given=given,
                                   at_once=loop.submissions_at_once(version["settings"]))
        if spot:
            counts["retried"] = [{"job": r["job"], "stage": r["stage"], "cause": r["reason"], "tries": 0}
                                 for r in counts["batch"]["rerun"] if r["job"] in again]
            counts["spot"] = {"submitted": len(counts["queues"].get(spot["queue"], [])), "reclaims": counts["batch"]["reclaims"],
                              "run": {k: counts["attempts"][k] for k in ("submissions", "reclaims", "lost_job_hours")}}
        return counts

    def given(self, side: dict) -> dict[tuple[int, int], list[tuple[str, int]]] | generations.Handed:
        """The frames of each official reference of the label's delivered side, by ``(field, fid)``, as that
        reference's own record has them (``refimimages``), each the exposure's name and the detector: what
        ``loop.run_pass`` is handed for the injected ``side``. Those the side has already are left out. At
        ``doubling``, the delivered side as ``loop.hand_over`` gives it."""
        if doubling(side):
            from rapidpipe.foundation import loop
            return loop.hand_over(self._snapshot({"run": side["delivered_run"]}))
        with self.connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT r.field, r.fid, e.name, l.sca FROM refimages_official r"
                        " JOIN refimimages m ON m.job = r.job AND m.rfid = r.rfid JOIN l2files l ON l.rid = m.rid"
                        " LEFT JOIN exposure_ids e ON e.dataset = l.dataset AND e.expid = l.expid WHERE r.dataset = %s"
                        " AND NOT EXISTS (SELECT 1 FROM refimages_official i WHERE i.dataset = %s AND i.field = r.field AND i.fid = r.fid)",
                        (side["delivered_dataset"], side["dataset"]))
            rows = cur.fetchall()
            conn.commit()
        given: dict[tuple[int, int], list[tuple[str, int]]] = {}
        for field, fid, name, sca in rows:
            given.setdefault((field, fid), []).append((name or "an exposure with no name", sca))
        return given

    def _searches(self, version: dict, snap: Any, stems: list[str]) -> dict:
        """What each image of the run is searched against, at ``doubling``; on an injected side a failed intake
        still owed its other try is no lost frame, as in the planner's pass."""
        from rapidpipe.foundation import loop
        if version.get("side") != "injected":
            return loop.image_searches(snap)
        owed = self.owed(version, snap.jobs, set(stems))
        jobs = [{**j, "state": "running"} if j["id"] in owed else j for j in snap.jobs]
        return loop.image_searches(dataclasses.replace(snap, jobs=jobs), self.given(version))

    def replay(self, version: dict) -> dict:
        """Where the replay of the label's delivered run stood when it last made a job, as the planner's counts say it
        (``loop.plan``), for what runs no planner's pass; with ``replay_areas``, the ``clocks`` too."""
        from rapidpipe.foundation import loop
        snap = self._snapshot({"run": version.get("delivered_run", version["run"])})
        area_of, clocks = loop.replay_clocks(snap, snap.l2)
        by_tile = {"clocks": loop.tile_clocks(snap.l2, area_of, clocks, snap.at)} if generations.replay_areas(snap.settings) else {}
        return {**loop.replay_stands(clocks, snap.at), **by_tile}

    def states(self, version: dict, stems: list[str], held: list[dict], replay: dict | None = None) -> dict:
        """:func:`states` of the run's ``stems``, at the clock of ``replay`` where the label replays its data: its own
        tile's of the ``clocks``, where the run keeps several. An image on a tile they do not know was taken in since."""
        snap = self._snapshot(version)
        if replay is None and replaying(version):
            replay = self.replay(version)

        def waits(row: dict) -> bool:
            clock = replay["clocks"].get(row["field"]) if "clocks" in replay else replay["clock"]
            return clock is None or row["mjdobs"] >= clock
        later = frozenset(v["stem"] for v in snap.l2.values() if replay and not replay["present"] and v.get("stem") and waits(v))
        with self.connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT id, ended FROM jobs WHERE run = %s AND stage = 'packet'", (version["run"],))
            ended = dict(cur.fetchall())
            conn.commit()
        jobs = [{**j, "ended": ended.get(j["id"])} for j in snap.jobs]
        l2 = {v["stem"]: (k, v["field"]) for k, v in snap.l2.items() if v.get("stem")}
        return states(stems, jobs, l2, snap.refs, {(h["field"], h["fid"]): h["reason"] for h in held},
                      searches=self._searches(version, snap, stems) if doubling(version) else None, later=later,
                      **({"unplanned": "planned once the label's delivered side has its own"} if version.get("side") == "injected" else {}))

    def history(self, version: dict) -> dict:
        """:func:`history` of the run, at ``doubling``."""
        snap = self._snapshot(version)
        return history(snap.jobs, {v["stem"]: (k, v["field"]) for k, v in snap.l2.items()}, snap.refs, snap.differences)

    def references(self, version: dict, held: list[dict]) -> dict:
        """The dataset's references: ``official``, ``held`` by the planner, and of the fields with none
        official, those whose latest job was ``refused`` for its coverage or ``failed`` otherwise; at
        ``doubling`` of every field, whose next generation may be either while an earlier one is official."""
        from rapidpipe.foundation.loop import coverage_refused, never_submitted
        snap = self._snapshot(version)
        latest = {(int(j["scope"]["field"]), int(j["scope"]["fid"])): j for j in sorted(snap.jobs, key=lambda j: j["id"])
                  if j["stage"] == "reference" and not never_submitted(j)}
        left = [j for need, j in latest.items() if need not in snap.refs or doubling(version)]
        refused = sum(coverage_refused(j) for j in left)
        return {"official": len(snap.refs), "held": len(held), "refused": refused,
                "failed": sum(j["state"] == "failed" or bool(j["state"] == "published" and j["refusal"]) for j in left) - refused}


def _intakes(jobs: list[dict]) -> dict[str, dict]:
    """Of a run's ``jobs``, each stem's latest intake; one never submitted (``loop.never_submitted``) is none."""
    from rapidpipe.foundation.loop import never_submitted
    return {j["scope"]["file"]: j for j in sorted(jobs, key=lambda j: j["id"])
            if j["stage"] == "intake" and not never_submitted(j)}


def _cut(counts: list[int], room: int) -> list[int]:
    """Stage counts in order, cut to ``room`` in all."""
    out = []
    for n in counts:
        out.append(min(n, room))
        room -= out[-1]
    return out


def _base() -> dict:
    """The settings base this code ships."""
    return tomllib.loads((SETTINGS.parent / "base.toml").read_text())


def _differences(before: dict, after: dict) -> list[str]:
    """``layers.differences`` of two labels' settings, each calibration input that differs one line."""
    from rapidpipe.foundation import layers
    a, b = inputs.named(before), inputs.named(after)

    def rest(body: dict) -> dict:
        out = {k: v for k, v in body.items() if k != "calibration"}
        if "reference_psf_set" in a or "reference_psf_set" in b:    # its name is said with the input
            out["difference"] = {k: v for k, v in out.get("difference", {}).items() if k != "reference_psf_set"}
        return out
    return layers.differences(rest(before), rest(after)) + [
        f"calibration input {kind}: {inputs.shown(a.get(kind))} -> {inputs.shown(b.get(kind))}"
        for kind in ("area_index", *inputs.PARTS) if a.get(kind) != b.get(kind)]


def _unnamed(version: dict, kinds: list[str]) -> str:
    return (f"{version['label']} does not name its {', '.join(kinds)}, and none is read in its place:"
            " make a new candidate (vpo candidate)")


def _override(body: dict, record: dict | None, sets: tuple | list, revision: str, image: str) -> tuple[dict, dict]:
    """``layers.override`` of a candidate's settings body with ``sets``, each refused, naming its key
    and ``image`` (the candidate's, built from ``revision``), unless that image reads the key: it is in
    the settings base the image ships. The one base known here is this code's own, so ``sets`` are
    taken only for the image this command runs in; a key that is only in the copied body is no key
    of the base."""
    from rapidpipe.foundation import layers
    keys = ", ".join(".".join(layers.parse_set(text)[0]) for text in sets)
    own = os.environ.get("RAPID_SOURCE_REVISION")
    if not own or own != revision:
        raise ValueError(f"--set {keys}: the candidate's image, {image}, is not the one this command runs in (revision"
                         f" {(own or 'unknown')[:12]}), so whether it reads a key cannot be told here: --set is taken only"
                         " with the image this command runs in (--image production, where the duties run production's)")
    try:
        return layers.override(body, record, sets, _base())
    except layers.LayerError as refused:
        if "unknown settings key" not in str(refused):
            raise
        raise ValueError(f"{refused}: the candidate's image, {image}, does not read it") from refused


def _own(revision: str) -> bool:
    """Whether an image built from ``revision`` is the one this command runs in."""
    return bool(revision) and os.environ.get("RAPID_SOURCE_REVISION") == revision


def _kept_copy(revision: str) -> dict[str, str]:
    """``{"kept_copy": "either"}`` for an image built from this code's own revision, which reads the kept
    copy its scope names, of either kind; nothing for any other, of which it is not known."""
    return {"kept_copy": "either"} if _own(revision) else {}


def _fits_only(kept: dict[str, str], revision: str | None, copied: str) -> dict[str, str]:
    """``{"reads": words}`` for a label whose note ``kept`` does not say its image reads either kind of
    kept copy: that it will read only FITS copies, and why. ``revision`` is its image's when the
    command named an image, else None and the note is the one copied from the label ``copied``."""
    if kept.get("kept_copy") == "either":
        return {}
    own = os.environ.get("RAPID_SOURCE_REVISION")
    why = (f"its image is built from revision {revision[:12] or 'unknown'}, not the one this command runs in"
           f" ({(own or 'unknown')[:12]}), so it is not known here to read the SOC's ASDF, and"
           + (" an earlier label with that image says it reads the copy named" if kept else " no earlier label with that image says more")
           if revision is not None else f"{copied}, which it copies with its image, is noted so")
    return {"reads": f"only FITS copies: {why}. An arrival kept as the SOC's ASDF will wait under this label"
                     + ("" if kept else ", and so will a file set with more than one kept copy")
                     + "; a candidate made by a command that runs in the label's own image reads either kind"}


#: A label's note ``kept_copy``, from an image that reads the least to one that reads the most.
KEPT_COPY = (None, "named", "either")
#: What a label's ``why`` puts before the whole digest of an image replaced.
IN_PLACE_OF = "in place of "
#: ``[intake] reader`` for the kept copies: by an image that reads either kind, and by any other.
KEPT_READERS = ("kept", "kept-fits")


def _with_reader(body: dict, record: dict | None, kept: dict[str, str]) -> tuple[dict, dict | None]:
    """A label's settings ``body`` and its layers with the kept copies' reader its image has, by ``kept`` (its note)."""
    from rapidpipe.foundation import layers
    reader = KEPT_READERS[kept.get("kept_copy") != "either"]
    if (body.get("intake") or {}).get("reader") == reader:
        return body, record
    return layers.override(body, record, [f'intake.reader="{reader}"'], _base())


def _injected(version: str | None) -> str | None:
    """The catalogue version a new label names, None for :data:`NONE`; refused unless the package draws it."""
    from rapidpipe.science.injection.catalogue import DRAWS
    if version in (None, NONE):
        return None
    if version not in DRAWS:
        raise ValueError(f"catalogue version {version} is not drawn: --injected takes {', '.join(DRAWS)} or {NONE}")
    return version


def make_candidate(record: Any, planner: Any, label: str, store: str, why: str, who: str, dry: bool,
                   image: str | None = None, sets: tuple | list = (), injected: str | None = None) -> dict:
    """The candidate ``label`` made beside the current label, a copy of it under a new name but for
    ``image``, ``sets`` and ``injected`` (see the module's text, "The candidate"), its products in ``store``; refused while there is no current
    label, a candidate exists, or ``label`` is taken."""
    current, existing = record.current(), record.candidate()
    if current is None:
        raise ValueError("no current label to copy: the products duty makes the first")
    if existing is not None:
        raise ValueError(f"{existing['label']} is the candidate already: only one candidate exists at a time")
    if label in record.labels():
        raise ValueError(f"{label} is a label already")
    check_place(label, store)
    was = current.get("injected")
    named = _injected(was if injected is None else injected)
    if named and store not in INJECTED_STORES:
        raise ValueError(f"{label} would name catalogue version {named} in the store {store}: a label that names one is in"
                         f" {' or '.join(INJECTED_STORES)}, its injected side in the {' or '.join(INJECTED_STORES.values())}"
                         f" that goes with it (--injected {NONE} names none)")
    differs = [f"injected {was or NONE} -> {named or NONE}"] if named != was else []
    version = {**planner.copy_version(current, label, why, who, dry, image, sets, differs), "store": store, "injected": named}
    if named and not dry:
        version["injected_run"] = planner.make_side(version, who)
    made = version if dry else record.make_candidate(version, who)
    return {"candidate": label, "copy_of": current["label"], **_runs(made), "store": store, "dry": dry,
            "job_definition": made["job_definition"], "image_digest": made["image_digest"],
            "differs": version.get("differs", []), **({"injected": named} if named else {}), **({"reads": version["reads"]} if version.get("reads") else {})}


def _candidate(record: Any, label: str) -> dict:
    """The candidate, refused when ``label`` is not it."""
    current, candidate = record.current(), record.candidate()
    if current is not None and current["label"] == label:
        raise ValueError(f"{label} is the current label: this is for a candidate")
    if candidate is None or candidate["label"] != label:
        raise ValueError(f"{label} is not the candidate: {candidate['label'] if candidate else 'there is none'}")
    return candidate


def _said(what: str, who: str, why: str) -> str:
    return f"{what} by {who} at {datetime.datetime.now(datetime.timezone.utc):%Y-%m-%dT%H:%M:%SZ}: {why}"


def approve_arrivals(record: Any, label: str, why: str, who: str, dry: bool,
                     rules: list[str] = (), programs: list[int] = (), file_sets: list[str] = ()) -> dict:
    """Arrivals approved for the candidate ``label``: see the module's text, "The approval". The counts
    of those ``approved`` now and ``already``, and of those ``left``, by why."""
    version = _candidate(record, label)
    if not (rules or programs or file_sets):
        raise ValueError("name what to approve: a rule, a program or a file set")
    found = record.arrivals(list(rules), list(programs), list(file_sets))
    if not found:
        raise ValueError("no arrival is of that rule, program and file set")
    current = record.current()
    given = record.given(current["label"]) if current else {}
    taken, left, passed = {}, {}, set()
    for row in found:                                   # by delivery, so the newest of a file set stands
        named = row["rule"] == LATER and LATER in rules
        if row["mark"] != "process" and not named and given.get(row["file_set"]) != row["delivered"]:
            why_not = f"held by {row['rule']}"
        elif row["kept_url"] is None:
            why_not = "no copy is kept"
        elif row["mark"] == "process" and row["file_set"] in given:
            passed.add(row["file_set"])                 # the first, where the current label has another
            continue
        else:
            taken[row["file_set"]] = row
            continue
        left[why_not] = left.get(why_not, 0) + 1
    if passed - set(taken):
        left[OTHER] = len(passed - set(taken))
    chosen = {r["file_set"]: r["delivered"] for r in approved_only(record.eligible(label), label)}
    other = sorted(f for f, r in taken.items() if chosen.get(f, r["delivered"]) != r["delivered"])
    if other:
        raise ValueError(f"{len(other)} file sets have another delivery approved or admitted at {label} already,"
                         f" {other[0]} the first: a label keeps the delivery it was given")
    new = [r for f, r in taken.items() if f not in chosen]
    if new and not dry:
        what = [f"--rule {r}" for r in rules] + [f"--program {p}" for p in programs] + [f"--file-set {f}" for f in file_sets]
        record.note(label, _said(f"{len(new)} arrivals approved ({' '.join(what[:5])}{' ...' if what[5:] else ''})", who, why))
        record.approve(label, new)
    return {"label": label, **_runs(version), "dry": dry, "approved": len(new), "already": len(taken) - len(new), "left": left}


def _end(record: Any, planner: Any, version: dict, dry: bool) -> int:
    """Before a label is closed: refuse while a job of it, of either side, is launched or running, and write to its
    admissions what the ended ones did since the last pass; with ``dry``, only count the jobs."""
    label = version["label"]
    jobs = sum((0 if dry else planner.reconcile(side)) + planner.outstanding(side) for side in sides(version))
    if dry:
        return jobs
    if jobs:
        raise ValueError(f"{label} has {jobs} jobs launched or running: let them end (pause products if arrivals"
                         " keep it busy), so that what they made is recorded")
    rows = record.eligible(label)
    for side in sides(version):
        was = {r["file_set"]: r["state"] for r in of_side(rows, side) if r.get("admitted_at")}
        found = planner.states(side, sorted(was), [])
        # one never taken in keeps its recorded reason: "waiting" for a copy its image cannot read
        changed = {f: v[:3] for f, v in found.items() if v[0] != was[f] and (was[f], v[0]) != ("waiting", "admitted")}
        record.update(label, changed, datetime.datetime.now(datetime.timezone.utc), **({} if side is version else {"injected": True}))
    return jobs


#: The one setting an injected side's run is given that its label's lacks: none of its packet sets is sent, whatever
#: image works it (see the module's text, "The injected side").
UNSENT = "kafka.send=false"

#: What ``--topic`` takes for no topic, and ``--injected`` for no catalogue version.
NO_TOPIC = NONE = "none"


def move_current(record: Any, planner: Any, settings: dict, label: str, why: str, who: str, dry: bool,
                 topic: str | None = None, admin: Any = None) -> dict:
    """The current marker moved to the candidate ``label`` and the old label closed: see the module's
    text, "The candidate". ``unfinished`` is what the label owes and has not finished, which the next
    passes work: by ``states``, ``backlog`` in all, ``not_retried`` the failed left as they are; the same of its
    injected side, where it has one, under ``injected``.
    ``topic`` is where the label's alerts go ("The topic"): unnamed, the label's own; :data:`NO_TOPIC`,
    nowhere. For the label that is current already, ``topic`` alone is changed, and must be named.
    ``topic_made`` says whether the cluster lacked the topic, which is made, on the cluster the
    label's run names, before the record changes (``admin``:
    :func:`rapidpipe.foundation.publish_kafka.make_topic`'s)."""
    from rapidpipe.foundation import publish_kafka
    old = record.current()
    if old is None:
        raise ValueError("there is no current label")
    if old["label"] == label and topic is None:
        raise ValueError(f"{label} is the current label already: name --topic to change where its alerts go")
    own = settings["topic"]
    to = own["name"].format(env=planner.env, label=label) if topic is None else None if topic == NO_TOPIC else topic

    def make(version: dict) -> bool:
        from kafka.errors import KafkaError
        try:
            return to is not None and publish_kafka.make_topic(version["settings"].get("kafka", {}), to, own["partitions"],
                                                               own["partition_bytes"], dry, admin)
        except KafkaError as refused:    # such as a caller whose role may not make a topic
            raise ValueError(f"the cluster lacks the topic {to} and it could not be made ({type(refused).__name__}):"
                             " no label was changed") from refused
    if old["label"] == label:
        made = to != old.get("topic") and make(old)
        if not dry and to != old.get("topic"):
            record.send_to(label, to, _said(f"its alerts go to {to or 'no topic'}, not {old.get('topic') or 'no topic'}", who, why))
        return {"current": label, **_runs(old), "topic": to, "topic_was": old.get("topic"), "topic_made": made, "dry": dry}
    version = _candidate(record, label)
    jobs = _end(record, planner, old, dry)
    rows, now = record.eligible(label, old["label"]), datetime.datetime.now(datetime.timezone.utc)
    owed, *injected = ({k: of[k] for k in ("states", "backlog", "not_retried")}
                       for of in (figures(of_side(rows, side), now) for side in sides(version)))
    made = make(version)
    out = {"current": label, **_runs(version), "topic": to, "topic_made": made, "retired": old["label"], "dry": dry,
           "jobs_of_retired": jobs, "unfinished": {**owed, **({"injected": injected[0]} if injected else {})}}
    if not dry:
        record.move(old["label"], label, _said(f"the current marker moved from {old['label']} to {label}, its alerts"
                                               f" going to {to or 'no topic'}", who, why), to)
    return out


def replace_image(record: Any, planner: Any, label: str, image: str, why: str, who: str, dry: bool) -> dict:
    """The image of ``label``, the current label or the candidate, replaced by ``image`` on the declaration
    ``why`` that it performs the same calculation: see the module's text, "Another image for a label"."""
    version = next((v for v in (record.current(), record.candidate()) if v and v["label"] == label), None)
    if version is None:
        raise ValueError(f"{label} is neither the current label nor the candidate")
    made = planner.other_image(version, image)
    if not dry:
        record.replace_image(version, made, _said(
            f"image {made['image_digest']} ({made['job_definition']}, revision {made['revision'][:12]})"
            f" {IN_PLACE_OF}{version['image_digest']} ({version['job_definition']}), declared equivalent", who, why))
    return {"label": label, **_runs(version), "dry": dry, **made,
            "replaced": {k: version[k] for k in ("job_definition", "image_digest")}}


def retire_candidate(record: Any, planner: Any, label: str, why: str, who: str, dry: bool) -> dict:
    """The candidate ``label`` closed, its products and rows kept: see the module's text, "The candidate"."""
    version = _candidate(record, label)
    jobs = _end(record, planner, version, dry)
    if not dry:
        record.retire(label, _said("retired", who, why))
    return {"retired": label, **_runs(version), "dry": dry, "jobs_of_retired": jobs}


def retry_run(record: Any, planner: Any, settings: dict, run: int, named: list[int] | None, dry: bool) -> dict:
    """The failed jobs of ``run`` submitted again as a pass would (:func:`_retry`), or those of
    ``named``; ``run`` is that of either side of the current label or the candidate."""
    lanes = [(side, v, b) for v, b in ((record.current(), settings), (record.candidate(), settings["candidate"])) if v
             for side in sides(v)]
    mine = next((lane for lane in lanes if lane[0]["run"] == run), None)
    if mine is None:
        raise ValueError(f"run {run} is not one the products duty works: those are {sorted(side['run'] for side, *_ in lanes)}")
    version, label, bounds = mine
    key = version["label"]
    unknown = sorted(set(named or []) - {j["job"] for j in planner.job_rows(version, named or [])})
    if unknown:
        raise ValueError(f"not jobs of run {run}: {unknown}")
    rows = of_side(record.eligible(key), version)
    stems = sorted({r["file_set"] for r in rows if r.get("admitted_at")})
    found = planner.states(version, stems, [])
    room = int(bounds["max_outstanding"]) - sum(map(planner.outstanding, sides(label)))
    done, left = _retry(planner, version, found, room, dry, named,
                        unreadable(record, version, rows, stems),
                        waits=planner.history(version)["waits"] if doubling(version) else None)
    reasons = list(left["why"].values())
    return {"run": run, "dry": dry, "retried": done, "left": (
        [{"job": n, "why": w} for n, w in left["why"].items()] if named else {w: reasons.count(w) for w in sorted(set(reasons))})}


def _connections(store: Store) -> tuple[dict, Callable, "Pipeline"]:
    """The settings, the connection factory and the planner on it."""
    from rapidpipe.db.connection import connect

    settings = load_settings()

    def pipeline():
        return connect(application_name=WHO)
    return settings, pipeline, Pipeline(pipeline, store, parameters.environment(), settings=settings)


def _alone(store: Store, dry: bool, act: Callable[[Record, Pipeline, dict], dict]) -> dict | None:
    """``act(record, planner, settings)`` as the one pass on the environment's record (:func:`only_pass`;
    ``dry`` takes no lock), its answer as JSON holds it; None, nothing done, when another holds the lock."""
    settings, pipeline, planner = _connections(store)
    with contextlib.nullcontext(True) if dry else only_pass(pipeline) as mine:
        if not mine:
            return None
        with pipeline() as conn:
            return json.loads(json.dumps(act(Record(conn), planner, settings), default=str))


def work(store: Store, dry: bool) -> dict:
    """One pass of the duty (the VPO's ``work``): see the module's text. Beside another pass it does
    nothing, and says what is outstanding and failing as a dry pass, which needs no lock, finds it."""
    def act(dry):
        return _alone(store, dry, lambda record, planner, settings: run(record, planner, settings, dry))
    did = act(dry)
    if did is None:
        now = act(True)
        return {"nothing_done": "another products pass is running", **{k: now[k] for k in ("failing", "backlog", "oldest_hours")}}
    return did


def command(store: Store, dry: bool, act: Callable[[Record, Pipeline, dict], dict]) -> dict:
    """A person's command on the environment's record, ``act(record, planner, settings)``, never beside a pass."""
    did = _alone(store, dry, act)
    if did is None:
        raise ValueError("a products pass is running: ask again when it has ended")
    return did

