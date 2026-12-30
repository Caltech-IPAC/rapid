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

The last three are written by a relock and never edited by hand.
`.github/actions/locked-python` installs `requirements.txt` under the pip lock
for a test workflow, then runs `scripts/check_locked_versions.py`, which fails
unless every package `requirements.txt` names is installed at its locked
version.
