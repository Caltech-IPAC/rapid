# The Python lock

One lock decides the package versions the pipeline runs with. The fleet's
environment (the `rapid-python` RPM, built in `rapid_systems`) and this
repository's test workflows both take their versions from it.

| File | What it is |
|---|---|
| `../requirements.txt` | what the pipeline's code needs, as floors: the first of the two input lists |
| `fleet-extras.txt` | what the fleet's environment holds beside that, notebook tooling mostly: the second |
| `environment-rapid.yml` | the interpreter: its `python=` line names the Python minor |
| `stasis-stack.txt` | the Roman packages whose pins come from the tracked STASIS delivery |
| `stasis-constraints.txt` | those pins, and the delivery they came from |
| `conda-linux-64-rapid.lock` | the interpreter layer's explicit lock |
| `requirements-pip-rapid.txt` | the pip lock: every package's version, with the sha256 of each of its files |

The last three are written by the relock and never edited by hand.
`.github/actions/locked-python` installs `requirements.txt` under the pip lock
for a test workflow, then runs `scripts/check_locked_versions.py`, which fails
unless every package `requirements.txt` names is installed at its locked
version.

## The relock

`scripts/relock.py`, run by `.github/workflows/relock-python.yml` weekly
(Tuesday 22:00 UTC) or by hand, solves both lists again:

- **The delivery** is the newest STASIS release delivery for Roman whose
  version carries no suffix (no rc). Its pins are taken for the names in
  `stasis-stack.txt` and nothing else: everything else floats to the newest,
  so a security fix is not held back.
- **An override** is a floor above the delivery's pin, or a floor kept to steer
  the solve. Its line ends `# override: <reason> (<who>, <date>)`. On a stack
  name it replaces the delivery's pin; once the pin meets it, the relock
  rewrites the line to the bare name. On any other name it never retires. A
  floor without the mark says what the code needs, and the relock leaves it.
- **A changed lock is a candidate**: a pull request on which `unit-tests` and
  `database-tests` both run. It merges when both pass, and they run again on
  `main`, since `rapid_systems` takes the lock only from a commit of `main`
  they passed on. If one fails, the pull request stays open.

To add a package, or raise a floor above its locked version: push the branch
that changes the list, run the workflow with that branch as `base_ref`, and
merge the pull request it opens into the branch. Until then the branch's own
checks fail, since the lock lacks the package.
