# The SMDC step of the foundation

The SMDC step took the foundation's thin chain from a throwaway
PostgreSQL and `file://` prefixes onto SMDC: the `rapid` database
through its pooler, the inputs and scratch buckets, AWS Batch and the
Kafka alerts topic. This page is its state: what each of its thirteen
parts proved, with the numbers as they stand and the pull requests that
hold the record, and the procedure an operator runs today. The run log,
every command as it was run and every raw table, is this file at
`940e29b5` (`git show 940e29b5:docs/foundation-smdc-step.md`) and its
history (`git log -p -- docs/foundation-smdc-step.md`).

Every number below names the run and conditions that produced it. Where
a later part superseded a number, the earlier part points to the later
one, which alone states the current value.

An unattended step's record goes into part 13's table as one row (what
stands, its runs, its PRs), and into Current procedure and What remains,
edited in place, where it changes them; its commands and raw tables stay
in its pull request.

## Part 1: the schema

SMDC's `public` schema became `database/schema.sql` in one transaction
through the pooler as `postgres` (2026-10-21, `rebuild` at `1a528daa`,
PR 284): the run model's 45 tables dropped (108 objects cascaded),
`schema.sql`'s tables and official views and q3c created in 1 s; `ops`,
`pgbouncer` and every role untouched. Step 3, the grants: the pipeline
role `rapid_rebuild_pipeline` reads, writes and maintains every table and
sequence and, by `postgres`'s default privileges, everything created
later; the read role `rapid_read` selects every table and view, and the
same by default (that half added in part 6 step 1). SMDC is a prototype
(Ben, 2026-10-21; rapid_docs `decisions.md`): no backup before the
replace, no pooler fence; the rollback is the previous schema in git. The
statements are Current procedure's bring-up. Done a second time on
2026-11-14 at `3f504508` (part 13's cutover-db-window-2 row), this time
as `postgres` on the database host after a dump of every row to the
backups bucket, with the identity counters of `runs` and `jobs` restarted
above their old maxima.

## Part 2: the inputs

The GBTDS field 4658155's directory went into the write-once inputs
bucket under `foundation/` with `put-object --if-none-match '*'`: 28
objects, 1,363,479,122 bytes, 34 s (2026-10-21). The bucket refuses an
upload without the create-only condition and every delete.

## Part 3: the baseline

Milestones 1 to 3's jobs (PRs 279 to 281: import, associate, packet) ran
again on SMDC under run 1, live, with every output on the scratch bucket
so that Batch stages can read them (the job role cannot read the
products bucket). Row counts equal PRs 279 to 281: 500 sources per
epoch, 38 then 77 objects, 38 and 39 packets, the reader CLEAN on both
sets (jobs 6 and 7). Every new table reaches the pipeline's roles
through part 1 step 3's default privileges. The associate stage and its
set chain are retired since part 11 step 7.

## Part 4: Batch, then the change group

`reference` and `difference` ran on Batch on the `run(job)` contract
(PRs 287, 288; `rapid-rebuild:31`, 1 vCPU, 15 GiB), with the chain after
them, under run 4, not live; one change group (9) replaced the imported
reference, difference images, sources, objects and packets together in
0.40 s, and its undo (10) restored every official view, every table's
row count unchanged but `official`'s. The reader read both Batch sets
CLEAN (82 and 73 packets). Milestone 4 is done. On that field's two
epochs a difference took 1,348 s and 1,324 s on one vCPU, peak 14.8 GiB
(the per-stage cost on HLWAS is part 8's). Run 4's reference coadded
the two epochs it differenced, so its sources match dev's within 0.055″
for under 2%: a proof that the chain runs on Batch, not a science
result; part 8 step 4 made the reference disjoint.

## Part 5: the field uncapped

The same chain with no source cap (run 5, `rapid-rebuild:32`): 5,703 and
5,544 sources per image before the cap, and nothing downstream changes,
because `associate`'s cuts keep fewer than 200 of them. Measured on run
5: one image's chain about 25 min, the difference 95% of it (1,369 s
uncapped against 1,348 capped: the cap is not a cost), its largest child
at 14.35 of 15 GiB; change group and undo 19.3 and 15.3 ms for 8 keys
through the pooler. A synthetic member chain of 10,000 sets read in
under 1 s (the chain itself is retired since part 11 step 7). rubrat,
NED and NED-LVS were data-limited (dev's bucket unreadable); NED's
reader and matcher are deleted since part 13's dead-trim.

**The difference stage's determinism** (runs 6 and 7, 2026-10-21): the
four unseeded runs of epoch 84624 gave 5,539 to 5,544 sources, because
dev draws the clipped statistics' correction factor unseeded; with
`[difference.statistics] clip_correction_seed = 0` two jobs wrote the
same pixels and rows, NaN for NaN, but `pid` and the FITS `DATE` card.
The reference's seed is pinned too since part 7 step 1.

## Part 6: the night

One GBTDS field's simulated night, 69 epochs of SCA 8 in one filter,
went through the chain twice (2026-10-21): run 9 in the live loop's
shape, run 10 as a campaign (reference job 231 from 25 frames, 69
differences on Batch, 4,708 to 5,748 sources an epoch). Step 1 gave the
PSF key its `kind` (`science`, `reference`) as the first incremental
SQL, and `rapid_read` its `SELECT`. Two seeded executions of one epoch
on different Batch instances (jobs 233, 301) wrote equal rows. Against
dev's night (step 10) the port's ZOGY difference correlates 0.970 with
dev's (0.961 to 0.978 an epoch), its MAD 4.78 to 4.80 against dev's 4.86 to 4.87. Checks 1 to 10 held
(Validation); one change group made the night official, 145 keys in
256.9 ms; an epoch replaced, an undo and two groups at once through the
pooler behaved by the rules. Database 239 MB after the night; run 10's
prefix 200.7 GB (cut to about a fifth by part 8).

## Part 7: HLWAS, from ASDF intake to Kafka

The SOC HLWAS simulation r00342 went from raw L2 ASDF through the
`intake` stage, the chain and Kafka (2026-10-22, run 12, revision
`c81e17ae`, `rapid-rebuild:35`): 426 epochs on 70 fields, F146 SCA 8
over the footprint then the 18 SCAs of one pointing, 55,436 packets on
the topic, every job published and bound, no Batch job failed. Step 1
added `jobs.instance_type`. Step 6: the intake reads a 204 MB file
unsigned in 0.8 s. Step 7: `scripts/validate_run.py` (Validation) 6/6
PASS on run 12. Step 10: every set read back from the topic byte-equal.
Step 11: `rapidpipe loop` carried steps 12 to 15 with no hand, 324 epochs
in 42.8 min and 102 in 34.6 min. Superseded since: the bytes per epoch
(part 8), the bright residuals under dev's copied F146 PSF (parts 9 and
10), a field's reference across SCAs (part 13's ref-overlap) and the
per-field associate chain (part 11 step 7).

## Part 8: housekeeping

Four steps (PRs 312 to 314, 316 to 318, 320 to 323, 325; runs 13 to 16
on run 12's pixels, their scratch prefixes deleted since) made the ramp
cheaper, measured against run 12:

| | run 12 | part 8 | step |
|---|---|---|---|
| bytes per difference job | 2,547 MB in 72 objects | 247 MB in 10, gzipped, the read set only | 1 |
| run prefix per epoch | 2.83 GB | 0.53 to 0.57 GB | 1, 2 |
| leaked working directories | 89, 22.2 GiB | 0 | 1 |
| memory asked per job | 24 GiB, every stage | 1 to 24 GiB by stage (`[batch.memory_mib]`) | 2 |
| a container that ends unrecorded | stays `running` | marked `failed` with Batch's reason in the next pass | 2 |
| idle loop pass | 29.6 to 40.6 s | 3.8 to 5.8 s | 3, 4 |
| `validate_run.py --run 12` | 1,512 s | 666 s | 3 |
| the reference's epochs | every epoch of the field | `[reference.selection] before_mjd`: passes 1 to 3 build it, passes 4 to 6 are differenced | 4 |
| the `catalogs` key | (name, version) | (dataset, name, version) | 4 |

The consumer check's time is part 11 step 5's. The difference
container's median, 227 s on these HLWAS epochs, did not change.

## Part 9: breadth

Step 1 (PRs 327 to 329): the `psf` stage derives each (filter, SCA)'s
PSF from the CRDS ePSF reference its L2 file names, and the loop submits
it for what has none; on the same pixels it cut the bright residuals by
a third against dev's copied F146 PSF (0.23 to 0.16). Steps 2 and 3
(PRs 331 to 335, 337): the six other filters, one dataset and live run
each, SCA 8 over the 54 pointings and the 18 SCAs of `001_0001`: 4,544
epochs ingested, 3,266 differenced, 643,004 packets, 2.1 TB of run
prefixes, database 2.74 GB (2026-10-23). The per-filter bright-residual
counts are superseded by part 10's. The failures seen at breadth (SSM
throttling, Kafka's dead sender thread, the associate rule on resume, a
validation false failure, the consumer's CRC) are fixed in those PRs.

Step 2's table, each filter's reference bound, the midpoint of its own
passes 3 and 4 at `001_0001`:

| filter | dataset | pass 3 | pass 4 | `before_mjd` |
|---|---|---|---|---|
| F087 | `r00342-f087` | 61590.00852 | 61591.51278 | 61590.76065 |
| F106 | `r00342-f106` | 61590.22362 | 61591.72788 | 61590.97575 |
| F129 | `r00342-f129` | 61590.43852 | 61591.94278 | 61591.19065 |
| F146 | | | | 61591.4056 |
| F158 | `r00342-f158` | 61590.86840 | 61592.37266 | 61591.62053 |
| F184 | `r00342-f184` | 61591.08330 | 61592.58756 | 61591.83543 |
| F213 | `r00342-f213` | 61591.29840 | 61592.80266 | 61592.05053 |

## Part 10: the null test's artefacts fixed on one pointing

The fixes of 2026-10-23, pointing `001_0001`, SCA 8, all seven filters.
Step 1 (PR 341): settings in layers, `run create` resolving base,
`--overlay` and `--set`s once and recording them in `runs.layers`.
Step 2 (PR 343): the DQ mask at intake, which removed the defects, most
of F184's bright end. Step 3 (PRs 344, 346): the reference PSF measured
in the difference job (`[difference] reference_psf = "measured"`, the
default; GBTDS's overlay uses `science`). Step 4 (PR 348): the SWarp
kernel stays BILINEAR against LANCZOS3. Step 5 (PRs 350 to 352): the
metrics in `job_metrics`.

| filter | sources above S/N 20 per epoch, before → after | packets per epoch | core / ring after |
|---|---|---|---|
| F087 | 112 → 18 | 192 → 64 | −0.003 / +0.007 |
| F106 | 100 → 22 | 200 → 56 | +0.004 / +0.005 |
| F129 | 101 → 42 | 213 → 108 | +0.007 / +0.002 |
| F146 | 79 → 19 | 213 → 71 | +0.006 / −0.002 (before +0.030 / −0.027) |
| F158 | 156 → 18 | 216 → 57 | +0.011 / −0.005 |
| F184 | 373 → 19 | 255 → 42 | +0.001 / +0.014 |
| F213 | 48 → 20 | 110 → 46 | +0.034 / +0.023 |

Medians per epoch; before is run 17 for F146 and part 9's official
products for the others. The healthy ranges read across these runs
(core within ±0.011 but F213, ring within ±0.015, registration within
0.12 px, usable fraction 0.999) are the source of the gate's bounds
(`[gate]`'s comment, part 11). What stays above S/N 20 is bright stars
(What remains).

## Part 11: the second iteration

The night of 2026-10-24, ten steps run unattended, each CLEAN by `check_run.sh` on its
first attempt.

| step | what stands | where |
|---|---|---|
| 1 GBTDS | r00340: the L2 WCS (9 to 50 px off) re-derived at intake from the file's own distortion reference, catalog stars +0.03 / −0.03 px; one pointing through the chain, run 67, 515 packets; the bulge is confusion-limited and a pointing is the visit modulo six (rapid_docs `datasets.md`) | PRs 361, 370 |
| 2 OpenUniverse | TDS is ASDF, one 0.27 deg² patch, truth in every file and per image on IRSA; the `openuniverse` reader's WCS on the truth to 0.0016 px; the WCS one-based and the zero point not AB, fixed on the overlay | PR 365 |
| 3 metrics | bit 16384 (bright footprint) informational; science stars 1.5 to 3.3% wider than the ePSF on SCAs 4, 5 and 8 alike; a 121 px stamp changes nothing | PRs 360, 363, 369 |
| 4 loop-ops | HLWAS's (+0.12, −0.99) px WCS offset corrected by `crpix_shift` (Gaia +0.007 / +0.003 px); `--passes`, `job wait`, one rerun and 1,000 submissions a pass, no SSM read in a job | PRs 354, 356, 359, 364, 366, 367, 374 |
| 5 producer | the packet job sends its own set 3 to 4 s after it ends, its offsets on the stamp, the gate at the send boundary; the consumer check 4 s; idempotence part 12's | PRs 358, 371, 372 |
| 6 db-guards | dataset in every key and the import identities tested in CI; `forced` rows per set = packets × window images | PRs 355, 357 |
| 7 association | association in the difference job over an append-only per-field catalog, reconciled at publish; 31 s last difference to last packet against 5.2 min; the chain's tables kept read-only as `objects_chain`, `memberships_chain`; the field rule part 12's | PRs 378, 379; rapid_docs 97 |
| 8 spot | four rules, one attempt on Spot; run 70, 7 of 14 jobs on Spot, 0 reclaims; a probe lane only | PR 381; rapid_systems 421, 423 |
| 9 injection | the injected footprint (200 sources per image, AB 21 to 27, 162 epochs of SCA 8): detected 0.94 to 0.98 to AB 25, 0.75 at 26; purity 0.93 at AB 21 to 0.20 at 26; the alerted fraction, 0.40 under dev's field rule (run 72), is part 12 step 1's; every 0.5 mag bin is this file at `940e29b5` | PRs 383 to 385; rapid_systems 424 |
| 10 docs | rapid_docs' foundation statement and amendment, the gate, Spot, the datasets page | rapid_docs 98 |

The gate (`rapidpipe.foundation.gate`, `[gate]`) holds a packet set when
its difference's `n_xsources_snr_gt20` is above 0.32 times its
`n_xsources_read_positive` or `|core_fraction|` above 0.025 or
`|ring_fraction|` above 0.015, from a run's first difference (rapid_docs
decision-gate-xsources-fraction; until 2026-12-04 the count was
`n_sources_snr_gt20` against 3.0 times the run's median, from
`min_epochs` = 5 published differences on); part 13's
gate-metrics added lost sky and misregistration.

## Part 12: the day

The day of 2026-10-24, eight steps run unattended, each CLEAN by `check_run.sh` on its
first attempt.

| step | what stands | where |
|---|---|---|
| 1 field rule | association by the source's field, locks over each touched field and its neighbours, the forced window by position: run 81 alerted 27,750 of 28,623 detected injected (0.97) against run 72's 12,097 of 28,625 (0.42); purity per magnitude unchanged; false positives per epoch 95 → 224 | PRs 393, 404; rapid_docs 99 |
| 2 producer | idempotent, `acks="all"`; run 78, 3 of 3 sets sent by their own packet jobs, consumer CLEAN 280/280 | PRs 388, 396; rapid_docs 100 |
| 3 OpenUniverse | galsim.roman PSF in the `psf` stage, the loop's listing by obseq row, `scripts/completeness_ou.py`; run 80 (H158 SCA 10, six-frame reference, ten epochs): 410 transients detected 1.0 to AB 24, 0.5 at 25, the 500-source cap ending the count | PRs 390, 392, 400, 402; rapid_docs 101 |
| 4 GBTDS reference PSF | the crowded-field measured variant (run 79) is not lower on all three epochs than `science` (run 67), so not adopted; branch `day/gbtds-refpsf` | PR 403 |
| 5 F213 scale | r00342 F213 (runs 54, 76, 77): forcing `scalefacref` to the zero points' ratio leaves the ring, so the residual is a width mismatch (reference PSF 1.387 px, science ePSF 1.291, science stars 1.326); no `[difference] scale` setting | PR 397 |
| 6 SCAs 7 and 9 | their low detection is area lost: the finder missed any star within 4 px of a NaN (fixed by part 13's finder-mask); SCA 9's reference was coadded from SCA 8's frames | PR 391 |
| 7 ops | `job submit --job` reruns a failed row; rapidpipe's INFO lines in CloudWatch; `sets_late` in the pass line; a failed job holds only its own work; run 82 CLEAN 559/559 | PRs 389, 394, 395, 398, 399, 401 |
| 8 docs | the field rule and OpenUniverse across rapid_docs | rapid_docs 102 |

The night's grants closed the same day: the Spot interruption capture,
the three identity sequences past their imported ids, the job role's
idempotent write (Ben, 2026-10-24 14:02 UTC).

## Part 13: the unattended steps

From 2026-10-24 19:22 UTC each step is one task run unattended beside
others, with its pull requests as its record. Every run named is CLEAN by `check_run.sh` but run 83
(failed on purpose), runs 137 and 138 (failed on PR 465's
regression), run 158 (FAIL on the consumer only: the gate holds all but one of its sets), run 169 (the same: the gate holds all its sets) and run 171 (abandoned on a failed Gaia import). A row whose finding a later row superseded says so.

| step | what stands | runs | where |
|---|---|---|---|
| dev-takenow | the reference converges on dev: point-source FWHM mode (2.70 → 2.425 px), SExtractor seeing 0.25 and deblend 32, CLASS_STAR > 0.8 411 → 1,059 of about 4,300; coadd pixels identical | 46, 85 | PRs 406, 411 |
| err-tools | a tool's nonzero exit fails the job, exit 70, `ToolFailed` (tool, code, last 20 lines) on the row | 83, 84 | PRs 407, 412; rapid_docs 105 |
| differencer | SFFT published on one epoch: core +0.251 against ZOGY's +0.006; superseded by diff-flavor | 86 | PRs 408, 410, 413; rapid_docs 103 |
| err-publish | an empty expected product is refused unbound unless `empty_ok`; `loop` exits 1 and `job wait` 0 / 1 / 2 | 87 | PRs 409, 414; rapid_docs 104 |
| err-inputs | an unreadable stamp, a bad reference catalog or a missing `refimcatalogs` row fails the packet job naming it; nothing caught around the PSF fit | 90 | PRs 415, 417 |
| differencer-measure | on the same bytes, HLWAS injected: SFFT 256 of 600 against ZOGY's 542, false positives per epoch 385 against 228; OpenUniverse 24 against 35 of 410; superseded for HLWAS by sfft-rearm | 88, 89 | PRs 418, 419; rapid_docs 107 |
| dev-refresh | 9100 px references (peak 4.5 of 6 GiB), nothing downstream changed at `001_0001` SCA 8; dev's grading, `status` and `infobits` equal dev's on 288 references | 91 to 94 | PRs 416, 421; rapid_docs 106 |
| err-transient | a transient failure exits 75 on process and row; every failed row's `refusal` is `<Class>: <message>`; an empty first pass exits 64; `validate_run.py` fails a failed job | 95 | PRs 420, 424; rapid_docs 108 |
| diff-flavor | the published differencer is `[difference] diff_flavor`, shipped `zogy` (Ben, 2026-10-24 21:19 UTC) | 98 | PR 425; rapid_docs 110 |
| dev-columns | dev's sumrat, nneg and nbad on every SFFT candidate; sumrat > 0.4 keeps 0.997 of injected, 0.68 of noise; schema statement `database/2026-10-24-pixel-columns.sql` | 96 | PRs 422, 427; rapid_docs 112 |
| mig-quickstart | the README's Getting started (one HLWAS epoch against a throwaway `postgres:18`, 465 packets) and rapid_docs' loop page Starting a night, each followed verbatim | 97 | PRs 423, 428; rapid_docs 109 |
| gate-metrics | the gate also holds at `usable_fraction` < 0.9 and a registration offset > 0.25 px; replayed over 4,627 sets it holds run 72 SCA 9's three (usable 0.704) and nothing healthy | 98 | PRs 426, 430; rapid_docs 111 |
| rimtimsim-reader | `[intake] reader = "rimtimsim"`, overlay `rimtimsim-260622.toml`, WCS within 0.06 px; F213 and F087, 10 reference frames and 5 epochs each; F213 core −0.075 to −0.050; the 250513 truth does not describe the 260622 images | 99 to 101 | PRs 429, 437; rapid_docs 118 |
| dev-prefilter | under `sfft`, sumrat > 0.4 and a 2 px edge before the cap: 275 of 600 against raw SFFT's 256 and ZOGY's 542; `zogy` stays; superseded for HLWAS by sfft-rearm | 102 to 107 | PRs 431, 432, 434; rapid_docs 114 |
| sfft-core | SFFT's HLWAS core residual was the zero-filled DQ-masked science cores in its kernel fit; the HLWAS overlay carries dev's OpenUniverse SFFT block, read only under `sfft`: core −0.000026 | 108 to 111 | PRs 435, 436; rapid_docs 116 |
| gbtds-second | `r00340-gb3`, 266.71 −28.93 SCA 2 F146: difference 1,036 s, reference peak 4,514 of 6,144 MiB, 1,278 packets (part 13's gate-sci-psf reads 1,196 on `:87`); `gaia_dy_px` +0.27 | 112 | PR 438 |
| sfft-rearm | under the HLWAS OpenUniverse block SFFT with the prefilter detects 530 of 600 against ZOGY's 542 (losses at AB 26 and 26.5 only) at false positives per epoch 102 against 214; the overlay stays `zogy` | 113, 114 | PR 440; rapid_docs 119 |
| finder-mask | the PSF-fit finder and fit take the difference's non-finite pixels as the mask, filled from their neighbours for the finder: SCA 7 below AB 25 0.728 → 0.959; SCA 8 542 → 545 of 600, false positives unchanged | 115 to 117 | PRs 439, 442; rapid_docs 121 |
| mig-stale | AGENTS.md, CONTRIBUTING, README and the rapid_docs pages describe the tip | | PR 441; rapid_docs 120; rapid_systems 427 |
| flight-first | program 1049's four F158 WFI02 epochs, overlay `flight.toml` (HLWAS's DQ mask, no WCS correction): 328 packets; its hand reference for e4 superseded by ref-overlap | 118 | PRs 443, 445; rapid_docs 123 |
| ou-gain | OpenUniverse's `scalefacref` 2.2 is the socsim reference zero point (10^(0.4 × 0.8564) = 2.2006), not `sca_gain`; on the science's own it reads 1.018, outside 0.94 to 1.01, so the overlay stays | 121, 123 | PR 448 |
| self-contained | every live run's L2, truth and Gaia are in the inputs bucket (139 objects copied under `g0008-selfcontained/`, 489 verified in place); no run of 1 to 124 names an IMSS bucket | | PR 449; rapid_docs 124 |
| ou-zp | the science's own zero points with `sca_gain = 1.0` hold every line but false positives 493 against at most 492; landed on the overlay on Ben's ruling (2026-10-27) accepting the 493, no tolerance rule added | 125 | PRs 451, 492 |
| ref-overlap | a field's reference from every row before the bound whose `overlapfields` list it, of any SCA, as dev: flight e4 with no hand job; HLWAS injected 546 of 600 | 126, 127 | PRs 450, 452; rapid_docs 125 |
| gaia-pm | `[intake] gaia_proper_motion` carries Gaia's stars to the frame's mid-exposure, shipped `false`, `flight.toml` `true`: flight dy −0.56..−0.35 → −0.060..−0.038 px; acceptance failed on e4's dx −0.0909 against 0.09, the setting left in force; GBTDS SCA 2's offset is not proper motion | 128 to 130 | PRs 453, 454 |
| forced-growth | a set's `forced` rows are its objects times its window images; 4.83 M rows, 1.02 GB; on the breadth runs a field's rows grow quadratically in epoch, copies 0.57 of run 38's | 36 to 38 | PR 455 |
| diff-trim | the naive subtraction makes no PSF-fit catalog: RimTimSim F213 epoch 4571 difference 4,169 → 2,645 s, `sources` equal | 122, 124 | PRs 446, 456; rapid_docs 126 |
| err-edges-ops | the operations paths' 36 edge and cut rows binned; only `NotFound` exits 64, a stage's own error 70 with its traceback; `check_run.sh` FAILs a run with no packet set (run 85 CLEAN → FAIL); 181 packets | 134 | PRs 458, 460 |
| err-edges-sci | the science code's 13 rows binned: a failed catalog write, an unreadable required node and an empty background raise; a rejected declared input exits 65; 181 packets, equal to run 134 | 135 | PRs 459, 461 |
| rts-f213-core | a measurement, not taken: `reference_psf = "science"` on RimTimSim F213 epoch 4571 brings the core inside (−0.0694 → −0.0044) and the ring further out (−0.0339 → −0.0557) | 124, 133 | PRs 462, 463 |
| mig-contracts | `run(job)` is the one stage contract; `admit`, `finalize`, `run_stage`, the `stage` and `selftest` verbs and `Storage` deleted; 181 packets, equal to run 135 | 136 | PRs 464, 466; rapid_docs 128 |
| field-children-apply | the five 2026-11-04 files applied on SMDC 2026-11-07 04:55:09 to 04:58:03 UTC (runbook §13, `apply-dated-sql.sh` from rapid-rusholme's own role, Batch idle, no lock): `a-retire-runs-1-68` deleted 745,777 object-less `packets` and 4,524,605 `forced` rows of runs 1 to 68 (PR 533's counts exactly); `sources-children` moved 3,654,283 rows; `xsources`; `field-children` moved 656,621 objects, 1,001,093 memberships, 991,825 packets and 7,440,915 forced rows in 81 s; `xobjects`. Counts before and after: packets 1,737,602 → 991,825, forced 11,965,520 → 7,440,915, sources and objects unchanged, 3,004 children of five parents, 0 before. Ruling: retire, not a legacy child or a fresh database (Ben, 2026-11-07 04:18 UTC); the apply under his yolo of 04:37 UTC | | PRs 533, 534; rapid_docs 168 |
| gate-sci-psf | under `science` the core, ring and registration stars come from the reference catalog; GBTDS gb3 on `:87`: core −0.036 to −0.048, ring −0.038, registration at most 0.015 px, 1,196 packets; replayed at `min_epochs` the gate holds every epoch on core; `:85` and `:86` carry PR 465's `ring_count` regression, fixed by PR 468 | 137, 139 | PRs 465, 468, 470; rapid_docs 130 |
| dead-trim | the code nothing called is deleted; run 141 (every job on m6a) 181 packets, core and ring equal to run 136; run 140's 180 came from an r6i reference | 138, 140, 141 | PRs 467, 469, 471; rapid_docs 129 |
| release-v0.13 | the tip `e7f042f9` tagged `rebuild-v0.13` (annotated, the v0.12 JSON shape; docs-only past `9f4c54f6`), its image built on base `base-39826742678-1` (digest `7ab782c1…`), `rapid-rebuild:88` and `rapid-rebuild-production:79` registered by the deploy hook with `RAPID_RELEASE_IDENTITY=rebuild-v0.13`, the pins snapshot written (2026-10-25 23:58 UTC); proved on Batch by release-proof: run 142 (dataset `r00342-v013`, the HLWAS null epoch 4040101 on `rapid-rebuild:88`, reference on m6a.2xlarge) CLEAN with 181 packets, core −0.0010316, ring +0.0017106, 828 / 500 candidates kept, 25 at S/N > 20, equal to run 141 | 142 | tag rebuild-v0.13, PR 475 |
| window-gunzip | each gzipped window file is decompressed once per packet job, to a plain file beside its staged copy that forced and the cutouts both read (the trigger's difference and science images were read twice); on `rapid-rebuild:89` (m6a) the null epoch's packet job 18.18 → 15.27 s against run 142's, 181 packets, core and ring equal, packet content equal but for processing time and row ids | 143 | PR 476 |
| port-schema-07 | the packets are alert schema 00.07 (`rapid.v00_07`, dev 883e3876), the eight Roman observation identifiers and `survey` filled from the official `exposures` row intake writes and `surveys`, `reliability`, `reliabilityThreshold` and `reliabilityVersion` null; `exposureTime`, null on every packet before (the join keyed `exposures` by the difference job), filled; schema statement `database/2026-10-26-exposure-identifiers.sql` (eight nullable columns, no backfill) applied 2026-10-26 21:17 UTC; on `rapid-rebuild:90` (m6a) the null epoch's 181 packets carry all eight identifiers, `survey` SOCSIMS, reliability null, core and ring equal to run 143 | 144 | PR 481; rapid_docs 136 |
| sfft-default | the published differencer is SFFT with dev's prefilter, `[difference] diff_flavor` shipped `sfft` (PR 485 re-landed as 490 on Ben's acceptance of run 146, 2026-10-26 23:27 UTC); injected passes 4 to 6: 533 against ZOGY's 546 of 600, false positives per epoch 102.7 (119) against 213.3 (233); on `rapid-rebuild:93` (`0b7492fc`, `sha256:ed1dc64e…`, production `:84`) the null epoch's 86 packets, core +0.000445, ring −0.007365, against run 145's 86, +0.000463, −0.007423 (each run's reference built by its loop: rfid 90113 against 90110, both 3 frames, cov5percent 11.58) | 145, 146, 151 | PRs 485, 486, 490; rapid_docs 139 |
| rb-port | dev's RuBR-AT real/bogus score (`compute_rb`, model `2026-10-06_canonical9_seed42`) on every SFFT candidate, computed in the difference job, then by a sidecar venv holding TensorFlow 2.20.0 and Keras 3.15.0 (in process on onnxruntime since rapid-onnx), loaded as `sources.rb` and `rblabel`, nothing cut on it; parity with dev's own code on 20 candidates: max score difference 0.0, labels equal; schema statement `database/2026-10-27-real-bogus.sql` (two nullable columns, no backfill) applied 2026-10-27 02:11 UTC; on `rapid-rebuild:94` (`cb4ba528`, `sha256:e582cd19…`, production `:85`) injected epoch 4040101: 155 of 266 packets scored (run 146: 0 of 268), each equal to its `sources.rb`, threshold 0.5134, version `2026-10-06_canonical9_seed42`; 111 unscored (a NaN, a DQ-masked pixel, in the 64 px difference window, dev's rule); packet purity 0.64 (171 of 266) → 0.99 (99 of 100) at the threshold, detected 180 → 99 of 200; detected and false positives 180 / 95 against run 146's 180 / 97 | 152 | PRs 493; rapid_docs 140 |
| sfft-block-base | dev's OpenUniverse `[difference.sfft]` block (cross-convolution, segmentation, gain-match catalogs, bsmask 50 / 100) is the base's and the HLWAS overlay drops it, HLWAS's resolved settings byte-identical (PR 495); on `rapid-rebuild:95` (`776bdc3b`, `sha256:c9c4ecfd…`, production `:86`), one epoch each, no `diff_flavor` override: HLWAS null 4040101 86 packets, core +0.000463, ring −0.007423, 293 / 293 candidates / kept against run 151's 86, +0.000445, −0.007365, 291 / 291 (rfid 90119 against 90113; run 145's rfid 90110 read 293 / 293, +0.000463, −0.007423, to the digit run 153's; cause of the spread unassigned); OpenUniverse 28737 detected 4 of 56, false positives 496, core −0.0057, ring −0.0005, candidates 1,300 against run 125's (ZOGY) 4 of 56, 493, −0.0202, +0.0136, 2,593; flight 1049 e4 core +0.0097, ring −0.0122, usable 0.781, 324 packets, difference 866 s against run 126's +0.0013, −0.0050, 0.781, 328, 222 s; the gate at `min_epochs` sends OpenUniverse's set under both and holds flight's under both on usable; GBTDS gb3 (epochs 2014201 and 2171201, run 157) and RimTimSim F213 4571 (run 156) fail every difference job, SFFT's kernel solve `Singular matrix`, exit 70, after about 60 and 33 minutes in SFFT (science frames of 144,464 and 82,866 SExtractor sources); RimTimSim's second attempt failed the same, after 52 minutes; no overlay pinned: OpenUniverse's SFFT set sends, and flight's, GBTDS's and RimTimSim's ZOGY rows (126, 139, 124) are held themselves; what GBTDS and RimTimSim publish is Ben's open ruling | 153, 154, 155, 156, 157 | PRs 495; rapid_docs 141 |
| socsims-1021 pilot | `dev`'s socsims lite FITS read (`[intake] reader = "socsims-lite"`, overlay `gbtds-r00340-fakesrc`, `loop --expids`, `[psf.epsf]` per SCA) on `rapid-rebuild:96` (`e99f3852`, `sha256:b7146c67…`, production `:87`); Russ Laher's 10/20/2026 subset, the 72 images of pass 5 observation 3 visits 61 to 64 (`--passes 2,5 --expids 2000000-2999999,5036101-5036401`, exactly req6's inputs), drained clean under `dev`'s socsims `[difference.sfft]` block, no `Singular matrix`: 2,603 intakes, 72 references of 25 pass-2 frames each (10/20's 109 had 25), 72 differences 658 / 760 / 853 s, 72 packet jobs, 29,555 packets; every difference fills the 500 cap (candidates 3,425 / 7,121 / 16,742); core +0.024 / +0.065 / +0.114, ring −0.022 / +0.021 / +0.072, usable 0.9986 or more: the gate holds all 72 sets (71 on the core), none sent, so `check_run.sh` reads FAIL on this run by its rule; Gaia DR3 through the file's WCS median (−0.004, −0.004) px over 2,603 frames, no `rederive_wcs`; reference membership equals Russ's 10/20 mosaics' `INFILnnn` on 45 of 72 fields, the rest 22 to 24 of 25 shared (`dev` breaks an `mjdobs` tie by distance from the tile centre) | 158 | PR 498; rapid_docs 142 |
| socsims-1021 window | Russ Laher's 10/21/2026 window, all 1,998 images of pass 5 observation 1 visit 25 through observation 3 visit 64 (111 exposures, `--passes 2,5 --expids 2000000-2999999,5012501-5036401`), published under run 158 on `rapid-rebuild:96`, six on `:97`: 1,998 differences and 1,998 packet jobs, 0 failed; 109 references (37 new) of 25 pass-2 frames each; difference 656 / 844 / 1,818 s; drain 08:44 to 11:07 UTC, 614.5 vCPU-hours of Batch attempts (intake 60.3, reference 2.7, difference 470.5, packet 81.0); the gate holds 1,997 of 1,998 sets (1,993 on the core, median +0.066; 4 on the ring). Six SCA-18 differences failed (exit 70) in the pixel columns' 64 px background: photutils 3.0 drops every mesh box that keeps under 90 % after the 3-sigma clip, and these heavy-tailed SFFT differences keep 88.5 %; `dev` measures on the image itself, so does PR 500 (`4ebff8a6`, `sha256:e8058891…`, production `:88`), and all six published on it. The run's bound 61685.81344 rounds the window's start up: its first exposure (visit 25, 61685.8134375) fell before it, was never differenced by the loop, and was hand-submitted under the run in the loop's job shape (18 differences, 18 packets; no reference took a visit-25 frame) | 158 | PR 500; rapid_docs 143 |
| socsims-1021 check and page | run 158 checked whole: validate lineage, tables, catalog, forced and counts PASS (0 failed, 0 pending), its packets check (about 159 GB of Avro) stopped unfinished at two hours, the reader 1,998 / 1,998 sets clean, the consumer 396 / 396 packets of the one sent set; against Russ's req7 image by image (1,998 of 1,998 matched by file name, his four SFFT sums reproduced exactly) the SFFT positive SExtractor count is the same (ratio median 1.000) and the PSF-fit count 1.154 times his (Q1 1.121, Q3 1.174; median 11,856 against 10,396 per image), cause not read; 15 panels read: the scene removed on 13, partly on 2 (one SCA 2 pointing, visits 30 and 66, a diagonal dipole at every star, the same in Russ's own SFFT difference of jid 146218); the gate holds 1,997 of 1,998 sets (core 1,993, ring 4), the one sent (packet job 31648) having no residual stars to measure; the team page is the rapid_docs log post of 2026-10-27, with the galleries under the run's `qa/pilot/` and `qa/full/` | 158 | rapid_docs 144 |
| outage-probe-prep | `rapidpipe outage-probe` (temporary) meets the Thursday database bracket with one size-three array job on the prompt queue per window, scheduled by two one-shot EventBridge Scheduler entries at 14:58 UTC on 2026-10-29 and 2026-11-05 (`--until` 16:15 UTC, `rapid-rebuild:98`, image `rebuild-dd9f97f5`): 0 fresh login, 1 idle connection, 2 transaction in flight. Dry run on the canary's loopback pooler: under a 75 s PAUSE a fresh login gives up after 57.5 s (exit 75; `auth_query` blocks, the client's 10 s connect timeout fires five times) and its retry completes at RESUME, while the idle connection and the in-flight transaction wait it out; PAUSE waits 2.6 s for the open transaction; a refused pooler spends the client's budget in 7.5 s; `systemctl restart pgbouncer` (SIGTERM) waits for connected clients, while a safe shutdown and start (3 s) severs the idle connection, which the client reopens in 3.5 s. outage-probe-read reads both windows and sets the client's budget | none (Batch array jobs, outside runs) | PRs 510, 511; rapid_docs 147 |
| outage-probe-read | The two windows read. 2026-10-29: array `ce9d80e9`, three children SUCCEEDED on attempt 1, exit 0, slowest extra 0.353 s, bracket not met (the 15:00 UTC window failed at the canary; the hand windows rebooted rapid-db after `--until`). 2026-11-05: no array; the schedule's `SubmitJob` (14:58:17 UTC) was refused, `rapid-rebuild:98` having been deregistered 2026-11-03 19:23 UTC, so the live bracket was never observed by a job. The budget is set instead from the window executions' own rapid-db records, reboot branch, fence marker (PAUSE) to the reopen's first accepted login: 177.7 s (`97d2f5df`, 10-22), 178.1 s (`0978f41b`, 10-29), 177.8 s (`5c03b987`, 11-05: PAUSE 15:13:51, kernel 15:16:37.8, postgres ready 15:16:46.1, pooler listening 15:16:48.35, first login 15:16:48.38 UTC). `rapidpipe/db/connection.py` retries a connect for 300 s (`DEFAULT_CONNECT_RETRY_S`, 178 s plus 120 s headroom) in place of five tries (57.5 s under PAUSE, 7.5 s refused), and its first refusal logs the maintenance lock's holder once; the probe verb is deleted | none (window records) | this PR; rapid_systems and rapid_docs PRs |
| gaia-mirror | the Gaia product is one mirror per release read as a cone per chip, not a box per dataset (rapid_docs `decision-gaia-mirror`, Emily Everetts, 2026-10-29): `dev`'s catalog store and cone readers (NED, NED-LVS, Gaia; a41c4d7b) ported as `rapidpipe.science.catalogs`, `python -m rapidpipe.science.catalogs.store ingest-gaia` builds the mirror once per release into the catalogs bucket under `gaia/DR3/` (rapid_systems' `roman-rapid-catalogs`, proposed with this step); the import scope's `gaia` names the prefix (`"partial": true` for a developer's copy of some leaves) and copies nothing; the packet job reads the chip's cone widened by the largest proper motion over the epoch offset and records the release, the epoch, the cone and the row groups read in its manifest's `packet.gaia`; the intake's WCS offset metric reads the frame's cone. The team's mirror is not yet built; the live runs' boxes stay bound to those runs | none yet | rapid_docs gaia-mirror |
| catalog-matches | the packet's NED and NED-LVS matches join Gaia (rapid_docs `decision-catalog-matches`, Emily Everetts, 2026-10-30): `dev`'s `build_nedcat` to `match_lvscat` in `science.alerts.crossmatch`, the copies under the catalogs bucket's `ned/36.1_20260527_v2/` (NED release 36.1_20260527_v2 re-cut to order 6, NED-LVS `NEDLVS_20260424` as Parquet), `catalogs` rows named by kind and registered by the import scope's `ned` and `lvs`; `[packet] gaia_match`, `ned_match`, `lvs_match` shipped on, the loop requiring every switched-on copy, and every named match best-effort: a copy that cannot be opened or serve the chip's cone ships its field null with the reason in the manifest's `packet.catalogs.<name>` and the set's `catalogs_failed`, the set still issuing. The NED copies are not yet built; the README's run switches the two off | none yet | rapid_docs ned-lvs |
| sfft-block-base (2026-11-07) | dev's socsims `[difference.sfft]` block on the GBTDS and RimTimSim overlays (Ben's ruling 2026-11-07, sfft-singular), no ZOGY fallback (`diff_flavor` retired); on `rapid-rebuild:103` (`63243090`, `sha256:fc38d659…`), one epoch each, a fresh dataset and run apiece, against the latest row for the sample: GBTDS gb3 2014201 completes (157 failed), core +0.0529, ring −0.0177, difference 5,324 s against ZOGY 139's −0.0485, −0.0386, 889 s; RimTimSim F213 4571 completes (156 failed), core +0.0510, ring +0.0907, 32,132 of 123,630 positive candidates above S/N 20, difference 8,317 s against ZOGY 124's −0.0694, −0.0339, 2,643 s; HLWAS null 4040101 core −0.0030, ring −0.0013, 293 packets against SFFT 153's +0.0005, −0.0074, 86 and ZOGY 150's −0.0010, +0.0017, 181; OpenUniverse 28737 detected 12 of 56, false positives 1,989, core −0.0068, ring −0.0017 against ZOGY 125's 4, 493, −0.0202, +0.0136; flight 1049 e4 core +0.0106, ring −0.0163, usable 0.781, 813 packets against ZOGY 126's +0.0013, −0.0050, 0.781, 328; every count rose with the tip's uncapped two-sign sources (PR 529) and `max_alerts` 2000 (PR 531), so counts do not compare with the earlier rows; `check_run.sh`'s reader query had failed on every run since field-children (PR 536); run 161 (flight) failed its packet job on `external`'s key, rerun as 165 | 160, 161, 162, 163, 164, 165 | PRs 535, 536; rapid_docs 169 |
| rapid-onnx | the RuBR-AT classifier runs in the difference job's process on onnxruntime 1.31.1, the model the checkpoint's ONNX export (`rubrat-onnx/2026-10-06_canonical9_seed42`, the inputs bucket being write-once), loaded once per job; the TensorFlow sidecar layer and its lock gone, no TensorFlow or Keras in the image (5.62 → 4.02 GB, ECR 2,688 → 2,055 MB); sip_tpv from the installed 1.1. Parity on run 152's candidates against the sidecar: labels equal on all 917 positive and 742 negative rows, max score difference 1.6e-6. On `rapid-rebuild:104` (`12db1a28`, `sha256:5cdc0f65…`) epoch 4040101's difference published, 1,315 and 1,270 rows scored, `rb_s` 33.0 s on m6a.2xlarge; the loop stopped before the packet (the dataset has no NED or LVS row) | 166 | PRs 539, 542; rapid_systems 491, 492; rapid_docs 172 |
| rapid-python-stasis | the image's environment, rapid_systems' rapid-python RPM, is STASIS's shape (rapid_systems 494): conda-forge python 3.13 and pip, everything else one hash-pinned pip lock of 261 packages compiled against the newest non-rc STASIS delivery's pins (`ROMANDP-1.1.0+26Q4_B23`) on the Roman stack list's 28 names, two overrides (`sip_tpv>=2`, `astrocut>=1.4`), relocked weekly; 449 → 284 locked packages, envhouse 2.61 → 0.85 GB. `rebuild` at `bf1bf83c` built on `base-42418415958-1` (`rapid-python-2026.11.07-2`: python 3.13.18, onnxruntime 1.31.1, sip_tpv 2.0), the import gate passing; `rapid-rebuild:105` (`sha256:241af5ab…`), 3.90 GB against `:104`'s 4.02 GB (ECR 2,055.3 MB against 2,054.7 MB); epoch 4040101's difference published on m6a.2xlarge in 5 min 52 s, 916 of 917 and 742 of 742 rows scored, `sources.rb` on all 727, `rb_s` 21.5 s, peak RSS 19.4 GB; the loop stopped before the packet as run 166's | 167 | this PR; rapid_systems 494 |
| rapid-python-314-live | the first pipeline job on python 3.14 (rapid_systems 495: conda-forge python 3.14, the same 261-package lock): `rebuild` at `0613b2ea` built on the newest base, `base-42441425467-1` (`sha256:48af6eec…`, `rapid-python-2026.11.07-3`: python 3.14.10, numpy 2.5.2, astropy 8.0.1, onnxruntime 1.31.1, galsim 2.8.5, romancal 1.1.0, sip_tpv 2.0), the import gate passing; `rapid-rebuild:107` (`sha256:3ea2d6c4…`), 3.93 GB against `:106`'s 3.90 GB (ECR 2,068.0 MB against 2,055.3 MB); run 167's layers and run 168's packet switches: epoch 4040101's difference published on m6a.2xlarge in 4 min 13 s, 916 of 917 and 742 of 742 rows scored, `sources.rb` on all 727, `rb_s` 21.9 s, peak RSS 19,404,936 KiB against run 167's 19,423,976; the packet job sent 338; `check_run.sh` CLEAN | 170 | this PR; rapid_systems 495 |
| licence-audit | the public repository's per-component licence table and the purge set for the switch to `rebuild` (rapid_docs log post 2026-11-08: 28 paths here, one `rapid-cmodules` spec edit in rapid_systems, nothing deleted now); `c/common/numericalrecipes/selectkthvalue.c`, Numerical Recipes' `select` in structure, rewritten as Hoare's quickselect: `bkgest` built before and after with the `rapid-cmodules` spec's lines writes data arrays byte-equal and headers equal but `DATE` on run 12 difference job 1895's science image and resampled reference, 2.9 → 1.9 s per image; `rapid-cmodules` 1.0.0-8 pinned to `f1eae15e` | 12 (inputs) | PRs 551, 552; rapid_systems 499; rapid_docs 178 |
| stage-timing | each step's seconds the packet and difference stages time are top-level manifest metrics, so `job_metrics` carries them (PR 550; each defined in its stage's docstring): packet `packet_read_s` (the one new timer), `packet_forced_s`, `packet_matching_s`, `packet_cutouts_s`, `packet_assembly_s`; difference `refpsf_s` and `gzip_s` (timed, now written) beside `pixel_columns_s`, `rb_s`, `xsources_s`; the SFFT solve and the catalogs are untimed. `rapid-rebuild:108` (`3d9ed5f5`, image `rebuild-3d9ed5f5…-48af6eec`, `sha256:33ffd98b…`), the Exercise arc's revision. Run 170's shape on `r00342-inj1` epoch 4040101: the difference job 252 s (170: 253 s): `rb_s` 23.3, `xsources_s` 15.0, `refpsf_s` 9.4, `gzip_s` 8.2, `pixel_columns_s` 4.3, about 192 s untimed; the packet job 21 s (170: 22 s), 338 packets: `packet_cutouts_s` 8.2, `packet_forced_s` 5.8, `packet_read_s` 2.3, `packet_assembly_s` 2.1, `packet_matching_s` 0.8. Against run 170: `sources` 727, `xsources` 435, forced rows 336, the packets index 338, external 4 and the rb summaries equal; the Avro records equal but `diaForcedSourceId` (derived from the image's row id) and `diffimages` but `rfid` and the gzip checksum (FITS `DATE`); `check_run.sh` CLEAN. Run 171 holds a failed Gaia import (an unset `AWS_DEFAULT_REGION`) and was abandoned | 172 | PR 550; this PR |
| nightly-drift-gate | the science checks gate something: rapid_systems' operations row `nightly-drift` (daily 06:00 UTC on rapid-admin, `op-nightly-drift.sh`) runs injected epoch 4040101 of `r00342-inj1` in run 172's shape at the newest ACTIVE `rapid-rebuild` revision, checked out at the commit its `RAPID_RELEASE_IDENTITY` names, under a dataset and run of its own (`nightly-drift-<UTC stamp>`), then `check_run.sh` and `compare_runs.py --spread scripts/drift-spread.toml` against the previous nightly run (172 before the first), and closes the live binding; a red column or a failed step fails the row, which pages the alert topic. The spread is runs 152, 167, 168 and 170's range: packets 266 to 338, core −2.605e-05 to −2.555e-05, ring −0.0092202 (both ends to 7 places), detected at the threshold 99 to 171, false positives 95 to 149, difference 226.1 to 350.5 s (three code states, so wide; 168, 170 and 172 equal bar the seconds). `rapid-rebuild:109` (`7cfb6df7`, image `rebuild-7cfb6df7…-48af6eec`, `sha256:91fbaab3…`); the hand run of the row's runbook (2026-11-08 08:39 to 08:51 UTC) made run 181: CLEAN validate 6/6 reader 1/1 consumer 338/338, 338 / −2.555e-05 / −0.00922 / 159 / 149 / 261.4 s, GREEN against run 172; first scheduled night 2026-11-09 06:00 UTC | 181 | PR 554; this PR; rapid_systems 500; rapid_docs 179 |
| ou-pointing-intake | every OpenUniverse pointing passes intake: the `openuniverse` reader leaves `OBSERVTN` undefined like its other Roman identifiers (PR 556), so the pointing, an index into the observing sequence and past 32,767 from 42982 on, no longer overflows `exposures.observation smallint` (dev's migration 20261015, unchanged); it stays in the file name, the source key, the `expid` and the file's HIERARCH meta. `rapid-rebuild:110` (`586b9246`, image `rebuild-586b9246…-99773e02`, `sha256:8627f46a…`, on licence-audit's base `base-42460497886-1`). Run 80's shape (H158 SCA 10, six-frame reference 247 to 2172, `before_mjd` 62026.3, ten epochs) under dataset `bl-ou10`, run 173's layers (settings hash equal): 16 of 16 intakes published (173: 12, pointings 42982, 44137, 56457, 57227 failing exit 70 `NumericValueOutOfRange`); `check_run.sh` CLEAN validate 6/6 reader 10/10 consumer 3,131/3,131; 410 evaluated (run 80's 410), 73 detected, 66 alerted, AB 24 9 / 9 and 25 14 / 14 detected; false positives per epoch median 321 (235 to 542); core +0.0032, ring −0.0043 medians; 3,633 packets in 10 sets, one held (16032, `ring_fraction` −0.0163 beyond ±0.015, the hold run 173 predicted); difference 468 s median (345 to 1,025). On the six epochs both runs share, core and ring equal to 1e-7, candidates within 2 and detected equal; false positives +1 on 14492, +2 on 16032, −1 on 29507 | 182 | PR 556; this PR |
| publish-pool-wedge | a publisher never waits on field locks holding a pool connection (PR 558): run 177's (baseline-fakesrc, 1,998 images, `rapid-rebuild:108`) about 800 publishers waited in `pg_advisory_xact_lock` inside their publish transactions, each holding one of the pipeline's 800 pgbouncer server connections (transaction pooling), while the holder sat idle in transaction in `catalog.attach`'s founded × others loop (job 40630, attributed by start time, 22 fields and pair count, not by pid: 14,343 × 88,213 = 1.27e9 pairs, about 10 min); every other client of the login queued until `query_wait_timeout` closed it. The publisher now takes its fields' locks all or none with `pg_try_advisory_xact_lock` and, when one is held, rolls back and tries again after a jittered wait (0.5 s doubling to 10 s); `attach` tests one declination band (40630's sizes 340 s → 0.12 s, outputs identical). `tests/db/test_publish_pool.py`, six publishers through a pgbouncer pool of three into overlapping fields, fails on 4797651b (2 connections waiting on field locks, a holder idle 9.9 s, the bystander closed, 3 of 6 publishers dead) and passes after. `rapid-rebuild:111` (`36cc644c`, image `rebuild-36cc644c…-99773e02`, `sha256:d7c5a193…`). Run 172's shape on `r00342-inj1` epoch 4040101: `check_run.sh` CLEAN validate 6/6 reader 1/1 consumer 338/338; objects 342, memberships 342, xobjects 338, xmemberships 338, equal to 172; candidates 479 (172: 478), core −2.668e-05 (outside the nightly spread's −2.605e-05 to −2.555e-05; the difference stage is unchanged here), detected 192, false positives 149, difference 281.6 s. The window-scale proof is baseline-fakesrc's continuation | 184 | PR 558; this PR; rapid_docs 181 |
| packet-memory | the packet stage's `[batch.memory_mib] packet` 2048 → 5120 MiB (PR 560), the largest 2,000-packet peak times about two: run 180's five F087 packet jobs (every one OOM at 2048, exit 137) resubmitted at 8,192 MiB on `rapid-rebuild:108` peaked 2,246 to 2,443 MiB, rising with the forced window, beside run 179's F213 2,094. On `rapid-rebuild:112` (`41d671e7`) with no override, fresh dataset `bl-rts-f087b` (run 185 intake to differences on `:111`, run 186 the packets): five of five packet jobs published on their first attempt, peaks 2,285 to 2,466 MiB, packet 86.7 to 131.6 s (read 8.2 to 11.6, forced 11.0 to 54.3, matching 2.5 to 4.2, cutouts 42.8 to 45.0, assembly 13.8 to 14.3); `check_run.sh` FAIL validate 6/6 reader 5/5 (2,000 packets a set) consumer 0/0: the gate holds all five on `core_fraction` +0.105 to +0.128, F087's own, so nothing reaches the topic | 179, 180, 185, 186 | PR 560; this PR |
| baseline-record | the Exercise arc's baseline in one place, rapid_docs' log post "exercise 2026-11" (`log/2026-11-08-exercise-2026-11.md`): one row per dataset run on `rapid-rebuild:108` (HLWAS null 175 and injected 176, OpenUniverse 173, GBTDS gb3 174, flight 178, RimTimSim F213 179 and F087 180, the fakesrc window's attempt 177 partial to 10:12 UTC) and the fix runs after it (OpenUniverse 182 on `:110`, F087 185 and 186 on `:111` and `:112`, the window 187 on `:112`); the per-stage `job_metrics` seconds with each job's untimed remainder; on run 187's 2,961.5 vCPU-h `rb_s` 37.5%, `xsources_s` 28.5%, the difference's untimed part 22.8%, the packet's untimed part 5.6% (361 of a 541 s median, at most 14 s on every other run); the four failures and their fixes (rapid 556, 558, 560; rapid_docs 180) and the window-scale validation left to flow-schema-findings | 173 to 180, 182, 185 to 187 | rapid_docs 182 |
| xsources-rb-profile | the X path's two steps profiled on run 187's difference job 46889 (the median's nearest, 4,735.7 s) replayed locally in `rapid-rebuild:112`'s image, unpublished, its SFFT PSF-fit catalogs equal to Batch's and its `xsources` and `sources` equal but `pid`: scoring is `onnxruntime` inference (97.4% at one thread, about 14 ms of CPU per source), the xsources fit photutils' per-source TRF (87.9%); one vCPU locally `rb_s` 580.1 and `xsources_s` 573.9 s against Batch's 2,676.4 and 832.7 (co-tenancy and the r6i vCPU, neither verified); onnxruntime pins 15 of its 16 pool threads to vCPUs 1 to 15 whatever the affinity; leads on `exp/xsources-rb` (`98a342fe`, not merged): one thread, no spinning and batch sizes 64 and 1,024 identical and no cheaper (555.7 to 634.1 s), the fit in one process identical (82.1 against 85.5 s), a batched fit 36.7 s and not identical | 187 (job 46889, replayed) | rapid_docs 185 |
| memory-diet | the difference job's anon peak cut by one lead, SFFT's subtraction pass without its two kernel-phase stacks (PR 576, `03f79e9c`): sfft 1.7.3's NumPy subtraction filled `Kab_Wla` and `Kab_Wmb`, 19 full-frame complex128 planes each, 9,695 MiB of run 212's job 66156's 15,014 (the replay, in its own container, sampled by process and step every 0.25 s; `exp/memory-diet` `5c6fbf3b`'s `scripts/memory_diet/replay_job.py`, never merged); `modules/sfft/sfft_lowmem.py` computes one row and one column of those powers and hands the library's compiled `Construct_FDIFF` zero-stride views, every other step the library's; the job 15,014 → 6,238 MiB with its 19 outputs equal; run 217 (control, `0b22ff07`, `rapid-rebuild:120`) against run 218 (`8d9fd1df`, `:121`) on run 187's SCA 3: difference anon max 14,999 → 6,703 MiB (median 14,731 → 6,317), sources 1,141,786 and xsources 2,537,235 rows and the 220,000 packets' triggers 0 differing at full precision, counts per expid and final-state holds (109) equal, the packets' history differing only by publish order as runs 212 and 216 of identical code do; the lowest packing step, 9,100 MiB (7 per 64 GiB), fits; the ask unchanged, Ben's (rapid_docs 199, the exercise post's "Memory diet"; `decisions.md`, Pending team review) |
| publish-analyze | the publisher runs no `ANALYZE` after its publishing commit, autovacuum keeps the statistics (PR 581, `35766464`; rapid_docs 202): its post-commit `ANALYZE` statements ran in one transaction, a plain table first (`diffimages`, `external`), and `ANALYZE`'s self-conflicting `ShareUpdateExclusiveLock` held to the transaction's end serialised every publisher of the stage (run 215: 794 sessions queued, 379 published differences ended by the 4 h attempt timeout, the loop's longest submission gap 6,232 s; sampled live at its end, one holder and 122 waiters on `external` in one chain); the stages' child reads plan and run the same on a never-analysed copy (worst 131 against 82 ms, once a packet job); the holder of 01:39 to 03:20 UTC is not recoverable (`log_lock_waits` off). `rapid-rebuild:123` (image `rebuild-35766464…-9638d5c5`, `sha256:27558201…`). Run 219, the fakesrc window (run 187's inputs, difference 15,360 MiB): loop exit 0, 0 of 8,616 attempts killed, 0 `ANALYZE` waiters in 2,468 samples, drain 3 h 14 m 41 s, job vCPU-h per image 1.04, host vCPU-h per image 3.29 complete against run 187's 5.25; SCA 3's 73 equal-reference expids equal to run 215, the other SCAs' moves all on references whose `(mjdobs, rid)` frame order differs between runs | 215, 219 | PR 581; this PR; rapid_docs 202, 203 |
| xpath-compare | the X-path baseline against `dev`: run 169 (`rapid-rebuild:106`, `rebuild` `1f75f8e8`, the socsims-1021 pilot slice) beside Russ Laher's IMSS reqid 8 on the same 72 images, both scored against the fakesrc truth; the tables, the gate's disposition, the known differences and what is not claimed are rapid_docs' log post "the X-path baseline, 2026-11" (`log/2026-11-10-xpath-baseline-2026-11.md`), the working set under the outputs root's `169/qa/xpath-compare/` | 169 | rapid_docs 204 |
| run-scoped-reads | `objects_in` and `xobjects_in` of (fields, run), the run's filter inside each child's query (PR 586, `9f9ca040`): schema statement `database/2026-11-10-run-reads.sql` (`field_run_rows`, `objects_in(integer[],bigint)`, `xobjects_in(integer[],bigint)`; the one-argument readers kept) applied as `postgres` on rapid-db 2026-11-11 04:21:35 UTC (SSM command `ec7c6f41`), before `rapid-rebuild:127` (image `rebuild-9f9ca040…-576304f3`, `sha256:3ddef7e0…`) registered at 04:23 UTC; `rapid-rebuild-production` stays at 91. Run 229, the fakesrc window on `:127` (throughput-record-2), incomplete: the difference stage's reads stopped spilling (`step_associate_s` median 3.2 s, SMDC temp 1.22 TB over the window against run 228's 16 TB, most `BuffileWrite` sessions 304 against 543), and the packet stage's whole-field `ORIGINS_SQL`, `MEMBERSHIPS_SQL` and `REUSE_SQL` became the wall (313 at once); 1,029 of 1,980 differences published, 951 failed in the publisher on the field-lock backoff's float overflow at try 1,024, fixed by PR 587 (`7ff8e7d6`) | 228, 229 | PRs 586, 587, this PR; rapid_docs 209 |
| packet-field-reads | the packet stage's three field reads with their filters inside each child's query, of every run: `packet_origin_rows`, `packet_membership_rows`, `packet_reuse_rows` (both catalogs through the parent's row type), schema statement `database/2026-11-11-packet-reads.sql` applied as `postgres` on rapid-db 2026-11-11 09:38:40 UTC (SSM command `32bf17be`) before this PR merged; no image registered. At rest on SMDC, read-only, nothing on the lanes: 12 of run 229's packet jobs (the four slowest `step_read_s`, 5,994 to 6,305 s, in fields holding 38 runs' rows; the four with the most reused sets, 17 each; four in fields holding 39 runs' rows, the most), the three reads of both catalogs, 60 of 60 identical old against new (2,005,044 rows); the xsources reads run 229 made 0.744 → 0.023 s median, 39.67 → 4.14 s total, 23,250 → 0 MB temp written (`EXPLAIN (ANALYZE, BUFFERS)`). The loaded measurement against run 229 is throughput-record-3's | 229 | this PR; rapid_docs (findings page) |
| throughput-record-3 | `rapid-rebuild:128` registered 2026-11-11 09:58 UTC from `rebuild` `0fd55314` (PRs 587, 589), image `rebuild-0fd55314…-43d1889c` (`sha256:03740de7…`), on base `base-42958398947-1` (`43d1889c`, the newest at build); `rapid-rebuild-production` moved with it by the deploy hook's design. Run 231, the fakesrc window on `:128` on `rapid-queue-prompt`, drained 1,980 of 1,980 (0 failed, 0 OOM, loop exit 0, 3 h 43 m 04 s): packet `step_read_s` median 12.4 s (run 229: 1,660), 0.4 % of host-hours (35.2 %), packet reads at once 29 (313), SMDC temp 154 GB (1.22 TB); field-lock wait median 151 s among waiters (544). Not accepted: the merge bar against run 219 failed on its equal-reference expids (scored counts equal 0 of 1,207; SCA 3 `rb` over 1e-6 on nearly every row), with the settings hash run 229's. The cause is the base: `:127`'s was `576304f3`, and `43d1889c` moves photutils, romancal, scipy, numpy, astropy and more. About 2.4 times the scored candidates a difference; which package, unverified. The bulk window was not started | 231 | this PR; rapid_docs 211; rapid_systems 524 |
| throughput-record-4 | `rapid-rebuild:129` registered 2026-11-11 15:02 UTC from `rebuild` `0fd55314` (PRs 587, 589) on the pinned base `base-42907765527-1` (`576304f3`, run 229's), built by this repository's `containers/rapid-pipeline/build.sh` against that digest (rapid_systems' `build-rebuild.sh` takes only the newest base), image `rebuild-0fd55314…-576304f3` (`sha256:7a21d8a2…`), `:128`'s job definition with the image changed; `rapid-rebuild-production` moved with it by the deploy hook's design. The fakesrc window on it, with run 231's settings hash: run 232 on `rapid-queue-prompt`, 6.92 differences per in-service host-hour against run 187's 6.08, drain 2 h 46 m 46 s; run 233 under `[batch.spot]` on `rapid-queue-bulk` (backlog 20, hedge 5.0), 7.69 against run 188's 1.91, drain 2 h 44 m 20 s, 765 reclaimed attempts (17 after commit), 204.5 job-h lost. Each 1,980 of 1,980, 0 failed, 0 OOM; each holds the merge bar against run 219 (equal-reference expids equal 1,208 / 1,208 and 1,140 / 1,140, SCA 3 `rb` 0 over 1e-6) | 232, 233 | this PR; rapid_docs 214; rapid_systems 528 |
| publish-lock-metrics | the publisher's field-lock tries, wait and hold by step as `job_metrics` fields (PR 594, `e87a0cb1`): `publish_lock_fields`, `publish_lock_tries`, `publish_lock_wait_s` (the lock loop's start to the locks taken), `publish_hold_s` (the locks taken to the commit's return) and `publish_hold_<step>_s` (`between`, `attach`, `load_<table>`, `record`, `bind`, `commit`), written by `run_job` after the commit. `rapid-rebuild:130` registered 2026-11-11 21:40 UTC from the PR's head `1d410a7a` on the pinned base `576304f3` (this repository's `build.sh` against that digest, as `:129`), image `rebuild-1d410a7a…-576304f3` (`sha256:915379f8…`); `rapid-rebuild-production` moved with it by the deploy hook's design. Run 234, run 187's SCA 3 sample on `rapid-queue-prompt` at `:130`, loop exit 0, 110 of 110 differences and packet sets, 0 failed; the merge bar against run 227 held (110 / 110 equal, `rb` 0 over 1e-6). Hold median 1.27 s (p95 2.16, max 3.96); `load_xsources` holds the fields longest, 42.4 % of the summed hold, and `sources` with `xsources`, whose date-and-SCA children no field lock protects, 58.0 %; 6 of 110 waited, too quiet to measure contention | 234 | PR 594, this PR; rapid_docs (findings page, The publisher's field-lock hold) |
| publish-hold-trim | `sources` and `xsources` load in the publishing transaction before the field locks are taken (PR 596, `bb9fb98b`). A try loads them only when `catalog.held` (a `pg_locks` read) finds none of the job's field locks held, then `try_lock` as before; a try that finds one held rolls back having loaded nothing and waits with no pool connection. New fields `publish_load_sources_s` and `publish_load_xsources_s`; `publish_hold_s` covers only the field-locked steps. `rapid-rebuild:131` registered 2026-11-11 23:23 UTC from the PR's head `72cf963b` on the pinned base `576304f3` (`sha256:634aea79…`). Run 235, run 187's SCA 3 sample at `:131`, loop exit 0, 110 of 110 differences and packet sets, 0 failed; the merge bar against run 234 held (110 / 110 equal, `rb` 0 over 1e-6, max difference 0.0). Hold median 0.41 s (p95 0.63, max 1.27) against run 234's 1.27 / 2.16 / 3.96; `load_xmemberships` is now the largest step, 35.9 %; the pre-lock loads 0.67 s at the median | 235 | PR 596, this PR; rapid_docs 216 (findings page, The publisher's field-lock hold, trimmed) |
| outage-probe-outcome | The 2026-11-12 window read against PR 510's pass condition (array `35bc90f0`, `rapid-rebuild:115` from `exp/outage-probe`, fired 13:55:39 UTC, `--until` 18:00 UTC). The window (`a364323d`) rolled rapid-db: 1,960 s, the database closed 14:09:20 to 14:16:24 UTC by its record (the 1,537 s the arm carried is Ben's figure from before the window, its source unread). All three children fail "completes": each FAILED with `Host EC2 … terminated` at 15:43:28 UTC, ended by `rapid-ce-prompt`'s update of 14:41:57 UTC (`jobExecutionTimeoutMinutes` 60, `terminateJobsOnUpdate` false), not by the client; so none reached `--until` and none wrote its product (no key under `outage-probe/2026-11-12/`). Attempts and exit codes are Batch's: 0 fresh-login two attempts, exit 75 at 14:14:02 then the termination; 1 idle-connection and 2 in-flight one attempt each, no exit code. Across the bracket, client side unavailable 14:09:02.8 to 14:16:09.2 (427 s): 0's attempt 1 spent the 300 s budget (41 connects over 295 s, the jittered waits 0.3 to 7.8 s in its log) and exited 75, attempt 2 (14:14:08) logged in after 120.6 s; 1 and 2 hung on the dead connection 125 to 128 s until EOF at 14:11:10, then reopened after 299.1 and 299.6 s of the 300 s; the maintenance lock logged once per attempt. Sizing fact, not a client defect: a roll outlasts the 300 s budget, and Batch's retry carried the fresh login; the open connections fit only because the EOF came 128 s in. The schedule deleted itself; the scheduler role stands (deletion refused at the permission layer, for Ben); the verb is removed by the PR after this one | none (Batch array job, outside runs) | PR 568; this PR; the verb's removal PR |
| finder-3x3-accept | `[difference.psfcat_diffimage] min_separation` 1.0 → 1.5 and the commented `[reference.psfcat]` twin (PR 605, `b59eda3f`): the PSF-fit finder's local maximum is the 3x3 box again on photutils 3.1.1 (3.1.0's #2493 made 1.0 the 4-neighbour plus). Accepted by Ben 2026-11-12 19:38 UTC against 3.0.0's rows on job 109322 (11,930 / 16,547 against 11,930 / 16,506, photutils 3.1's masked-pixel and off-image-centroid changes; rapid_docs `decisions.md`). `rapid-rebuild:132` registered 2026-11-12 19:53 UTC from `b59eda3f` (holding PR 600, so also the drift gate's registration) on the newest base `base-43152702795-1` (`1e5a0b6d`), `sha256:712d8574…`. Run 237, run 187's SCA 3 sample at `:132`, loop exit 0, 110 of 110 differences and packet sets, 0 failed, 56 m 12 s. Against run 235 (`:131`, base `576304f3`) on 110 equal-reference differences: scored +0.005 %, negative scored +0.19 %, sources −0.09 %, negative sources −0.59 %, packets 220,000 and held sets 109 both unmoved; the Throughput bar fails on the base, not the setting: `rb` over 1e-6 on 2,488,689 of 2,537,235 xsources (same rows and positions, max 0.95) and S/N > 20 sources +3.8 %. Base `576304f3` stays pinned for later items until Ben rules | 237 | PR 605, this PR; rapid_docs 219 (findings page, The finder's 3x3 box on the newer base; decisions.md) |
| base-rb-record | the newer base's `rb` move accepted without a bisect (Ben, 2026-11-12 21:37 UTC; rapid_docs `decision-base-1e5a0b6d-rb`): from `rapid-rebuild:132` the image builds on base `1e5a0b6d` (photutils 3.1.1) and the pin on `576304f3` is lifted. On run 237 against run 235 `rb` differs by more than 1e-6 on 2,488,689 of 2,537,235 xsources at identical rows and positions (max 0.95), S/N > 20 sources +3.8 %, scored +0.005 %, packets and held sets equal; the cause is the re-locked base, the package unverified. A later item's like-for-like reference is a run on the same base, run 237 the first. Docs only: no code, no image, no run | 237 | this PR; rapid_docs 220 (decisions.md, the findings page's outcome) |
| ports-hlwas-regression | The ports-only tip `497691b7` (draft PR 620's 19 port picks and the cutover's scope cut) on HLWAS's injected drift epoch 4040101 (r00342-inj1, pointing 001_0001, SCA 8, F146), against the nightly drift runs 238 (`rapid-rebuild:132`, `b59eda3f`, base `1e5a0b6d`) and 239 (`rapid-rebuild:133`, `745d3d81`, base `dab32480`). Run 240 under dataset `ports-hlwas-regression-1` was made in the nightly's shape at `rapid-rebuild:134` (`sha256:fd062fec…`, base `dab32480`), and every Batch job ran at that digest. Its psf, four intake, reference and difference jobs published and 0 failed. The loop exited 64 at packet planning: "the run has no official catalogs binding named ss for the packet stage, and [packet] ss_match is on". That is run 239's cause too, read in its night's log: since `076c41d3` the base ships `ss_match = true` and the nightly imports only Gaia, so the nightly has made no packet job since that commit (it predates the ports). `check_run.sh` returned FAIL: validate 5/6 (lineage: binding 67794's empty `sources` set "has no published row"), reader 0/0, consumer 0/0 ("no stamped packet set"). Drift columns as 238 / 239 / 240 against `drift-spread.toml`: packets 380 / 0 / 0, RED, emptied by the `ss` cause; core −0.003865 / −0.003865 / −0.003909, green, moved −0.000044 (612); ring −0.003673 / −0.003673 / −0.003628, RED as before, moved +0.000045 (612); detected at the threshold 156 / 156 / 156, green, unmoved; false positives 191 / 0 / 0, RED, emptied by the `ss` cause; difference 137.9 / 136.8 / 106.5 s, green, moved −30.3 s (the scope cut: no ZOGY 13.2 s, ZOGY catalogs 12.1 s or naive 3.0 s). Recovery (`completeness.py`): 193 of 200 detected on all three runs, every AB bin equal, 13 of 20 at 26.5. Alerted and sent were 189 on 238 and 0 on 239 and 240 (the `ss` cause). Kept 508 → 505, S/N > 20 180 → 184 and xsources 502 → 486 (612: its 2 px bright-source mask fix moves the masks of the base's OpenUniverse SFFT block, bsmask 50 / 100, which HLWAS runs). 592's AB magnitudes moved nothing measured: SFFT's gain-match and mask catalogs keep `[sextractor_gainmatch]`'s zero point 0. Under `skip_loading_sources_records = true`, 0 `sources` rows and 0 memberships were loaded (239: 776 and 393). That fails `validate_run.py`'s lineage check and leaves its catalog check checking 0 rows; the drift gate, `compare_runs.py` and `completeness.py` read the xsources and job metrics and lost nothing. The scripts are identical between `745d3d81` and `497691b7` (`stream_l2_files.py` added), and they read run 238 as the nightly's own table did. For Ben to accept; not merged until `cutover-db-window` | 238, 239, 240 | this PR; draft rapid 620 |
| cutover-db-window-2 | SMDC's `public` recreated from the merged `schema.sql` (the integration branch: rapid 620 rebase-merged at `b0d9bae1`, `rebuild` `745d3d81` → `4b7055c9`; 621 squash-merged, → `3f504508`; rapid_docs 222 → `main` `423615d0`, all by attempt 1 at 10:53 to 11:00 UTC) in one transaction as `postgres` by `podman exec` on rapid-db (11:26:12 to 11:26:49 UTC, psql 0, last tag COMMIT): `DROP SCHEMA public CASCADE` dropped 4,460 objects (16,534 relations and 63 functions) in 4.7 s, `CREATE SCHEMA`, `schema.sql` (sha256 `ceba164a…`, q3c 2.0.5), the eleven grants above, `runs.id` and `jobs.id` restarted at 244 and 131,976 above the old maxima 243 and 131,975, and the assertion on the other schemas (ops 14 relations, 0 functions, 6 types, 19 constraints; pgbouncer 0, 1, 0, 0; no other) held. Every row went first to `s3://<the backups bucket>/archive/pre-cutover-public/20261114T104606Z/` (`pg_dump` custom format, 4,138,330,252 bytes, sha256 `bc7d3f3f…`, the 4,383 children's data excluded by name, listed back: 4,411 tables, 28 with data, runs 243, jobs 131,975 rows). Attempt 1's transaction (11:01 UTC) had run every granted statement clean and rolled back whole on its own diagnostic `SELECT` before `COMMIT` (`seqstart`, not a column of `pg_sequences`); this run is the same file less that line and the one after `COMMIT`. After the commit a `pg_dump --schema-only -n public` of the live database equals one of `schema.sql`, the grants and the restarts applied by the same route to an empty database in the same image, but for the dump's random `\restrict` token and the order of two entries inside one default-privileges ACL; 26 tables, 18 views, 29 functions, 9 sequences, 37 q3c members; `rapid_rebuild_pipeline` and `rapid_read` pass every privilege read and the pipeline's own login reads `runs` (0 rows) through the pooler. Then `rebuild-3f504508…-dab32480` (`sha256:1efd8acf…`) built on base `dab32480`, `rapid-rebuild:136` registered, production promoted to that digest (`rapid-rebuild-production:94`, `ProductionReleaseIdentity rebuild-3f504508…`, from `rebuild-745d3d81…` / `sha256:e535708c…`), and one program 1049 intake job (F062 SCA 11 expid 1010101, `flight.toml`) published under dataset `window-smoke`, run 244, job 131977, its `exposures` row `program_id` 1049. The nightly drift's comparator (runs 238 and 239) went with the drop; its window stays disabled until a new baseline. Evidence under run 244's `qa/cutover-db-window-2/` | 244 | this PR; rapid 620, 621; rapid_docs 222 |
| datasets-and-psf-set-apply | the two 2026-11-24 files applied on SMDC 2026-11-30, in their names' order (runbook §13, `apply-dated-sql.sh`, both Batch queues empty, no other session active): `datasets` at 21:03:00 UTC registered the 28 datasets the 34 existing runs name, added `flight`, which none of them named, and added `runs_dataset_fkey`; `psfs-psf-set` at 21:03:13 UTC added `psfs.psf_set`, the `psfs_check` CHECK (not valid, as the file says) and the key with the set, and replaced `psfs_official`. Counts before and after: `datasets` absent → 29 rows, runs 34 → 34 with none unregistered, `psfs` 917 → 917 (no reference rows, none with a set), `psfs_official` 853 → 853; `datasets` and `psfs_official` carry the pipeline's and the read role's grants. On Ben's go of 2026-11-30 20:58 UTC, after the merges, before any image of this tip was registered | | PRs 651, 653; rapid_docs 236, 238 |
| xsources-shape-and-mjdmid-apply | `2026-11-30-xsources-shape-and-mjdmid.sql` applied on SMDC 2026-12-01 17:57:23 UTC (runbook §13, `apply-dated-sql.sh`, every Batch queue empty, no other session active): nine nullable columns on `xsources` (`errx2win`, `erry2win`, `errxywin`, `errawinworld`, `errbwinworld`, `errthetawinworld`, `x2win`, `y2win`, `xywin`) and `mjdmid` on `l2files` and `forced`. Counts before and after: `l2files` 19,131 → 19,131, every row's `mjdmid` filled and equal to `mjdobs + exptime / 2`; all 144 `xsources` children and all 334 `forced` children carry the new columns; existing `xsources` and `forced` rows read null, as the file says. On Ben's go of 2026-12-01 17:56 UTC, after the merge (`7bbf0b43`), before any image of this tip was registered; the production image of `cf365b98` writes its rows as before | | PR 671 |
| diffimmeta-apply | `2026-12-04-diffimmeta.sql` (sha256 `04bb1afcd7da…`) applied on SMDC 2026-12-04 23:01:33 UTC as `postgres` (`bin/rapidctl db apply rapid`, SSM command `26184957`), psql's last tag COMMIT: the `diffimmeta` table, its six indexes and `diffimmeta_official`. After it `diffimmeta` holds 0 rows (none backfilled), the pipeline's login can insert and `rapid_read` reads the view. Run 309 (image `a5a91a99`, which writes no `diffimmeta` row) was in flight; the file only adds. On Ben's go of 2026-12-04, before the merge (`693c2b09`) and before any image of that tip was registered | | PR 698; rapid_docs 256 |
| forced-step-profile | the packet job's forced step profiled on run 298's terminated job 234033, replayed read-only on its recorded inputs with its window as official at its start (1,444 images, the job's log's 1,298 measured images matched in order): 164.3 MB of S3 per window image is the whole gzipped difference, uncertainty and science image; the science image's `error_array` took 2.00 s of 4.35 s per image (two full-image spline zooms, one never read). The error is now computed only about the positions (rapid 689) and two images are fetched ahead (rapid 690): forced step 3.29 → 2.24 s per image on one CPU, `forced.parquet` byte-equal on the whole job; S3 bytes unchanged; 56 % of the job's rows were measured more than once in the run | run 298 (job 234033, replayed, nothing published) | rapid 689, 690; `<outputs root>/298/qa/forced-step-profile/` |
| reuse-read-rewrite | the packet stage's reuse read (`REUSE_SQL`) probes each `forced_*` child's `aid` index once per distinct object (`LATERAL`, `OFFSET 0`, `ctid` carried out for the order), because `aid` is a position hash and earlier runs' rows of the same stars made the planner scan whole children (run 306: about 4,950 passes over 34 children). Shown on packet job 257648 of run 306, replayed read-only in one `REPEATABLE READ` snapshot on its six children, not proved for every job and child: rows equal in number, content and order on all six (1,464,571); every child's access node an Index Scan on its `aid` index with `aid` equated to the outer object (1,788 probes); buffers 4,589,936 → 223,510, the two scanned children 2,024,382 → 46,967 and 2,483,398 → 40,878, the four bitmap children 3,500 to 25,400 higher (a merge join over the open `packets` bindings and two sorts spilling to temp, outside the child). Not yet run on Batch | run 306 (job 257648, replayed, nothing published) | rapid 694; `<outputs root>/306/qa/reuse-read-rewrite/` |
| loop-drain | `rapidpipe loop` drains on request: sent SIGUSR1 (under systemd `systemctl --user kill --kill-whom=main --signal=USR1 <unit>`, the loop the unit's main process) it submits no further psf, intake, reference or difference job, the rest of a pass under way included, reruns a dead difference or packet job and no other, keeps submitting the packet job of every difference that publishes, and exits 2 (1 with a failed or refused job) once nothing of the run is pending and no packet job is left, its last stderr line the counts left; every pass from the signal reports `"draining": true` and `left` by stage, a pass before it neither; `--once`, `--stage` and `--dry-run` take no drain, SIGTERM and SIGINT unchanged. Unit tests only (twelve cases); the proof on Batch is loop-drain's task 2. Run 310's loop (kepler-baseline) showed no loop defect: its `--dates` window planned exactly 4,045 differences and drained, exit 1 on its known failures, no rerun in 118 passes; its guard's stop, `systemctl stop` of the loop unit, is what the drain replaces | none (310 read) | PR 703; this PR; rapid_docs 259 |
| outside-data-stsci | No pipeline job fetches a reference file from STScI: the psf job's ePSF, the intake's distortion file and the packet job's pixel area maps are read from the pipeline's own write-once reference store (the bucket the SSM parameter `/rapid/pipeline/s3/catalogs-bucket` names, under `crds/epsf`, `crds/area`, `crds/distortion`), the flight intake chooses its map from the store's dated index, and `python -m rapidpipe.science.catalogs.store sync-crds --dest <store>` supplies it, one serial process. A missing ePSF or distortion file fails its job by name; a missing map leaves the set issued by zero point alone with the map and images in the manifest. The store holds 567 objects, 42.8 GB: the operational context `roman_0104` (144 ePSF, 90 area, 90 distortion, 15.7 GB) and `roman_0077` (152 ePSF, 90 distortion, 27.1 GB), copied as well because the SOC simulations and program 1049 name its files. On image `31e9f095…-d156d1cb` (`sha256:c457f0b3…`, `rapid-pipeline:17`): flight 1049's four F158 WFI02 epochs (run 323: ePSF `0239` and area map `0082` from the store, the map chosen from the index; 634 packets) and GBTDS gb3 (run 324: ePSF `0147`, distortion `0006`; 6,000 packets, each set's images listed zero-point-only under a null map, a simulation naming none), both CLEAN, run 323 with `min_coverage_fraction` 0.2, a measured reference PSF and the gate's usable fraction at 0.7, run 324 with the gate's fatal mask 0. Runs 318 and 321 are run 323's sample ended early (reference held on coverage 0.338 < 0.5; the difference refusing the imported 25 px reference PSF set against the psf job's 61 px science PSF) and runs 322 and 320 the two samples with their sets held by the gate (validate 6/6, consumer 0/0). VPC flow log, the six runs' 51 job attempts on four nodes, their interfaces taken from the jobs: 0 records naming `130.167.0.0/16` on the nodes' interfaces, accepted or rejected, every 600 s bin with records; the two busy nodes' 29 SKIPDATA windows read at the NAT gateway (the Batch subnets' one route out, its records complete), which shows 0 records to the three addresses `roman-crds.stsci.edu` resolves to and 6,482 to four MAST addresses, 6,480 matched flow for flow to a teammate's workstation's own records and one 215-byte exchange attributed, not matched. Not shown: a large run (the first after promotion), and production, which reads the store only once promoted to an image of `8a37bdf2` or later; a run pinned to an earlier revision still fetches | 318, 320 to 324 | PR 716; this PR; rapid_systems 630; `<outputs root>/324/qa/outside-data-stsci/` |
| outside-data-kete | No pipeline job causes kete to fetch anything: `kona._kete()`, the one place kete is imported, first stages the kernel set `[packet] ss_kernels` names (shipped `3.3.0-1`: the ten files kete 3.3.0 looks for, 108.0 MB, with a `SHA256SUMS`, written once under `kete/3.3.0-1/` in the bucket the SSM parameter `/rapid/pipeline/s3/catalogs-bucket` names), each file read through the job's `prefix.get`, checked against its sum and linked into a new directory that `KETE_CACHE_DIR` then names; a set with a file absent or altered leaves the match not run, naming the file, and kete is not imported. The packet manifest's ss record carries `kernels`. `ingest-ss` is the one caller of JPL: one request per day written, `User-Agent: rapid-pipeline/<version> ingest-ss (<contact>)`, no redirect followed, no retry, `--contact` required with no default, the table handed to kete as its cache file. kete stays at 3.3.0 from PyPI (the outside-data design's part C: the fetches do not depend on the line, 3.3.0's match is right on our data, and IPAC's 1.1.5 is on no public index; the line question is Ben's to reopen with IPAC). On image `260fb0f3…-d156d1cb` (`sha256:bd083a89…`, `rapid-pipeline:18`), GBTDS gb3 three times, each CLEAN with 6,000 packets, every set reading the stored day 20261202: run 325 at the shipped settings (`n_in_cone` 13, 13, 10; 2 matches), run 327 with the match radius opened to the whole cone so each packet carries every prediction (72,000 matches), run 326 with its set's location at a copy lacking `wise.bsp` (3 sets issued and sent, `ssMatches` null, the reason naming the kernel). Against `origin/main`'s `predict` on the workstation with the real kete 3.3.0, the measured cache and the network removed: counts equal in 6 of 6 sets, 72,002 of 72,002 matches the same designations and the same predicted positions exactly, sep within 3e-5 arcsec (a 32-bit float). The candidate's import and match traced with no interface up: 0 `connect` calls. VPC flow log, the three runs' 51 job attempts on three nodes: 0 records naming JPL's networks or GitHub's published ranges on the nodes' interfaces, every 600 s bin with records; the two busy nodes' 15 SKIPDATA windows read at the NAT gateway (records complete): 0 records to JPL from any host, 95 to GitHub, each matched to the own records of one of two other hosts. The same report over run 324's packet node on the previous image shows 9 flows to `naif.jpl.nasa.gov` and 18 to GitHub from three packet jobs. The kernel copy is about 2.1 s of a 105 s packet job (`s3_read` 4.2 s against 2.0 s). Not shown: production, which fetches at every packet job's import until promoted to an image of `7681b34b` or later, and the ingest's request against JPL itself (proved against a stand-in; JPL answers 403 to this account and our own DNS block stands) | 325 to 327 | PR 718; this PR; rapid_systems 632; `<outputs root>/325/qa/outside-data-kete/` |
| outside-data-gate (telemetry and astropy) | The sender of the flows to Microsoft's telemetry endpoint is the pipeline's own process: onnxruntime 1.32.0, which carries the 1DS telemetry SDK, on by default. Traced on a fleet host in an empty network namespace with every socket call and name lookup of every thread and child recorded with its call stack (2026-12-08): the difference stage's real/bogus scoring on the real model made 16 lookups of `mobile.events.data.microsoft.com` and 8 TCP connects to port 443 in ten minutes (the first 9 s after the classifier loaded, then with back-off), every one from a thread inside `onnxruntime_pybind11_state`, and wrote a device identifier and an event store under `~/.cache/Microsoft/DeveloperTools/.onnxruntime/`; an import of onnxruntime alone does the same. One import of each of 40 other packages the image loads (kete with its kernel set, astropy, the compiled dependencies), each held 40 s, made none. `import rapidpipe` now sets `ORT_DISABLE_TELEMETRY=1`, onnxruntime's documented switch, before anything can import it: the same scoring then makes no socket call of any kind and writes neither file, with equal scores. `onnxruntime.disable_telemetry_events()` does not stop it (the import has already queued an event; 4 connects in 45 s under it, as without). The same import sets astropy's `iers.conf.auto_download` off, so no process asks astropy for an IERS or leap-second table; nothing fetched before (no flow to those hosts on either audited day), and from 2027-01-29, when the locked `astropy-iers-data` table expires, the flight header's time arithmetic would have. Not yet shown on Batch: the next run's flow logs | none (host traces) | this PR; `<outputs root>/qa/outside-data-gate/t1/` |
| outside-data-gate (the consumer gate) | An image that would contact an outside host is not made: `containers/rapid-pipeline/build.sh`, after the build, runs `consumer-gate.py` on the image, first with the network to read the kernel set and the real/bogus model from the stores the shipped settings name, then with `--network=none` and the build host's `strace` mounted in (the base image carries no tracer), each case a process of its own under `strace -f` on connect, sendto, sendmsg and sendmmsg: the packet stage's solar-system match on a synthetic day (kete imported on the staged set, the observer from an L2 header, n-body, the cone check: the object in the cone predicted and matched, the one behind the Sun not), one real/bogus inference (20 of 20 synthetic sources scored), the flight header's mid-time with the leap-second tables treated as expired, the match with one kernel file withheld (it must end as not run naming the file, kete not imported), and a canary whose attempt to 192.0.2.1 the gate's own trace must hold, refused as unreachable. Any call to an address outside the loopback, and any to port 53, by any thread or child, fails the gate whatever the library returned, as does a consumer with no result; each consumer stays alive 20 s after its result. A failed gate removes the image's tag and `build.sh` exits 1, so `rapidctl pipeline build`, the one path that pushes a `<sha>-<base8>` image and so the only source of an image `pipeline promote` accepts, pushes nothing. Shown on a fleet host, the host's environment in an empty network namespace: the gate passes on `main` (5 of 5, 66 s), fails with the canary's check inverted naming 192.0.2.1 port 9, and fails on `caca6c72`, the commit before the telemetry fix (the real/bogus case on 16 name lookups, onnxruntime's telemetry; the flight case on 8, astropy's leap-second download). The build at `65fdf2a2` on `base-release-20261208T084213Z` passed it and registered `rapid-pipeline:19` (`sha256:62f94941…`); `rapid-pipeline-production` stayed at revision 9. Not gated: the CI stand-in build (`--install-requirements`), which has no kernel set, model or credentials | none (a build and host runs) | 721, this PR; `<outputs root>/qa/outside-data-gate/t2/` |
| where-an-image-goes (round 3) | The packet job's forced step records its division per window image with the job's metrics (`forced_elapsed_s`, `forced_images`, the fetch threads' `forced_fetch_download_s` and `forced_fetch_gunzip_s`, and the measuring thread's fetch wait, reads, float64 conversions, mask, WCS, projection, science error, PSF load, fit and file removal), beside the steps, whose meaning is unchanged. Sixteen packet jobs of round 2's full run (`dev`, database `round2`, run 3) replayed on their recorded windows and positions as packet-shaped Batch jobs, 16 a node on three r8a.4xlarge at once: every `forced.parquet` equal byte for byte to the recorded one (48 of 48), and the step's seconds equal with and without the timers (26,128 s against 26,137 s for the sixteen; a repeat +0.9 %). A window image: 2.76 s on the measuring thread (fit 1.64, file removal 0.50, the science image's error 0.41, reads, conversions, mask and WCS 0.15, fetch wait 0.01), and beside it 1.32 s downloading and 2.88 s gunzipping in the fetch threads; the fit 2.59 ms a pair; 167.1 MB from S3. The cores bind the step (96 to 98 % busy, load 50 to 60), the root disk writes at its 500 MiB/s limit and reads nothing, and the network runs at the instance's 7.5 Gbit/s baseline | `round2` run 3 (replayed, nothing published) | 765, this PR; `s3://<dev scratch>/rapidpipe/round-3/3/qa/where-an-image-goes/` |
| less-per-image (round 3) | A packet job's window images are fetched into memory and decompressed there, not staged on the node's disk; the trigger's cutout images, fetched to disk by the read, are read there as before. Task 2's sample replayed as task 2 replayed it (16 packet-shaped jobs a node, r8a.4xlarge, twice): every `forced.parquet` equal byte for byte (32 of 32), the step 2.762 → 2.661 s an image (4.36 → 4.20 ms a pair, −3.7 % and −3.4 % against a repeat's +0.9 %); file removal 0.50 → 0 s an image, the root disk's writes 500 → about 10 MiB/s, the cores 99.7 % busy, the network unchanged at the baseline; peak memory 3,993 MiB against the 7,680 MiB ask. The science error's mesh filter computed in one call, bit for bit, cut its part 0.58 → 0.49 s an image but not the step (within the spread): not merged (closed PR 768). The fit (1.6 s an image, photutils' per-source fitter) and the inflate (zlib, no faster one installed) are what remain | `round2` run 3 (replayed, nothing published) | 767, 768 (closed), this PR; `s3://<dev scratch>/rapidpipe/round-3/3/qa/less-per-image/` |
| round-4 build | The difference stage publishes the forced step's three inputs (the masked SFFT difference, its uncertainty, the background-subtracted science image) plain and the science image's `Background2D` meshes beside them (`bkg_subbed_science_image_errmesh.fits`, 78 kB), every other image gzipped; the manifest's `difference.published.files` names them, and the packet stage reads each neighbour under that name, a plain input on S3 in part (the header, then the rows within 6 of a position's row, the rest NaN on the whole image's grid) and the science error from the meshes file, an image published before read as before. Round 3's sixteen packet jobs of round 2's run 3 replayed through the build, 16 a node, each form on its own two fresh r8a.4xlarge, twice: every `forced.parquet` equal byte for byte (64 of 64); the step 2.631 → 1.566 s an image (−40.5 %, the old form through the same code beside it; task 1's baseline 2.838), the sixteen ending in 2,255 s against 3,732; the fetch threads' CPU 1.175 → 0.251 s, S3 167.1 → 105.5 MB and 24.7 → 19.6 requests an image, peak memory 4,644 MiB against the 7,680 ask; no whole-image `Background2D` in any new-form job. Stored bytes of the three inputs 163.2 → 200.8 MB an image (+23 %, the plain files replacing the gzipped ones). Sixteen of round 3's difference jobs, their trim and put replayed: 652.7 → 650.4 s a job (trim 29.25 → 25.68 s, put 8.35 → 9.59 s), its kept bytes +2.9 %, its peak memory unchanged. The fit, 1.34 s of the 1.57, is what remains | `round2` run 3 (replayed, nothing published) | 774, this PR; `s3://<dev scratch>/rapidpipe/round-4/t2/qa/` |

## Current procedure

What an operator runs at the tip of `main`. rapid_docs' loop page,
Starting a night, is the verbatim recipe for a night and its exit-code
table; the README's Getting started is two worked examples, a local test
(one HLWAS epoch by `scripts/dev.sh` and `loop --local`) and a flight
program on SMDC (create, loop on Batch, check, stop, clean up).

**The environment.** Account names come from rapid_systems, never from
this repository. A night runs on a workstation under its own instance
role, `rapid-<owner>-instance-role` on rapid_systems'
`WorkstationSubmitterRoleNames` (its `docs/workstation-submission.md`),
with no `AWS_PROFILE` set: `run create`, `official change`, the Gaia
import by `job local`, `loop` and `check_run.sh` need nothing more. An
administrator profile is needed only for the image (the ECR push and
the release `deploy` hook) and for a statement as `postgres` on the
database host (the bring-up below and a schema change). Proof: run 149,
the HLWAS null epoch 4040101 on `rapid-rebuild:91`, created, made live,
imported and drained CLEAN through `loop` under
`rapid-rivera-instance-role` alone (2026-10-26; 86 packets, consumer
86/86). The four teammate hosts move onto their roles from the shared
one at their next running swap. The rapid environment is rapid_systems'
rapid-python RPM at `/opt/rapid/conda/envs/rapid`, the image's from its
`base-*`: conda-forge python 3.14 and pip, the rest one hash-pinned pip
lock against the newest STASIS delivery's pins on the Roman stack
list, relocked weekly (rapid_systems 494 and 495, rows
rapid-python-stasis and rapid-python-314-live); a host takes a new one
in the Thursday maintenance window. The first job on 3.14 is run 170 on
`rapid-rebuild:107`, base `base-42441425467-1`
(`rapid-python-2026.11.07-3`, python 3.14.10).

```sh
unset AWS_PROFILE            # the workstation's own instance role
export AWS_REGION=us-east-1
export PY=...                # the rapid environment's python3
export PYTHONPATH=$PWD       # a checkout of main
export RAPID_PARAMETER_PATH=/rapid/pipeline   # the pipeline's parameter tree
unset PGHOST PGPORT PGDATABASE PGUSER PGPASSWORD
export RAPIDPIPE_OUTPUTS_ROOT=s3://<the scratch bucket>/rapidpipe/foundation
export RAPIDPIPE_BATCH_JOB_QUEUE=rapid-queue-prompt
rp() { $PY -m rapidpipe.cli.main "$@"; }
```

**Bring-up of a fresh `public`** (part 1). Nothing runs on Batch:
`aws batch list-jobs --job-queue <q> --job-status <s>` is empty for
`SUBMITTED` to `RUNNING` on `rapid-queue-prompt` and `rapid-queue-bulk`.
Then, as `postgres`, in one transaction, `DROP SCHEMA public CASCADE`,
`CREATE SCHEMA public` and `database/schema.sql`, then the grants:

```sql
GRANT USAGE ON SCHEMA public TO rapid_pipeline;
GRANT SELECT, INSERT, UPDATE, DELETE, MAINTAIN ON ALL TABLES IN SCHEMA public TO rapid_pipeline;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO rapid_pipeline;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE, MAINTAIN ON TABLES TO rapid_pipeline;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
  GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO rapid_pipeline;
GRANT USAGE ON SCHEMA public TO rapid_read;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO rapid_read;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public GRANT SELECT ON TABLES TO rapid_read;
```

Check: no table (`relkind` `r`, `p`) of `public` fails
`has_table_privilege('rapid_pipeline', oid,
'SELECT,INSERT,UPDATE,DELETE,MAINTAIN')` and no sequence fails
`has_sequence_privilege(..., 'USAGE,SELECT,UPDATE')` (it makes no table, so it
needs no function's grant); `SELECT
q3c_version()` answers; `rp run show 1` exits 64, "run 1 does not exist"
(connected, empty). On a database that holds rows (2026-11-14): first
`pg_dump` of `public` in custom format to the backups bucket's `archive/`,
the data of the tables' pieces excluded by their exact names from `pg_inherits`,
listed back with `pg_restore -l`; the transaction runs as `postgres` by
`podman exec -i rapid-postgres psql -X -f -` on the database host with
`lock_timeout` set, restarts the identity columns of `runs` and `jobs`
above the old maxima so no new run writes into an old run's output
prefix, and asserts the object counts of `ops` and `pgbouncer` before
`COMMIT`; nothing of the operator's own sits between `BEGIN` and `COMMIT`
but what has already run clean once. The result is checked against a
`pg_dump --schema-only` of the same statements applied to an empty
database in the same image, made before the act. A fresh `schema.sql`
takes no dated file (`database/README.md`). A schema change to SMDC's existing database is
one dated file, one granted statement as `postgres` on the database host
(`podman exec -i rapid-postgres psql -U postgres -d rapid -X -v
ON_ERROR_STOP=1`), applied once and recorded in its step.

**The image.** rapid_systems' `rapidctl pipeline build <sha>`, the full
40-character sha, which builds the image on the newest base, tags it
`<sha>-<base8>` after the first eight hex of its base image's digest
(its `RAPID_RELEASE_IDENTITY` is `<sha>`), and registers the next
`rapid-pipeline` revision; it never moves `rapid-pipeline-production`:
only `rapidctl pipeline promote <sha256:digest>` repins production, from
an image already built and checked (rapid_docs
`decision-production-retained-releases`). The build ends with the
consumer gate (`containers/README.md`): the image's real consumers run
with no network under the build host's `strace`, and an image that
attempts an outside connection or lookup is not pushed; the build host
needs `strace` and read access to the kernel set and the model. One build
at a time (one stack). A proof submits the revision its own build printed, or,
when two builds meet one tag, the revision whose image digest the job
definition shows. The revisions and tags below are the names before the
adoption window (`rapid-rebuild`, `rebuild-<sha>-<base8>`). Never prove on `rapid-rebuild:85` or `:86`: both carry
PR 465's `ring_count` regression. Nor on `rapid-rebuild:91`
(`rapid-rebuild-production:82`, PR 485 before its revert by PR 486) or
`rapid-rebuild:92` (`rapid-rebuild-production:83`, ZOGY by default):
`rapid-rebuild:93` (`rapid-rebuild-production:84`, `0b7492fc`, PR 490)
publishes the SFFT default and supersedes both; `rapid-rebuild:95`
(`rapid-rebuild-production:86`, `776bdc3b`, PR 495) is superseded by
`rapid-rebuild:103` (`63243090`, PR 535), itself superseded by
`rapid-rebuild:104` (`12db1a28`, PR 542), and `:104` by
`rapid-rebuild:105` (`bf1bf83c`, run 167; it ships the `xsources`' S/N
prefilter off, Russ's test value, which no proof measured), itself
superseded by `rapid-rebuild:106` (`1f75f8e8`, PR 547, image
`rebuild-1f75f8e8…-a448c68e`, python 3.13; runs 168, 169), and `:106`
by `rapid-rebuild:107` (`0613b2ea`, PR 548, image
`rebuild-0613b2ea…-48af6eec`, python 3.14; run 170), and `:107` by
`rapid-rebuild:108` (`3d9ed5f5`, PR 550, image
`rebuild-3d9ed5f5…-48af6eec`), the Exercise arc's revision (run 172,
stage-timing), and `:108` by `rapid-rebuild:109` (`7cfb6df7`, PR 554,
image `rebuild-7cfb6df7…-48af6eec`; run 181, the nightly drift run's
hand run), and `:109` by `rapid-rebuild:110` (`586b9246`, PR 556, image
`rebuild-586b9246…-99773e02`, on `base-42460497886-1`; run 182), and
`:110` by `rapid-rebuild:111` (`36cc644c`, PR 558; run 184), and `:111`
by `rapid-rebuild:112` (`41d671e7`, PR 560, image
`rebuild-41d671e7…-99773e02`, `sha256:f7a404cd…`), the newest a proof ran
on (run 186, packet-memory). Since nightly-drift-gate the
`nightly-drift` operation runs the newest ACTIVE revision every day at
06:00 UTC and pages the alert topic when its check fails or a drift column
leaves `scripts/drift-spread.toml`'s spread (rapid_docs, the drift page).

**A run.** One dataset name and one live run per proof; a run's bindings
are its dataset's alone; two loops never run under one run at once. The
steps are the loop page's: `rp run create` with `--revision` the full
sha, `--overlay` the dataset's `rapidpipe/settings/datasets/*.toml`, and
`--set` the source root and the reference bound; the live binding by
`rp official change`; the dataset's Gaia import by `rp job local`, with
`AWS_DEFAULT_REGION` exported (the catalog store refuses without it); then

```sh
timeout 5400 $PY -m rapidpipe.cli.main loop --run $RUN --filters F146 --scas 8 \
  --pointings 001_0001 --passes 1,2,3,4 --job-definition rapid-pipeline:<n> --interval 60
```

The bounds: HLWAS's are part 9 step 2's table; GBTDS gb1 61679.1449,
gb3 61679.1465 (the first six epochs); flight 1049 61337.4594 (e1 to e3);
RimTimSim 61455.3; OpenUniverse 62026.3; the socsims lite 61685.8134 (just
before the 10/21/2026 window's first exposure, 61685.8134375; run 158's
61685.81344 left that exposure out). `[difference.paths]` is frozen
at `run create`, so a run that will also difference locally is created
with them. The difference stage refuses an `l2files` input keyed under
another dataset.

**Reference files.** A job reads its ePSF, distortion file and pixel
area maps from the reference store and from nowhere else: the bucket the
SSM parameter `/rapid/pipeline/s3/catalogs-bucket` names (in production;
`rapidpipe.products.parameters` puts the shipped names under the
environment of `RAPID_PARAMETER_PATH`), under
`crds/epsf`, `crds/area` and `crds/distortion`, with no `--set` at `run
create` (`[psf] epsf_cache`, `[pixel_area_map] store` and `[crds_store]
root` remain a run's own overrides). The store is supplied by
`python -m rapidpipe.science.catalogs.store sync-crds --dest
s3://<the catalogs bucket>/crds`, the admin host's daily job, which
copies what the operational CRDS context names and the store lacks, one
file at a time, and writes a new dated area index when the selection
changed; nothing in the store is replaced. A psf job or an intake whose
file the store lacks fails naming it: an Operator runs `sync-crds
--context <the context that lists it>` once and resubmits the job
(`roman_0077` is stored for the SOC simulations and program 1049). A
packet set whose map is missing is issued by zero point alone and its
manifest's `packet.calibration.zero_point_only` lists the map and the
images.

**kete's kernels and the orbit table.** The packet job copies the kernel
set `[packet] ss_kernels` names from `kete/<set>/` in the same bucket
before it imports kete, and kete fetches nothing; `[packet]
ss_kernels_root` is a run's own prefix holding sets by name. A set is
the files one kete version looks for with a `SHA256SUMS`, written once:
a new set is a new prefix and a one-line settings change by pull
request. A packet manifest whose `packet.catalogs.ss.error` is a
`KernelSetError` names the file the set lacks; the set was still
issued, without the match. The orbit days under `ss/` come from the
admin host's daily `python -m rapidpipe.science.catalogs.store
ingest-ss --dest s3://<the catalogs bucket>/ss --contact <address>`,
the only code of ours that asks JPL: one request a run, refused
without a contact, never retried; a failed day is left for the next
day's run, not repeated by hand in a loop.

**The check.** After every run, `rapidpipe run account`. For a closer
look at a run on request, typically a test run, `scripts/check.py --run
$RUN` runs any of the checks (`--list` names each with its contract and
cost) on a deterministic sample or `--full`, with a `--budget` in
seconds, and reports each as `passed`, `sample passed`, `failed`, `not
completed` or `not applicable` with what it examined; it gives no
overall verdict. `scripts/check_run.sh`, the October acceptance suite
(`inspect_run.py`, `validate_run.py`, `read_packets.py` on every bound
set, `consume_packets.py`, one CLEAN or FAIL line), is not run after
production runs: at run 298's size it is about 88 hours and its
`forced` check cannot finish. The Kafka topic keeps 7 days; a check of
the topic holds only inside them.

**The gate.** `[gate]` holds a packet set at the send boundary when its
difference's `n_xsources_snr_gt20` exceeds 0.32 times its
`n_xsources_read_positive` (a catalog of at least 100 rows),
`|core_fraction|` 0.025, `|ring_fraction|` 0.015, the registration
offset 0.25 px, or `usable_fraction` falls below 0.9; every check reads
the set's own difference, so a run's first epoch is judged as its last.

**The exit codes.** `loop`: 0 drained clean; 1 drained around failed or
refused jobs, each named in the last pass's `failed` (read the row's
`refusal`, fix, `rp job submit --job <id> --job-definition <def>`, start
the loop again); 2 drained on request (SIGUSR1) with work left, the
counts on its last stderr line (start it again to take them up); 64 a usage error, a first pass that admitted nothing
among them; 75 transient, start it again. `job wait`: 0 all published,
1 one failed, 2 timed out. A job: 64 only for the foundation's
`NotFound`; 65 a rejected declared input (difference, reference,
import); 70 a stage's own error, a missing dependency, a tool's nonzero
exit or a failed product write, with the traceback; 75 transient. Batch
retries 75 and a task that failed to start, nothing else.

**Comparisons.** Two settings or differencers are compared on the same
bytes: a dataset of their own, the loop for PSF and intake only, the
difference and packet jobs submitted against the baseline difference
job's own `refimages` and `psfs` rows (runs 88, 89, 96). A same-bytes
comparison reads the pixels, never `diffimages.checksum` (the file
carries its job id and timestamps). A one-epoch acceptance that asks
packet equality names the reference job's instance type: the compute
environment mixes m6a and r6i, and an r6i reference read 180 packets
against m6a's 181 at equal image (runs 140, 141). The paired
measurement is `scripts/compare_runs.py --run-a A --run-b B`: the
scorecard's null columns per shared epoch and, on an injected dataset,
detected per magnitude bin and false positives per epoch, by
`inspect_run.py`'s and `completeness.py`'s functions.

**Settings in force.** The published catalog is SFFT's, through dev's
prefilter, unless a run sets `difference.diff_flavor="zogy"`; ZOGY's
catalogs are under every difference job's `diff/` either way. Under SFFT
the difference job scores every candidate with dev's RuBR-AT model
(`[difference.rubrat]`), its ONNX export run on onnxruntime in the job's
own process, loaded once per job for all four catalogs, fetched from the
bucket the SSM parameter `model_bucket_parameter`
(`/rapid/pipeline/s3/inputs-bucket`, which the production job role reads too) names under
`model_key`, `rubrat-onnx/2026-10-06_canonical9_seed42` (the `[kafka]`
venue, no per-run `--set`; a run's `difference.rubrat.model_prefix`
wins) and checked against its `SHA256SUMS`; `sources.rb` and `rblabel` hold it,
the packet's three reliability fields carry it. SMDC's
`sources_official` view predates the two columns: read them from
`sources`. SFFT runs under dev's OpenUniverse `[difference.sfft]` block
(cross-convolution, segmentation, gain-match catalogs, bsmask 50 / 100)
for every dataset but GBTDS and RimTimSim, the base's since
sfft-block-base; their overlays carry dev's socsims block (no
cross-convolution, bsmask 20000 / 30, no gain-match catalogs, no
segmentation), whose kernel solve does not go singular on their crowded
frames (PR 535); dev's rule turns cross-convolution off for a RimTimSim
file. An overlay reaches a run from
the checkout at `rp run create`, which stores the resolved body; a job
reads that body, never an overlay file, so an overlay edit needs no revision.
A flight overlay sets
`[intake] gaia_proper_motion = true`; the SOC simulations leave it off.
The loop plans a field's reference from the rows before the bound whose
`overlapfields` list it; the live runs' references built before PR 450
are not re-planned. The CLI's verbs are `run`, `job`, `official`,
`publish` and `loop`; test doubles import from `tests.support`; the unit
suite runs under `env -u RAPID_PARAMETER_PATH` once a session has
exported it.

## Validation

The ten checks a night meets. Checks 1 to 6 were `scripts/validate_run.py
--run <id>` at the tip (lineage, tables, catalog, packets, forced, and
`--twice A,B`; `counts` beside them fails a run with a failed job);
`check_run.sh` runs it with the reader and the consumer. The catalog
check was cut on 2026-12-09: under `alert_catalog = "xsources"` it
examined nothing, and nothing yet checks the xobjects catalog. Checks 7 to 10
are operations, checked as they run. The outcomes are part 6's, on runs
9 and 10 (2026-10-21); the catalog check replaced the chain check with
part 11 step 7.

| check | outcome on runs 9 and 10 |
|---|---|
| 1 lineage closes | held on both |
| 2 Parquet and tables agree | held on both (counts for 309 jobs, bytes for ten) |
| 3 the chain (now the catalog) | held on both: depth 69 and 5, row for row, sums reproduced |
| 4 packets against their recorded inputs, and the reader | held on both: 69 and 5 sets CLEAN |
| 5 forced photometry measured once | held on both |
| 6 two executions of one key | held: one official, the other an unbound candidate |
| 7 one group makes the night official | held: 145 keys, every view moved, nothing else did |
| 8 a mid-night epoch replaced | held by conservation |
| 9 undo restores | held row for row; the undo of A refuses after B by the rule, and an explicit group restores |
| 10 two groups at once through the pooler | held: one commits, the other refuses naming the binding, nothing half-applied |

The scratch prefixes of runs 13 to 16, 18 to 45, 51, 52, 55 and 56 were
deleted on 2026-10-24: `validate_run.py` fails on them by design.
One-time cleanup, Ben 2026-10-27 06:27 UTC (socsims-1021): the prefixes
of runs 1 to 11 (8 never had one), 61, 63, 119, 120, 131 and 132 and the
pre-foundation `rapidpipe-firstrun/` were removed, 7,514 objects, 259.6
GB. Their database rows and bindings stay, and so does run 9's live
binding for `socsims-fakesrc-20260807`. The rows of runs 1, 3, 9 and 10
still appear in the views and point at removed products, until a later
rebinding or removal that nobody has ruled. `inj/` was kept because it is
run 71's source root.

## If a step fails

- Bring-up: stop. Before the drop nothing has changed. After it the
  replace kept no copy of the old schema's rows, by decision: the
  rollback is the previous schema, rebuilt from git. The database's
  standing backups are rapid_systems': one crash-consistent EBS snapshot
  set a day, 14 kept (`cloudformation/rapid-db-dlm.yaml`), and
  pgBackRest's WAL archive with a daily base backup, four fulls kept
  (`cloudformation/rapid-db-backup-schedule.yaml`,
  `rpms/rapid-db-tools/pgbackrest.conf.in`).
- The inputs bucket refuses overwrites and deletes: a file that went up
  stays, and a second upload's 412 means it is present, not wrong.
- Anything later: nothing is deleted. A failed job is read (`rp job show
  <id>`'s `refusal`; on Batch `aws batch describe-jobs`, then its
  CloudWatch log stream, where rapidpipe's INFO lines are), and rerun
  with `rp job submit --job <id> --job-definition <def>` if transient, or
  `rp job run --job <id>` here. A wrong binding is undone with `rp
  official undo <group>`. `rp job local` with `[difference.paths]` at a
  checkout reproduces a difference failure in about two minutes. A fault
  in the code is fixed by a pull request on `main`, the image rebuilt
  for the new commit, and a new run naming that commit, so the run and
  job records name the code that ran.

## What remains

Carried from part 13's results (through PR 471), with the earlier parts'
items no later part closed; each names where its numbers are.

- **kete's kernels in production** (outside-data-kete): the production
  image fetches from JPL and GitHub at every packet job's import until
  it is promoted to an image of `7681b34b` or later; the daily
  ingest's host job (rapid_systems 632) arrives with the next fleet
  release and needs the hosts stack deployed for its contact value
  (`/rapid/host/ingest-contact`); the DNS block of
  `ssd-api.jpl.nasa.gov`, its removal and the first live ingest are
  Ben's, and until then the match reads the stored day 20261202. A
  flow-log count attributes a NAT record to a node by matching its
  size to the node's own record: the NAT's interface never shows the
  node's address beside the outside host's.
- **onnxruntime's telemetry in production** (outside-data-gate): every
  production difference job still sends to Microsoft's telemetry
  endpoint until production is promoted to an image of this row's
  commit or later; the count of zero is not yet taken on a Batch
  run's flow logs (the run egress report, the same card). The unit
  suite's onnxruntime tests sent it too, from CI and from any host
  that ran them, until this commit.
- **The reference store in production** (outside-data-stsci): the
  production image still fetches from STScI until it is promoted to an
  image of `8a37bdf2` or later, the admin host's daily `sync-crds` job
  arrives with the next fleet release, and the flow-log count on a
  large run is not yet taken (read the NAT gateway's records beside
  the nodes': the busiest nodes' own are the ones the log skips).
- **The nightly drift has no baseline**: its comparator runs 238 and
  239 went with `public` on 2026-11-14 (cutover-db-window-2), and
  `rapid-op-nightly-drift` stays disabled (Ben, 2026-11-14 07:29 UTC)
  until a run at the tip stands as the new one (nightly-drift-gate,
  rapid_docs' drift page).
- **SFFT, the default since sfft-default**: under the OpenUniverse
  block it trails ZOGY on HLWAS only at AB 26 and 26.5 at half the false
  positives (runs 145, 146). OpenUniverse, GBTDS, flight and RimTimSim
  are sampled one epoch each under it (sfft-block-base, runs 154 to 157),
  no more; excluding the zeroed DQ cores from SFFT's fit in the stage
  (PR 435) is recorded, not built. On GBTDS and RimTimSim F213 every
  difference job fails under the block (SFFT's `Singular matrix`, exit 70;
  runs 156, 157); their overlays carry dev's socsims block since PR 535,
  which differences both (runs 164, 163) but leaves GBTDS's core at
  +0.053 and RimTimSim's ring at +0.091 (ZOGY −0.049 and −0.034). Why the
  base block's solve is singular there is a finding for Russ. `dev`'s
  socsims block on the socsims lite overlay differences GBTDS without the
  failure (run 158, 1,998 epochs), its core median +0.066 holding 1,997
  of 1,998 sets at the HLWAS-derived ±0.025.
- **A packet job fails when one import job registers both NED and
  NED-LVS** and a source matches the same galaxy in both: `external`'s
  unique key names the catalog by its import job, not its name, so the two
  rows collide (`UniqueViolation`, run 161's job 32179, a WISEA galaxy on
  flight 1049). The import stage's docstring shows the three catalogs in
  one scope. Until the key or the stage changes, register each catalog by
  its own import job (runs 163 to 165).
- **The rb step and the publisher's field-lock wait**: on the like-for-like record (runs 232 and 233, rapid_docs 214) the packet reads are 1.1 % of host-hours and no longer a wall; the rb step is 45.6 % (prompt) and 52.7 % (bulk), at 26 ms a score on r7i against 17.7 on r8a, and the difference remainder (the publisher's field-lock wait) 27.8 % and 13.2 %. Spot reclaims cost run 233 14.3 % of its job vCPU-h. The hold is now a record (publish-lock-metrics, run 234): since publish-hold-trim (run 235) `sources` and `xsources` load before the locks, and the median hold is 0.41 s against 1.27; whether that shortens the wait under a window's contention is unmeasured.
- **The base re-lock's source move**: the finder's part, photutils 3.1's footprint, is restored by `min_separation` 1.5 (finder-3x3-accept, PR 605). What the newer base still moves on an unchanged setting: run 237 (`rapid-rebuild:132`, base `1e5a0b6d`) against run 235 (base `576304f3`) moves `rb` beyond 1e-6 on nearly every row (max 0.95 on identical xsources) and S/N > 20 sources +3.8 %, packets and held sets equal; which package, unverified. Accepted without a bisect (base-rb-record, rapid_docs `decision-base-1e5a0b6d-rb`): later items build on base `1e5a0b6d` and compare against a run on the same base, run 237 the first.
- **The bright-star residual's cause**: flagged (bit 16384), not fixed;
  about 20 per epoch above S/N 20 on SCA 8 F146, two to three times that
  on SCAs 4 and 5 (parts 10, 11 step 3).
- **The false positives per epoch** under the field rule, a median 224 on
  the injected footprint under ZOGY (part 12 step 1).
- **A star whose peak pixel is masked** is still missed by the PSF-fit
  finder, about 0.6% of SCA 7's sources (PR 439).
- **The gate is inert on a sample run**: it judges a set only from
  `min_epochs` differences, so the five-epoch RimTimSim and three-epoch
  GBTDS runs sent unjudged sets (PRs 437, 438). Replayed at `min_epochs`
  it holds every run 139 epoch on the core (−0.036 to −0.048 against the
  HLWAS-derived ±0.025), so whether GBTDS gets bounds of its own is the team's
  open question (rapid_docs `decisions.md`, open questions; PRs 465, 470).
- **GBTDS gb3's packets fell 1,278 → 1,196** (run 112 on `:77`, run 139
  on `:87`) at equal kept sources, cause unread (PR 470); the reference
  catalog the metric stars come from includes galaxies (PR 465). GBTDS's
  stars are 1.31 times the ePSF's width, so ZOGY's science half is
  mismatched whatever the reference PSF (part 12 step 4). GBTDS SCA 2's
  constant `gaia_dy_px` +0.27 px is not proper motion (PRs 438, 454).
- **RimTimSim completeness** waits on a 260622 truth from the
  simulator's authors (PR 437). F213's core over-subtraction is a
  reference-against-science width mismatch (1.39 against 1.30 px):
  neither the transposed science PSF nor `reference_psf = "science"`
  clears both core and ring (PR 462); the next lever is the reference PSF
  itself or a matched-width kernel, a code knob. r00342's F213 has the
  same kind of width mismatch (part 12 step 5).
- **The OpenUniverse overlay** carries the science's own zero points and
  `sca_gain` 1.0, landed from branch `ou-zp/1-overlay` on Ben's ruling
  (2026-10-27) accepting false positives 493 against 492 inside the
  capped 500 (PRs 451, 492); run 155 read them from the overlay
  (sfft-block-base). Every OpenUniverse
  difference keeps 500 of 2,077 to 3,682 candidates, so its count below
  AB 25 measures the cap (part 12 step 3).
- **Flight program 1049**: 341 unflagged recurrent hot pixels, 472 not
  masked, no one bit fixes them; the pointing oscillation is not
  observable in four 60 s frames; run 118's field 3014319 has no
  reference (PR 445).
- **`forced` grows with the window**: a field's rows quadratically in
  epoch while its 30-day window is open, copies 0.57 of a deep set's
  rows; storing references instead of copies is the later item;
  saturation past a 30-day span is unmeasured (PR 455). Each gzipped
  window file is decompressed once per packet job (PR 476): the one-image
  null epoch's packet job 18.2 → 15.3 s; a window's other images were
  already read once, so the per-image decompression itself remains.
- **The packet's window query** reads the dataset's difference images in
  the MJD window through an unindexed haversine; a q3c or HEALPix
  predicate on `diffimages (ra0, dec0)` at thousands a month (part 12).
- **Cross-band association**: one dataset per filter avoids it; whether
  an object is per band or across bands, and forced photometry in the
  other bands, is undecided (part 9). So is whether a 107.5 s epoch gets a
  reference of its own exposure time (part 9).
- **The injected arms' 415 false positives per epoch** (runs 91, 92)
  against run 88's 385 under SFFT: the shift is in those runs' own
  reference products (`refimages` 22868, 22867), which part unread, PR
  406's reference catalog the candidate.
- **OpenUniverse 28737's ZOGY reproduction shares 323 of 500 ids**, Intel
  against Intel, cause unread (differencer-measure).
- **`diffimages.checksum` cannot agree across two jobs**; ZOGY's negative
  and SFFT's positive PSF-fit catalogs are 71% of a RimTimSim F213
  difference; the `[psfcat_diffimage] output_naive_psfcat_*` keys are
  read by nothing (PR 446).
- **Every `import` manifest's provenance** is the constant "imported from
  IMSS socsimsdb 20260821 run", even for archive Gaia boxes (PR 449).
- **The publisher binds an expected key no loaded row holds** (caught
  afterwards by `validate_run.py`'s lineage check), and no setting turns
  the packet job's Kafka send off (mig-quickstart).
- **`gate.decide` reads the first `sources` input with no `ORDER BY`**;
  insertion order picks the set's own epoch in all 532 multi-source sets
  (PRs 426, 431).
- **`job wait` ends 0 for a job published with a refusal**, where the
  loop counts it failed (PRs 409, 420). **`ToolRunner` has no timeout**
  (PR 407). **A local job dying before `job run` records `running`**
  stays `launched` and a loop counts it pending (part 12 step 7). **Runs
  72's eight and 73's one official sets are unstamped**, cause unread
  (part 12 step 7).
- **The error-handling audit's cut candidates** (the rows of PRs 458's
  and 459's tables), each a mechanism for a
  failure not seen, listed and not built: rows 47, 49, 68, 69, 70, 130,
  132, 133 (PR 458) and 26, 66, 67 (PR 459); the reference's
  MAGZP-missing check and import's PSFKIND mismatch still exit 70, not 65
  (PR 459).
- **Code with no caller outside tests** remains: `products/ids.py`, not
  tested (PR 467); `db/ids.py` (`new_ulid`) was removed on 2026-12-05.
- **A one-epoch packet-equality acceptance depends on placement**:
  nothing pins the instance type (PRs 469, 471).
- **The licence purge and statements** (licence-audit): the purge set, 28 paths and one rapid_systems edit, runs at the switch to `rebuild`; `awaicgen`, `py_zogy.py` and `modules/rubrat` need licence statements from their authors, and SExtractor's eight `cdf` configuration files a third-party notice (rapid_docs 178).
