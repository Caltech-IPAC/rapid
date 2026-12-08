# Containers

`rapid-pipeline/` holds the recipe for the pipeline application image:
`Containerfile`, `build.sh` and the two gates a build must pass:
`import-gate.py`, run inside the build, and `consumer-gate.py`, which
`build.sh` runs on the built image.

## The consumer gate

A library can import cleanly and still contact an outside host when it is
used, so `build.sh` runs the image's real consumers (the solar-system
match on kete, one real/bogus inference, the flight header's time
conversion) with no network, each under the build host's `strace`, and
fails the build on any connection, addressed send or name lookup to a host
outside the loopback, by any thread or child process. It also requires the
match with a kernel file withheld to end as not run, and its own trace to
catch a deliberate attempt, so a gate that sees nothing fails. A failed
gate removes the image's tag and `build.sh` exits 1. The kernel set and the
model are read first, with the network, from the stores the shipped
settings name, so the build needs credentials that read them and `strace`
on its host. `consumer-gate.py`'s header describes each case.

Only a build with `--install-requirements` (CI's stand-in base, which has
no kernel set, model or credentials) skips it.

## Building locally

```
containers/rapid-pipeline/build.sh <git-ref> --base <base-image-ref>
```

`<git-ref>` is any branch, tag or commit SHA (or `HEAD`); the build fails
on a dirty working tree unless `--allow-dirty` is passed. Run
`containers/rapid-pipeline/build.sh --help` for the full option list.

## What the base must provide

`--base` names a UBI10-compatible image carrying the `rapid-pipeline` RPM
group's C tools and the `rapid-python` RPM's locked conda environment
under `/opt/rapid`, already satisfying `requirements.txt`. This recipe
never names a registry, account or digest -- the caller always supplies
the full base image reference.

## Where publishing lives

Resolving which base image to build against, publishing the built image
and recording its digest are `rapid_systems`' job, not this repository's
(specification, "Repositories"). `.github/workflows/container.yml` proves
this recipe's mechanics on CI against a public stand-in base; it does not
publish anything.
