# RAPID

Repository for the RAPID (***R***oman ***A***lerts ***P***romptly from ***I***mage ***D***ifferencing) project-infrastructure team.

[![Documentation Status](https://readthedocs.org/projects/roman-rapid/badge/?version=latest)](https://roman-rapid.readthedocs.io/en/latest/)

## Getting started

Two worked examples, in plain commands, each ending in a result you can check: [a local test](#a-local-test) runs one epoch through the whole chain on your own machine against a throwaway database, and [a flight program on SMDC](#a-flight-program-on-smdc) runs one on the team's database and Batch, then stops and cleans up after it. Both use `scripts/dev.sh`, which runs `rapidpipe` from this checkout inside a container of the team's pipeline image, so nothing is installed and nothing is looked up by hand.

### What you need

- A RAPID workstation ([Connecting from a laptop](#connecting-from-a-laptop) is how you reach yours), with `podman` (or `docker` under the same commands) and this checkout, your shell at its top. Its instance role carries the image pull, the reads of the public buckets and the RuBR-AT model, and, for the flight example, the team's database and Batch.
- At least 16 GB of memory (the difference peaked at 15.2 GB) and 3 GB of disk beside the image.
- Network access to the public bucket `s3://stpubdata` (read unsigned). The PSF stage's reference comes from the pipeline's own reference store, which the workstation's role reads; no stage contacts `roman-crds.stsci.edu`.

### Connecting from a laptop

A workstation has no port open to the internet. You sign in to SMDC (NASA's single sign-on, with MFA), take a role that is yours alone, and `ssh` runs inside an AWS Systems Manager session to the one workstation that role may reach. `scripts/rapidconnect` does this for you; it is one file and needs no checkout on the laptop. No ssh key of yours is stored on the workstation: at each connection the command hands AWS your public key for 60 seconds (EC2 Instance Connect).

Before you start, an Operator of the team has to have done three things: arranged your SMDC sign-in, added you to the roster (which makes your login and your workstation), and sent you one `rapidconnect setup ...` line. To be added, tell them the login you would like and the address SMDC invited you with.

Once, on your laptop (macOS shown; on Linux install the [AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) (2.22 or later) and the [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html) from AWS):

```sh
brew install awscli session-manager-plugin
mkdir -p ~/.local/bin
curl -fsSL -o ~/.local/bin/rapidconnect https://raw.githubusercontent.com/Caltech-IPAC/rapid/main/scripts/rapidconnect
chmod +x ~/.local/bin/rapidconnect        # ~/.local/bin must be on your PATH
rapidconnect setup --login ... --account ... --start-url ...    # the line you were sent
```

`setup` writes two AWS profiles and an ssh block for `rapid-*` hosts, makes an ssh key for RAPID and signs you in through your browser. Then, and every day after:

```sh
rapidconnect auth        # when the sign-in has lapsed: SMDC asks every 8 to 10 hours
ssh rapid-<login>        # your workstation; scp, rsync and VS Code Remote-SSH work the same way
```

A workstation stops by itself when idle, and any connection starts it again, which takes a few minutes. `rapidconnect lab` opens JupyterLab on it, `rapidconnect vscode` VS Code, `rapidconnect rdp` its desktop, and `rapidconnect dev` runs this repository's `scripts/dev.sh` there ([Working on a branch in a container](#working-on-a-branch-in-a-container)); `rapidconnect help` lists the rest. On the workstation, `psql` reaches the team's database with your own read-only login. To take a newer `rapidconnect`, run the `curl` line again.

If `ssh` is refused: `rapidconnect whoami` shows whether you are signed in and as whom; a sign-in that names an address other than the one in the roster cannot take your role, and an Operator corrects the roster.

### A local test

One epoch of the HLWAS simulation (pointing `001_0001`, SCA 8, F146, pass 4) against a reference built from passes 1 and 2: the loop runs the PSF, three intakes, the reference, the difference and the epoch's packet set here, one after another, with no Batch. It took five and a half minutes on a workstation with the image already pulled (2026-11-20). The work folder is `rapid-work/` beside this checkout (`RAPID_DEV_WORK` moves it), seen as `/work` inside the container; the run is the database's first, so its id is 1.

```sh
scripts/dev.sh image pull
```

Logs in to the team's registry, pulls the newest pipeline image (tagged `<commit40>-<base8>`) and remembers it for the commands below; it prints the image's name.

```sh
scripts/dev.sh db start
```

Starts a throwaway PostgreSQL 18 beside the containers with this checkout's `database/schema.sql` applied (one NOTICE: `postgres:18` lacks q3c). The local target, every command's default below, points the pipeline at it, writes products under the work folder's `out/`, and points a packet job's Kafka send at a closed local port, so nothing reaches the team's topic.

```sh
scripts/dev.sh run -- python -m rapidpipe.science.catalogs.store ingest-gaia --dest /work/gaia --leaves 2/138 --jobs 1
```

Builds a local Gaia DR3 mirror of the one leaf the field is on, order-2 pixel 138 (a 212 MB download from `https://data.lsdb.io/hats/gaia_dr3/gaia/`), in the work folder. It prints its record, `"leaves_done": 1` and `"complete": false`: it is one leaf of 2,016, so it is registered below as partial, which the team's mirror never is.

```sh
scripts/dev.sh run -- rapidpipe dataset create --name r00342-local \
  --description "HLWAS r00342 on a laptop"
```

Registers the dataset the run below names: `run create` refuses a dataset `datasets` does not hold, so a misspelt name cannot start an object catalog of its own. It prints the name.

```sh
scripts/dev.sh run -- rapidpipe run create --why "local test" \
  --overlay rapidpipe/settings/datasets/hlwas-r00342.toml \
  --set 'intake.source_root="s3://stpubdata/roman/nexus/soc_simulations/r00342/l2/"' \
  --set reference.selection.before_mjd=61591.4056 \
  --set packet.ned_match=false --set packet.lvs_match=false --set packet.ss_match=false \
  --survey HLWAS --dataset r00342-local
```

Records the run, the settings resolved once from the shipped base, the HLWAS overlay and the `--set` terms, and prints its id, `1`. The source root and the reference bound (F146's, between its third and fourth passes) are the two keys the base leaves absent. The three matches switched off are NED, NED-LVS and the solar-system predictions, none of which is built locally, so the packets carry Gaia matches and null NED and solar-system fields. `--who` is your login name and `--revision` this checkout's commit, both by default.

```sh
cat > ../rapid-work/live.json <<'END'
[{"open": {"survey": "HLWAS", "dataset": "r00342-local", "run": 1}}]
END
scripts/dev.sh run -- rapidpipe official change --group /work/live.json --why "run 1 live"
```

Makes run 1 the live run of its dataset, so each job's products become official as it publishes. It prints the change group's id, `1`.

```sh
scripts/dev.sh run -- rapidpipe job local --run 1 --stage import \
  --scope '{"gaia": {"name": "gaia", "version": "DR3", "prefix": "/work/gaia", "partial": true}}' \
  --expects '[{"product": "catalogs", "key": {"dataset": "r00342-local", "name": "gaia", "version": "DR3"}, "binding": null}]'
```

Registers the local mirror as the dataset's Gaia catalog, which the intake and the packet stage read. It prints the job's result, `"published": true` and `"refusal": null`.

```sh
scripts/dev.sh run -- rapidpipe loop --run 1 --local --filters F146 --scas 8 --pointings 001_0001 --passes 1,2,4
```

Runs the selection to the end here: each pass prints one JSON line and runs the jobs it planned, in stage order, until a pass finds nothing left, and exits 0. Passes 1 and 2 are before the bound, so they are the reference's frames; pass 4 is differenced and packeted. The packet job's send is refused on stderr, `packet set <job>: not produced (KafkaTimeoutError: ... Unable to bootstrap from ['127.0.0.1:9']); left unstamped`, with its traceback, then `job <job> (packet) published`: the redirect working. The last pass's line reads `"drained": true`.

```sh
scripts/dev.sh run -- python scripts/validate_run.py --run 1
scripts/dev.sh run -- python scripts/read_packets.py
```

The result: `validate_run.py` ends `run 1: 5/5 checks PASS`, and `read_packets.py` reads the official packet set back and prints `Packet reader: 1 set(s), CLEAN`, both exiting 0. The products are under `../rapid-work/out/1/<stage>/<job>/1/`; `scripts/dev.sh run -- rapidpipe run show 1` prints the run and its jobs, and `scripts/dev.sh run -- rapidpipe job show <job>` one job's inputs and bindings.

```sh
scripts/dev.sh db stop
```

Removes the throwaway database, everything in it, and the pod it ran in. `../rapid-work/` stays until you delete it; a second test needs `db start` and the commands above again, or, on the same database, a dataset name of its own (`--dataset r00342-local2` in each command, registered first by `dataset create --name r00342-local2`), since a dataset has one live run.

### A flight program on SMDC

One night of program 1049 (four F158 WFI02 epochs, observation 2 visit 1) on the team's database and Batch, under a dataset of your own: `flight` itself is one dataset, the team's, whose live run admits new files and is changed only on purpose ([datasets](https://roman-rapid.readthedocs.io/en/latest/system/datasets.html)). It differs from the local test in four ways: `--target deployed`, so the container reaches the team's database under the workstation's role; the jobs run on Batch, from the image, not from this checkout; the catalogs are the team's copies; and the run is stopped and cleaned up at the end. The values in angle brackets are the team's bucket and queue names, which this repository does not carry (it names no account, bucket or host): the scratch bucket, the Batch queue and the catalog copies' prefixes are in step 1 of [Starting a night](https://roman-rapid.readthedocs.io/en/latest/system/loop.html#starting-a-night), the inputs bucket on the [datasets page](https://roman-rapid.readthedocs.io/en/latest/system/datasets.html).

```sh
scripts/dev.sh image pull
scripts/dev.sh image rev
scripts/dev.sh sync <the commit image rev printed>
```

Pulls the newest image, prints the commit and branches it was built from, and puts this checkout at that commit. A Batch job runs the image's commit, so with the checkout there too the run records that commit as its revision by itself; at any other commit `run create` refuses until you name `--revision`.

```sh
export RAPIDPIPE_OUTPUTS_ROOT=s3://<the scratch bucket>/rapidpipe/<your login>
export RAPIDPIPE_BATCH_JOB_QUEUE=<the prompt queue>
```

Where the run's products go and the Batch queue the loop submits to; the deployed target passes both into the container. Put them in your shell profile once.

`RAPIDPIPE_EXPIRING_ROOT`, a second `s3://` root, is optional: with it set, each job uploads the files no later job reads (whatever `rapidpipe/products/stores.py` does not keep) under that root, at the same path, and the rest under the outputs root. A job's `manifest.json` lists every file it uploaded and which of the two it went to (`files`).

```sh
scripts/dev.sh run --target deployed -- rapidpipe dataset create --name flight-1049-<your initials> \
  --description "program 1049 trial by <your initials>"
```

Registers your trial's dataset, a name of its own so its objects stay apart from `flight`'s ([datasets](https://roman-rapid.readthedocs.io/en/latest/system/datasets.html)); `rapidpipe dataset list` prints those registered.

```sh
scripts/dev.sh run --target deployed -- rapidpipe run create --why "program 1049 trial" \
  --overlay rapidpipe/settings/datasets/flight.toml \
  --set 'intake.source_root="s3://<the inputs bucket>/flight-1049/"' \
  --set reference.selection.before_mjd=61337.4594 \
  --survey <the survey> --dataset flight-1049-<your initials>
```

Records the run under the flight overlay and prints its id, called `N` below. Every value is yours to choose but the overlay: the source root is the prefix `scripts/stream_l2_files.py 1049` filled ([The command line](#the-command-line)); the bound decides which epochs build the reference (before it) and which are differenced (at or after it), and 61337.4594 is program 1049's, the first three epochs building the reference for the fourth ([datasets](https://roman-rapid.readthedocs.io/en/latest/system/datasets.html)); the survey is the name the live binding is kept under with the dataset (whether `run create` should require one is an open question).

```sh
cat > ../rapid-work/live-N.json <<'END'
[{"open": {"survey": "<the survey>", "dataset": "flight-1049-<your initials>", "run": N}}]
END
scripts/dev.sh run --target deployed -- rapidpipe official change --group /work/live-N.json --why "run N live"
```

Makes run `N` the live run of your dataset; it prints the change group's id.

```sh
scripts/dev.sh run --target deployed -- rapidpipe job local --run N --stage import \
  --scope '{"gaia": {"version": "DR3", "prefix": "<the Gaia mirror>"}, "ned": {"version": "36.1_20260527_v2", "prefix": "<the NED copy>"}, "lvs": {"version": "20260424", "prefix": "<the NED copy>"}, "ss": {"version": "rolling", "prefix": "<the ss root>"}}' \
  --expects '[{"product": "catalogs", "key": {"dataset": "flight-1049-<your initials>", "name": "gaia", "version": "DR3"}, "binding": null}, {"product": "catalogs", "key": {"dataset": "flight-1049-<your initials>", "name": "ned", "version": "36.1_20260527_v2"}, "binding": null}, {"product": "catalogs", "key": {"dataset": "flight-1049-<your initials>", "name": "lvs", "version": "20260424"}, "binding": null}, {"product": "catalogs", "key": {"dataset": "flight-1049-<your initials>", "name": "ss", "version": "rolling"}, "binding": null}]'
```

Registers the team's four catalog copies under your dataset, once; it names each copy's prefix and copies nothing. It prints `"published": true`. Without a copy whose `[packet] <name>_match` is on, the loop stops with exit 64 when the first packet job is due, naming the missing one.

```sh
scripts/dev.sh run --target deployed -- rapidpipe loop --run N --programs 1049 --dry-run
```

Prints the first pass's plan as JSON and does nothing: it submits nothing, records nothing and assigns no exposure id. On a fresh run the plan is one `psf` submission and `"new"`, the count of files the selection admits that no intake has taken in (4 here); the intakes are planned the pass after the PSF is published, so a dry run then lists them, and a new exposure under `unassigned`. Read it before spending Batch time; a selection that admits no file is refused, naming the term that admits none.

```sh
aws batch describe-job-definitions --job-definition-name rapid-pipeline --status ACTIVE \
  --query 'sort_by(jobDefinitions, &revision)[-1].[revision, containerProperties.image]' --output text
```

Prints the newest revision of the scratch job definition, called `R` below, and the image it runs, `…/rapid-pipeline@sha256:<digest>`. Name the job definition by that number, `rapid-pipeline:R`: a bare `rapid-pipeline` is whatever revision is newest when Batch reads it, so a release registered while the run goes would change the build under it. `scripts/dev.sh image rev` and the `revision` that `rapidpipe run show N` prints should name the commit of that image.

```sh
scripts/dev.sh run --target deployed -- rapidpipe loop --run N --programs 1049 --job-definition rapid-pipeline:R
```

Submits the selection one stage forward per pass on Batch and prints one JSON line a pass, every 30 seconds, until a pass finds it drained: exit 0, or 1 when a job failed, named on stderr (`rapidpipe job show <id>` gives its `refusal`).

A reference whose frames do not cover enough of its field is one such failure, and an expected one: the reference job is recorded `failed` with exit code 65 and a `refusal` naming the coverage, `estimated coverage <f> < <minimum>` or `measured coverage <f> < <minimum>` (the flight overlay's `[reference.selection] selection_type = "coverage"`), the field's differences wait for a reference, and the loop exits 1. That row is told from a fault by its reason: any other failed job of the run keeps its own exit code and reason, and is a fault to read.

The digest the first command printed names the build this run tests, and it is what a promotion to production takes ([A production run](#a-production-run)).

The after-every-run account is `rapidpipe run account`. For a closer look at a test run, on request:

```sh
scripts/dev.sh run --target deployed -- python scripts/check.py --run N
```

The result: one line per check, `<name>: <state>, <examined> of <in scope> <unit>, <s> s`, the state `passed`, `sample passed`, `failed` (with its first counter-example), `not completed` or `not applicable`; exit 1 on a failure, 2 when a check did not complete. `--list` gives each check's contract and cost, `--only` chooses checks, `--sample K` or `--full` the size, `--budget S` each check's seconds. `scripts/check_run.sh`, the full acceptance suite, is not run after production runs: over a run of 7,091 packet sets (2.58 billion forced-photometry rows) it takes about 88 hours.

```sh
scripts/dev.sh run --target deployed -- rapidpipe run stop --run N --why "trial checked"
```

Records the run as stopped (who, when, why), so no further job of it is admitted on any path (the loop, `job local`, `job submit`, `job run`), and asks Batch to end any job of it still queued or running. It prints what it did as JSON. Stop a run that is going wrong the same way, at any time.

```sh
scripts/dev.sh run --target deployed -- rapidpipe run cleanup --run N
```

Lists, as JSON with file counts, the run's attempt directories that hold no published product (failed attempts, and published jobs' other attempts), and removes nothing; published and official products are counted and never listed. It refuses, naming the job, while any job is not shown to have ended. `--delete` removes exactly that list; on S3 it needs `s3:DeleteObject` under the outputs root, which the workstation roles do not hold today, so ask for the removal until they do.

A trial's live binding is closed once it is checked, so the live list names only what is running: `rapidpipe run show N` prints its id as `"live"`, and a group file `[{"close": <that id>}]` given to `official change` closes it.

### A production run

A production run is the scratch run above with two values changed and nothing added; every other command is the same.

```sh
export RAPIDPIPE_OUTPUTS_ROOT=s3://<the products bucket>/rapidpipe
```

The outputs root, set before `run create`. The production job role writes under this root and nowhere else, so a production run left on a scratch root fails at its first job's upload. The products bucket's name is on [the command line page](https://roman-rapid.readthedocs.io/en/latest/system/tool.html#where-it-runs).

```sh
aws batch describe-job-definitions --job-definition-name rapid-pipeline-production --status ACTIVE \
  --query 'sort_by(jobDefinitions, &revision)[-1].[revision, containerProperties.image]' --output text
```

Prints production's revision, called `P` below, and the image it runs. Its digest should be the one a scratch run of yours has checked; the checkout `scripts/dev.sh image rev` placed is then at production's commit too.

```sh
scripts/dev.sh run --target deployed -- rapidpipe loop --run N --programs 1049 --job-definition rapid-pipeline-production:P
```

The loop names the production job definition by its number, as it names the scratch one. No model override is needed: the real/bogus model's bucket is the deployment's own (`RAPIDPIPE_MODEL_BUCKET`, below), so a production run sets no `difference.rubrat.model_prefix`.

Production moves only by a promotion: `rapidctl pipeline promote <sha256:digest>` of a build a scratch run has checked, the digest the scratch job definition's command printed for that run, so the build promoted is the build tested; promoting by the newest revision or tag at the time can be another build. An Operator runs it (`rapid_systems`' `rapidctl`).

### Taking a run's products out of official

`rapidpipe official undo <group> --why Y` applies the inverse of one change group: it closes every binding the group opened and opens again, as new rows, every binding it closed. A run's products became official in many groups, one per published job (the `"group"` each job's result printed, and the `opened_group` of each binding `rapidpipe job show <job>` lists), plus the group that made it live. To retract a run, undo those groups, the newest first; a group whose binding has since moved (a later run superseded it) is refused, naming that binding and the change group that closed it, which is undone first if the later run's binding is to go too; otherwise the later run's binding stands.

A retracted run's dataset does not take its files in again. The loop plans an intake for a listed file only when no intake job of the dataset is published for it (in any run) and no intake job of this run exists; bindings do not enter that rule, so closing or undoing every binding of a dataset leaves its files taken in. To process one file again within its dataset, `rapidpipe reprocess --run R --stem STEM` records its intake, difference and packet jobs in turn (`--skip-intake` starts at the difference, on the file's official L2 row), each expecting the binding open on its key, so under the live run each replaces the one before; with the loop's selection terms in place of `--stem` it does the same for every official L2 file of the dataset the selection admits; to process every file again under a new recipe without touching the dataset's bindings, create a run under a new dataset name.

What it leaves in place: every row the run's jobs wrote (the `*_official` views stop showing the retracted ones, since they read through the open bindings), every file under the outputs root, the jobs and their attempts, and the closed bindings themselves, with who closed them, when and why. Work of other runs built on them stays as it is: a reference another run reused, an object a later difference joined. A packet already sent is not recalled: the packets are on the Kafka topic for its retention and consumers may have read them. `official undo` of the undo puts the products back.

### Working on a branch in a container

The team's images are in the SMDC account's private registry, repository `rapid-pipeline`, tagged `<sha>-<base8>` for each commit of `main` built for Batch (`rapidctl pipeline build <sha>`; the full sha, then the first eight hex of the base image's digest, so one commit built on two bases has two tags); the image's commit is its `org.opencontainers.image.revision` label, which `scripts/dev.sh image rev` prints. You can build one yourself ([`containers/README.md`](containers/README.md)). The same workstation carries the rapid Python environment at `/opt/rapid/conda/envs/rapid` (`rapid_systems`' README, Python environments).

To run a branch of this checkout, its tests included, in a container of the team's image on your workstation, without building an image: `rapidconnect dev <command>` from your laptop (`scripts/rapidconnect`, [Connecting from a laptop](#connecting-from-a-laptop); an Operator's `rapid dev` is the same), which syncs the workstation's checkout to the commit your laptop's checkout is on and runs `scripts/dev.sh <command>` there. The commands are dev.sh's (`scripts/dev.sh --help`, or `rapid dev --help`). The container mounts the checkout at `/code` ahead of the `rapidpipe` installed in the image (`PYTHONPATH`), so `rapidpipe`, `python -m pytest` and the stages run the checkout's code on the image's dependencies and tools, and `work/` at `/work`. A branch that changes `requirements.txt` needs a rebuilt image, since the image's libraries are the ones that run. The target is what the container runs against:

- **`--target local`** (the default): a throwaway PostgreSQL 18 beside the container with `database/schema.sql` applied, `PG*` set to it, products under the work folder's `out/`. For the test suites and scratch runs. The work folder is yours, mounted at `/work`: inputs you hand the container and what you take out, with `out/` inside it as the pipeline's outputs root. It is `RAPID_DEV_WORK`, by default `rapid-work/` beside the checkout; set it once in your shell profile to put it elsewhere (`work/` inside the checkout is git-ignored).
- **`--target deployed`**: your shell's `RAPID_PARAMETER_PATH`, which must be set, so the container reaches the deployed database under the workstation's instance role ([`docs/runbook.md`](docs/runbook.md), The environment), with `RAPIDPIPE_OUTPUTS_ROOT` from your environment. A run there is a real run: use a dataset of your own.

```sh
git push                                                  # the workstation is synced to this commit
rapidconnect dev image pull                               # the newest pipeline image; `image pull TAG` for another
rapidconnect dev db start                                 # the throwaway database (stop, reset, status)
rapidconnect dev shell                                    # bash in a container, this checkout at /code
rapidconnect dev run -- python -m pytest tests/unit -q    # one command instead of a shell
rapidconnect dev run -- python -m pytest tests/db tests/cli -q
rapidconnect dev run --target deployed -- rapidpipe run show 7
rapidconnect dev --ref main shell                         # the main branch instead of your commit
```

On the workstation itself the same commands are `scripts/dev.sh image pull`, `scripts/dev.sh db start` and so on, with `scripts/dev.sh sync REF` as the sync `rapidconnect dev` does first. The image carries no git: commit from the workstation, not the container. For a VS Code session in the same container, open the checkout over Remote-SSH (`rapid vscode`), export `RAPID_DEV_IMAGE=$(scripts/dev.sh image pull)` in your login shell, and "Reopen in Container" with `.devcontainer/local` (starts the throwaway database itself) or `.devcontainer/deployed`.

## Repository rules

This repository is public and portable. Account identifiers, bucket names and hostnames are injected at deploy time, never committed. Reference bulk data artifacts (product listings, large generated files) with the command to reproduce them instead of committing them.

The [specification](https://roman-rapid.readthedocs.io/en/latest/system/specification.html) is the design authority for repository boundaries and stage interfaces. [AGENTS.md](AGENTS.md) presents the same rules for coding agents, plus the package map and test/CI conventions.

### Layout

`rapidpipe/` is the pipeline package; `database/` holds the schema (`schema.sql`) and the sky-tessellation helpers; `modules/` and `cdf/` hold the helpers, scripts and configuration files the stages use; `containers/` holds the image recipe; `tests/`, `scripts/` (the public-safety check among them), `docs/` and `c/` (vendored C tool source) complete the tree. [AGENTS.md](AGENTS.md) has the full layout table.

## Package

The distribution is `rapid-pipeline`; its import package is `rapidpipe`. The [foundation page](https://roman-rapid.readthedocs.io/en/latest/system/foundation.html) is the design authority for its database side: one schema file, runs and jobs, the publisher, official bindings changed in recorded groups, and the verbs below. `rapidpipe.foundation` holds those operations over [`database/schema.sql`](database/schema.sql); `rapidpipe.db` holds the connection, which gets database credentials through the `PG*` environment or an AWS Secrets Manager secret named by `RAPID_DB_SECRET_ID`, never through arguments or a committed file.

Every stage runs under a job (`job local`, `job run`, below): one contract, `rapidpipe.foundation.JobContext`.

## Python versions

[`requirements.txt`](requirements.txt) names what the code needs, as floors. [`python-lock/`](python-lock/README.md) decides the versions: the team's image and this repository's test workflows run on its lock. To install the same versions elsewhere, `pip install -r requirements.txt` with that lock as constraints, on the Python it names.

## Container

[`containers/rapid-pipeline`](containers/rapid-pipeline) holds the recipe that builds `rapidpipe` into a runnable image over a base environment supplying its dependencies. Which base image that is and where the built image is published are decided and owned outside this repository, in `rapid_systems`. See [`containers/README.md`](containers/README.md) for how to build the recipe locally.

## The command line

The database is built by `psql -v ON_ERROR_STOP=1 -f database/schema.sql` on an empty PostgreSQL 18 ([`database/README.md`](database/README.md)). The verbs:

- `rapidpipe run create [--who W] --why Y [--revision REV] [--settings FILE] [--overlay DATASET.toml] [--set TABLE.key=VALUE ...] --survey S --dataset D` records a run (a recipe someone launched for a reason) and prints its id. `D` must be registered: a dataset `datasets` does not hold exits 64, naming the registered ones, and records nothing. `--who` is your login name when left out, here, on `run stop` and on the two `official` verbs (never `root`, which names nobody: say who then). `--revision` is `RAPID_SOURCE_REVISION`, the commit of the code running, where the environment sets it: the image does, to the commit it was built from, and `scripts/dev.sh` does when its checkout and its image leave one answer; where it is unset the run names its revision itself. The body it stores is resolved here, once, from three layers: `FILE` (default the shipped `rapidpipe/settings/base.toml`; TOML, or JSON when its name ends in `.json`), the dataset's overlay (`rapidpipe/settings/datasets/`, only the keys that differ, each with the measurement that earned it), then each `--set` in order (a TOML value, strings quoted). A key the base lacks is refused, naming it, except the two the base documents as absent by default (`intake.source_root`, `reference.selection.before_mjd`). The run also stores the body's hash and each layer's name and SHA-256 (`runs.layers`), which `run show` prints.
- `rapidpipe dataset create --name D --description TEXT [--injected VERSION]` registers a dataset, which runs may then name, and prints it; a name already registered exits 1. A dataset to be made from injected copies is given `--injected`, the version of the synthetic catalogue they carry: that mark is what says it is injected, and nothing of a run of it is sent to a topic. `rapidpipe dataset list` prints the registered datasets (`name`, `description`, `created`, `injected`) as JSON. `schema.sql` registers `flight`.
- `rapidpipe official change --group FILE [--who W] --why Y` applies one change group in one transaction and prints its id. `FILE` is a JSON list of items, each with `close` (the id of an open binding) and/or `open` (a product binding `{"product", "key", "job"}` or the live binding `{"survey", "dataset", "run"}`).
- `rapidpipe official undo <group-id> [--who W] --why Y` applies the inverse of a change group (close what it opened, open as new rows what it closed) and prints the new group's id.
- `rapidpipe run show <id>` prints the run, its live binding and its jobs as JSON. `rapidpipe run show <id> --toml FILE` writes the run's stored settings body to `FILE` as TOML instead: a base that `rapidpipe run create --settings FILE` stores as the same body, with the same `settings_hash`, so a run's settings can be read, compared with another's, or used again without retyping its overlay and `--set` terms.
- `rapidpipe run stop --run N [--who W] --why Y` stops a run: it records who, when and why on the run, marks `failed` the jobs recorded and not yet submitted, and asks Batch to cancel or terminate every job of the run that has not ended, printing what it did as JSON. From then on the run takes no job: `loop`, `job local`, `job submit` and `job run` refuse it (exit 1), saying who stopped it and why, and a container Batch starts after the stop does no work. A submission in flight when it is called is waited for and ended with the rest. A stopped run is not started again; a new run takes the work on. It may be repeated, to ask Batch again.
- `rapidpipe run cleanup --run N [--delete]` is for a stopped run whose every job has ended: it prints, as JSON, the attempt directories under `RAPIDPIPE_OUTPUTS_ROOT` that belong to the run's jobs and hold no published product (a failed job's attempts, and a published job's attempts other than the one it published), with their file counts, and removes nothing. Published attempts, which hold every product a row or an official binding names, are counted and never listed; files under the run's prefix that are no job's attempt are counted as unrecognised and never removed. A run that wrote under more than one root (a production run's intakes under the products root, its imports under a scratch root) is listed one root at a time: `elsewhere` counts the published jobs that wrote under another root and names those roots, and the command refuses only when no published job of the run wrote under `RAPIDPIPE_OUTPUTS_ROOT`. With `--delete` it removes exactly the listed files, checking each attempt again as it comes to it; one published meanwhile is kept and named, exit 1. It refuses, naming the job and what would end it, while any job is not shown to have ended: a row still `launched` or `running`, a Batch job Batch reports active, or one with no recorded end that Batch no longer describes (Batch forgets a job about a week after it ends, so list a stopped run within the week). On S3 the removal needs `s3:DeleteObject` under the run's prefix.
- `rapidpipe run diff RUN [OTHER] [--settings FILE] [--overlay FILE] [--set TABLE.key=VALUE ...]` prints one line per settings key on which run `RUN`'s stored body differs from run `OTHER`'s, or, without `OTHER`, from the body `run create` would resolve from the layers given, without creating a run: `key: RUN's value -> the other's`, values as JSON, `(absent)` where a body lacks the key; exit 1 when they differ, 0 when not. A recipe, `rapidpipe/settings/recipes/<name>.toml`, is one named overlay holding every key in which a recurring run differs from the base; its header names what a launch supplies beside it (the source root, the reference bound, the survey, the selection and the imports), and `run diff N --overlay` proves it against a run made from it.
- `rapidpipe run account --run N` prints the run's account as JSON, from the database alone (no file, topic or Batch read): its jobs by stage and state with the failed and refused ones grouped by their refusal; what each L2 file it took in became (a difference published, outstanding or failed, a reference epoch, no reference, or `unaccounted`) and what each of its differences' packet set became; its official packet sets sent, held by the quality gate, inside their send window and unsent past it; each catalog whose match did not run for a published packet set, with the number of sets and one example job (`matches_not_run`); per stage and metric its median beside the median of its dataset's five most recent earlier runs with a published job, named under `compared_with`; and the calibration software and CRDS references its intake jobs recorded, each marked new when none of those runs recorded it. Under `[reference.generations] rule = "doubling"` an image the rule does not search is `not_searched` and its history difference, which never has a packet set, `history_only`; `generations` counts the images searched, waiting and not searched by reason, and the tiles by the generations they had built. `live` says whether the run holds its dataset's live binding: under a run that is not live, jobs published unbound for that reason alone are counted `unbound` and are not failures. `attention` lists plain reasons a person should look and `outstanding` the work not yet finished: exit 1 when `attention` names anything, else 2 while anything is outstanding (ask again later), else 0. `rapidpipe loop` prints the same account as its last line when it drains; an account it cannot read is one line on stderr and leaves the loop's exit code as it was.
- `rapidpipe job show <id>` prints the job, its recorded inputs and every binding of its rows as JSON.
- `rapidpipe job wait --job N [N ...] [--timeout S] [--interval S]` blocks until every named job is `published` or `failed`, reconciling their runs with Batch at each check (every 30 s by default, giving up after `--timeout`, 7,000 s by default), and prints their states: exit 0 when every job published, 1 when one failed or was published with its binding refused (each named on standard error), 2 when the timeout came first. A job published unbound only because its run is not live is no failure, as in `run account`. It is the one waiter for jobs submitted by hand.
- `rapidpipe inject --source FILE --catalogue FILE [--catalogue FILE ...] --version V --calibration ROOT --destination ROOT` renders a synthetic catalogue's sources (`scripts/injection_catalogue.py`) into a copy of one L2 file, `<root>/l2/<file set>/<date>.asdf`, each at its flux at the exposure's start, and writes `l2/<file set>/<date>.asdf`, marked with the catalogue version, and `catalog/truth/<file set>/<date>.parquet` under the destination, once: a copy already there is left alone. The ePSF and photometric references are read by the file's own names from `epsf/` and `photom/` under the calibration root, which the reference store (`crds/` in the catalogs bucket) is. It needs no run and no database (`rapidpipe/cli/inject.py`). The duty `injected-copies` submits it on Batch for every arrival admitted at a label that names a catalogue version (`vpo candidate LABEL ... --injected V`; `rapidpipe/vpo/injected_copies.py`).
- `rapidpipe vpo run DUTY [--dry]` makes one pass of a duty of regular operations and prints its line of JSON; `vpo status` lists the duties, `vpo show DUTY` describes one, and `vpo pause` and `vpo resume` stop and restart one (`rapidpipe/vpo/__init__.py`). `vpo scope add`, `vpo scope end` and `vpo scope show` are the scope record: which delivered L2 the environment fetches and processes, as named entries added and ended by command (`rapidpipe/vpo/scope.py`; `docs/runbook.md`, The scope). The fetch and arrivals duties work from it once it has had an entry and from the environment's settings file until then, each line saying which (`scope`); `vpo scope seed` writes that file into the record, once. `vpo image LABEL --image IMAGE --why TEXT` replaces the image of the current label or the candidate in place, on the operator's declaration that the new one performs the same calculation (`docs/runbook.md`, The labels). `vpo score LABEL [--json]` prints the score of a label that has an injected side, from the rows the duty `injected-score` keeps (`rapidpipe/vpo/injected_score.py`).
- `rapidpipe reprocess --run R (--stem STEM | SELECTION) [--skip-intake] (--job-definition D [--job-queue Q] | --local | --dry-run) [--timeout S] [--interval S]` processes one L2 file of the run's dataset again: an intake, a difference and a packet job, or the difference and packet alone with `--skip-intake`, each recorded once the one before it is published and expecting the binding open on its key then, on Batch (waiting for each, as `job wait` does) or here with `--local`; `--dry-run` prints the jobs and records none. The file must have an official `l2files` row read from `STEM` (exit 64 otherwise; a file not yet taken in is the loop's). Under the live run each job replaces its predecessor's binding; under a run that is not live each is an unbound candidate for an `official change` group. It prints the jobs with their states, groups and refusals as JSON and exits 1 when a job fails or is refused its binding under the live run, or a job of the run is already pending on the file or its key (nothing after it is recorded), and 2 when a Batch job has not ended within `--timeout`, leaving it running. With a selection (the loop's `--filters`, `--scas`, `--pointings`, `--passes`, `--exposures`, `--programs`, `--stems`, `--mjd` or `--dates`, at least one not `all`) in place of `--stem`, every official L2 file of the dataset the selection admits goes through the same chain, stage by stage: every intake, then every difference, then every packet, each stage in chunks of at most the run's `[batch] max_submissions_per_pass` and differences of at most its `max_differences_in_flight`, each chunk waited for (`--timeout` per chunk) before the next. A file whose job fails or is refused stops alone; a file with a job of the run pending on it is not started. `--dry-run` prints the count and the files' stems and keys. It prints each file's chain and outcome and exits 0 when every file completed, 1 when one failed, was refused or was not started, 2 when the rest completed and one had a job not ended, and 64 when the selection admits no official row. Packets already sent are not recalled ([the ruling](https://roman-rapid.readthedocs.io/en/latest/system/decisions.html)).
- `rapidpipe job local --run R --stage NAME --scope JSON [--inputs JSON] [--expects JSON]` records a job under run `R` with its inputs (the lists `rapidpipe.foundation.create_job` takes) and runs it here; `rapidpipe job run --job J` runs an existing job's next attempt. Running a job reads it first and stops at once if it is published; otherwise it calls the stage's `run(job)` in this process with a `rapidpipe.foundation.JobContext` (job, run, scope, the run's settings body, the recorded inputs, the attempt's prefix `<RAPIDPIPE_OUTPUTS_ROOT>/<run>/<stage>/<job>/<attempt>/`), then publishes the attempt and prints the publisher's result as JSON. The stage writes its files and `manifest.json` and never publishes. The outputs root is a `file://` or `s3://` URL; under `s3://` the stage writes a local working directory that is uploaded, manifest last, before publishing. `rapidpipe job submit` takes `job local`'s arguments, or `--job J` in their place for a new attempt of an existing job, and `--job-definition NAME` always (`--job-queue Q` names another queue for this one submission), records the job and submits one Batch job on `RAPIDPIPE_BATCH_JOB_QUEUE` whose command is `job run --job J` in the image, passing `RAPIDPIPE_OUTPUTS_ROOT` (`s3://` only) and `RAPID_DB_SECRET_ID` when set. An exposure's `expid` is the integer `exposure_ids` holds for the exposure's name in its dataset (`rapidpipe exposure id --dataset D --name N` prints it, assigning one when the dataset has none; the loop resolves it for every file it takes in), so an `import` of an epoch and a hand-run `intake` take their scope's `expid` from that verb. The foundation's stages are `import` (`rapidpipe.stages.import_products`) and `packet` (scope `{"expid", "sca", "fid"}`; inputs: the epoch's source set, the science `psfs`, the Gaia `catalogs` product, the `refimages`; it reads the triggers' objects and members (the xobjects and xmemberships of the set's xsources), their exposures, the forced window's `diffimages` and `l2files` and the official `packets` sets' forced rows as they stand at its read and records them; outputs Avro packets of the current alert schema and the `packets`, `forced` and `external` tables) and `reference` (scope `{"field", "fid", "sca"}`; inputs: the `l2files` to coadd; outputs the mosaic, its coverage and uncertainty maps and SExtractor catalog, and the `refimages`, `refimimages`, `refimcatalogs` and `refimmeta` tables), with `intake`, `psf` and `difference` beside them ([Getting started](#getting-started) runs all six).

`python scripts/read_packets.py [--job N ...] [--out FILE]` reads published packet sets back (the Avro, `packets_official`, `forced_official`) and writes a validation report, exiting non-zero on any failure; a packet job sends its own official set to the Kafka topic its run's `[kafka]` table names as its last act, one message per packet keyed by the dataset with the set and sid in its `rapid-set` and `rapid-sid` headers, stamping `jobs.kafka_published_at` and the partition and first and last offsets after every acknowledgement; `rapidpipe publish --run N [--settings FILE]` sends the run's official sets not yet stamped (the re-publication verb and the recovery sweep, run beside a loop, which does not send), and `python scripts/consume_packets.py --run N` reads each set's recorded range back, counts its packets and compares the bytes of one set per field with the outbox; `python scripts/check.py --run N [--only NAME,...] [--sample K | --full] [--budget S] [--json]` runs any of a run's checks on request, on a deterministic sample or in full, each reported `passed`, `sample passed`, `failed`, `not completed` or `not applicable` with what it examined (`--list` for the checks); `scripts/check_run.sh --run N [--settings F]`, the full acceptance suite and not for production runs, runs a run's three checks (`validate_run.py`, `read_packets.py` over its bound packet sets eight processes at a time, `consume_packets.py`) and prints one line, `Check run N: CLEAN|FAIL validate ... reader ... consumer ...` with each one's count and seconds, exiting non-zero on any failure; `rapidpipe loop --run N [--filters F146] [--scas 8] [--pointings VVV_EEEE,...] [--passes P,...] [--exposures PREFIX,...] [--programs P,...] [--stems STEM,...] [--mjd LO-HI | --dates LO..HI] (--job-definition D [--job-queue Q] | --local | --dry-run) [--stage NAME] [--once] [--max-intake N] [--interval S]` (every selection term `all` when left out, `--dates` and `--mjd` included; each term's `--help` says whether it bounds the files taken in, the official L2 rows, or both, and a first pass that admits no file is refused naming the term that admits none) lists the run's `[intake] source_root`, submits every ready job of the selection one stage forward on Batch (intake, reference, difference, which associates its own sources and xsources with the objects and xobjects of their fields as they stand, then a packet per official source set, in any order), printing one summary line per pass and repeating every `--interval` seconds (30 by default) until a pass finds the selection drained (exit 0) or a job of the run has failed or was published with its binding refused (exit 1); a pass sends nothing to the topic; sent SIGUSR1, the loop drains on request: it submits no further psf, intake, reference or difference job, keeps submitting the packet job of every difference that publishes, and exits 2 (1 with a failed job) once nothing of the run is pending and no packet job is left to submit; `loop --local` runs each planned job here instead, as `job local` runs one, with no Batch and no job definition, passes repeating at once; `loop --dry-run` prints one pass's plan as JSON and does nothing; `--stage NAME` keeps one stage's jobs and implies `--once` ([the loop page](https://roman-rapid.readthedocs.io/en/latest/system/loop.html)); `database/queries.sql` holds the read queries the official views answer.

`python scripts/reference_coverage.py (--run R | --dataset D [--program P]) --out DIR [--filter NAME ...] [--before-mjd MJD] [--no-maps] [--json]` reports which references a run, a dataset or a program has and how they cover the sky its L2 files do, outside the pipeline: `DIR/references.md` (one row per reference, its outcome, the frames it coadded beside those it could have, and the fields with rows to difference and no reference), `DIR/ref-run-<run>-<field>-<filter>-j<job>.png` (the run being the reference job's own; the reference's coverage map beside its full possible depth, replayed from the `l2files` corners with no stop at `max_frames`) and `DIR/overview-<scope>-<filter>.png` (its scope `run-<id>`, `dataset-<name>` or `dataset-<name>-program-<id>`; the depth of the L2 footprints before the bound, each reference outlined by its outcome). The bound is `--before-mjd`, else the run's `[reference.selection] before_mjd`; `--no-maps` reads no coverage map and `--max-maps N` those of the first N references only (by field, filter and job); `--filter` takes a filter's RAPID or Roman name (`R062` or `F062`).

`python scripts/difference_coverage.py (--run R | --dataset D [--program P]) --out DIR [--filter NAME ...] [--json]` maps where a run, a dataset or a program has difference images, outside the pipeline: `DIR/differences-<scope>-<filter>.png` fills the sky under any difference image (a run's jobs', or a dataset's official ones), outlines in red the L2 frame of each failed difference job whose frame has no difference image in the scope, and outlines each reference's mosaic, solid when bound and dashed when not. `--json` prints each filter's counts: the images, the failed jobs outlined, those whose frame another job differenced (`recovered`) and those that name no `l2files` input and cannot be drawn (`unplaced`).

`python scripts/stream_l2_files.py PROGRAM --source-root s3://<bucket>/<prefix>/` copies a program's guided WFI L2 files from MAST to `<prefix><stem>_cal.asdf`, outside the pipeline and before any run (`--filter`, `--detector`, `--pass`, `--segment`, `--visit`, `--mjdmin` and `--mjdmax` cut the search, `--unguided` keeps unguided exposures, `--dryrun` copies nothing, `--workers N` copies N at a time; each file is one conditional PUT, so nothing under the root is overwritten); it reads the MAST token from `MAST_API_TOKEN`. The loop reads the same prefix as the run's `intake.source_root`, so one shell variable connects them:

```sh
SRC=s3://<bucket>/<prefix>/
python scripts/stream_l2_files.py 1049 --source-root "$SRC"
rapidpipe run create ... --set "intake.source_root=\"$SRC\""
```

A change group refused because a binding it names is no longer open, or because a key it opens already has an open binding, and a job published but refused its automatic binding, exit 1 with the binding named on stderr; a run, job, group or dataset that does not exist, or a file that cannot be read, exits 64.

## Running a stage under a job

`rapidpipe.launch` starts a job's stage once its job row exists (`rapidpipe.foundation.create_job`): `submit` sends `job run --job <id>` to AWS Batch under the job name `<prefix>-<stage>-<job>`. Batch retries under the job definition's retry strategy; nothing here retries. The job definition is the `--job-definition` argument of `job submit` and `loop`; the rest comes from the environment:

- `RAPIDPIPE_BATCH_JOB_QUEUE` -- the Batch job queue name or ARN.
- `RAPIDPIPE_BATCH_JOB_NAME_PREFIX` -- optional, default `rapid`.

### Environment read inside the container

`rapidpipe` reads these directly from the process environment, none committed here:

- `PGHOST`, `PGPORT`, `PGDATABASE` and `RAPID_DB_SECRET_ID` -- where the database is and the name of the secret holding its login, set by the job definition, so a Batch job reads no SSM parameter to find it. A launcher with its own `PGHOST` (a host login) passes each job its own `PGHOST`, `PGPORT` and `PGDATABASE` over the definition's, so a run is on the server and in the database its launcher is connected to: `PGDATABASE=<name> rapidpipe loop ...` runs in another database of the same server, and `PGHOST=<server> rapidpipe loop ...` on another database server of the environment. A `PGHOST` only the launcher can reach (a loopback address or a socket) is not passed, and the job keeps the definition's server.
- `RAPIDPIPE_REFERENCES_BUCKET` and `RAPIDPIPE_MODEL_BUCKET` -- the deployment's bucket holding the reference store (and the kete kernel sets) and the one holding the real/bogus model, set by the job definition and standing for the parameters `[crds_store] bucket_parameter` and `[difference.rubrat] model_bucket_parameter` name. A Batch job without one that its run's settings do not replace exits 64 and never reads the parameter (`rapidpipe.science.references.bucket`).
- `RAPID_PARAMETER_PATH` -- the SSM parameter tree `rapidpipe.db.connection` reads for its `db/server`, `db/port`, `db/name` and `db/secret-id` keys when the `PG*` variables are not set: a person's shell or a devcontainer, not a job. Its first component is also the environment under which every process that is not a job reads the parameters the settings name without a leading `/`: `[kafka]`'s three, `[crds_store] bucket_parameter` and `[difference.rubrat] model_bucket_parameter` (`rapidpipe.products.parameters`). A process that needs its environment and has none exits 64. `PGHOST` does not change that, and a name with a leading `/` is used as written.
- `RAPID_IMAGE_DIGEST` -- the image digest a job's row records (`jobs.image_digest`) when its attempt starts.

## Logging and profiling

Every line `rapidpipe` logs has the shape `<ts>Z <LEVEL> run=<r> attempt=<a> stage=<s> unit=<u> <logger> <message>`, with a UTC, millisecond-precision timestamp. `run`/`attempt`/`stage`/`unit` are `-` where not bound, as for the CLI's own messages.

Per the repository's Unix convention, commands whose stdout carries data log to stderr. Stage logs and the CLI's own library-warning lines go to stderr; stdout carries only data (`print`).

- `RAPIDPIPE_LOG_LEVEL` -- optional: `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`, overriding the default level. The CLI logs `rapidpipe`'s own lines at `INFO` and every other library's at `WARNING` (library warnings that would otherwise reach Python's last-resort handler with no timestamp).

## Documentation

The documentation is on [Read the Docs](https://roman-rapid.readthedocs.io/en/latest/), built from the `rapid_docs` repository.

## Contributing

Contributions are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines. All participants are expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

Before your first push, run `git config core.hooksPath .githooks` to enable the pre-push hook that blocks account identifiers and personal paths from reaching this public repository; the same check runs in CI as a backstop.

## License

This project is licensed under the BSD 3-Clause License. See [LICENSE](LICENSE) for details.

## Acknowledgments

The RAPID project infrastructure team acknowledges NASA support under award 80NSSC24M0020 (program NNH22ZDA001N-ROMAN).
