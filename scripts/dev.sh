#!/usr/bin/env bash
# scripts/dev.sh: work on a branch in a container of the team's pipeline image,
# on a RAPID workstation (or any host with podman or docker and AWS access).
#
#   scripts/dev.sh image latest            The newest pipeline tag (<commit40>-<base8>) in the
#                                          registry.
#   scripts/dev.sh image pull [TAG]        Log in to the registry, pull TAG (default: the
#                                          newest), remember it as this checkout's image.
#   scripts/dev.sh image rev [IMAGE]       The commit the image was built from (what a Batch
#                                          job runs) and the branches that hold it, beside
#                                          this checkout's (what shell and run run).
#   scripts/dev.sh sync [REF]              Fetch origin and check this checkout out at REF (a
#                                          branch, tracking origin's; or a commit, detached);
#                                          refuses a dirty working tree. `rapidconnect dev` runs it
#                                          first with the laptop's own commit.
#   scripts/dev.sh db start|stop|reset|status
#                                          A throwaway PostgreSQL 18 with database/schema.sql
#                                          applied, in the pod the containers share. `start`
#                                          keeps one already running (its runs stay); `stop`
#                                          deletes it, data and all; `reset` is both.
#   scripts/dev.sh shell [--target local|deployed] [--image IMAGE]
#                                          An interactive bash session in a container of the
#                                          image: this checkout at /code ahead of the package
#                                          installed in the image (PYTHONPATH), so the
#                                          checkout's code runs on the image's dependencies;
#                                          the work folder at /work, rapidpipe on PATH.
#                                          The target is what the container runs against: the
#                                          throwaway database here (local, the default; started
#                                          if it is not) or the deployed one (deployed).
#   scripts/dev.sh run [--target local|deployed] [--image IMAGE] -- CMD [ARGS...]
#                                          Start the container, run one command, exit, e.g.
#                                          `run -- python -m pytest tests/unit -q` or
#                                          `run --target deployed -- rapidpipe run show 7`.
#
# The work folder is yours, mounted at /work: what you hand the container (L2
# files, a catalog mirror, a change-group file) and what you take out. It is
# RAPID_DEV_WORK, by default rapid-work/ beside this checkout, created on
# first use. Its out/ is the pipeline's outputs root, written by jobs and
# read by `job show`; nothing else belongs there.
#
# The local target (the default) talks to the throwaway database through PG*,
# writes products under the work folder's out/ and points a packet job's
# Kafka send at a closed local port, so nothing reaches the team's topic; the
# deployed target sets
# RAPID_PARAMETER_PATH to the caller's, which must be set, so the container reaches the
# deployed database under the host's instance role (docs/runbook.md, The
# environment), and takes RAPIDPIPE_OUTPUTS_ROOT from the
# caller's environment. A run against the deployed database is a real run:
# use a dataset of your own.
#
# `rapidpipe run create` takes its defaults from what the container is given:
# --who from LOGNAME, your login name here; --revision from
# RAPID_SOURCE_REVISION, which the local target sets to this checkout's
# commit (ending -dirty when the working tree differs) and the deployed
# target leaves as the image's when the checkout is clean at that commit,
# and empties otherwise, so the run names its revision itself.
#
# Nothing here is account-specific: the registry is derived from the caller's
# AWS identity, as the README's Getting started does. The pulled image's
# reference is kept in .rapid-dev/image (git-ignored). RAPID_DEV_WORK,
# RAPID_DEV_REPOSITORY, RAPID_DEV_TAG_PREFIX and RAPID_DEV_POD override the
# work folder, the registry repository, the tag prefix and the pod name. The
# prefix is empty: a pipeline image is tagged <commit40>-<base8>, beside
# images tagged otherwise in the same repository (base-*, the base images),
# so `image latest` takes the newest tag of exactly that form after the prefix.
set -euo pipefail

# Inside a container dev.sh started (it sets RAPID_DEV_TARGET there), none of
# this works: the engine and git are on the workstation.
if [ -n "${RAPID_DEV_TARGET:-}" ] && [ "${1:-}" != "--help" ] && [ "${1:-}" != "-h" ]; then
  echo "dev.sh: this is a dev.sh container (target $RAPID_DEV_TARGET); its commands run on an EC2 or laptop, not in here. Exit the container first." >&2
  exit 1
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STATE="$ROOT/.rapid-dev"
WORK="${RAPID_DEV_WORK:-$(dirname "$ROOT")/rapid-work}"
REGION="${AWS_DEFAULT_REGION:-us-east-1}"
REPO="${RAPID_DEV_REPOSITORY:-rapid-pipeline}"
TAG_PREFIX="${RAPID_DEV_TAG_PREFIX:-}"
POD="${RAPID_DEV_POD:-rapid-dev}"
DB_CONTAINER="$POD-db"
DB_PASSWORD="${RAPID_DEV_DB_PASSWORD:-local}"
PG_IMAGE="${RAPID_DEV_PG_IMAGE:-docker.io/library/postgres:18}"

die() { echo "dev.sh: $*" >&2; exit 1; }

engine() {
  if [ -n "${RAPID_DEV_ENGINE:-}" ]; then echo "$RAPID_DEV_ENGINE"
  elif command -v podman >/dev/null; then echo podman
  elif command -v docker >/dev/null; then echo docker
  else die "neither podman nor docker is on PATH"; fi
}

registry() {
  local account
  account=$(aws sts get-caller-identity --query Account --output text) \
    || die "no AWS identity (on a workstation the instance role; elsewhere run aws sso login)"
  echo "$account.dkr.ecr.$REGION.amazonaws.com"
}

# ---------------------------------------------------------------------------
# image
# ---------------------------------------------------------------------------

image_latest() {
  local tags matches
  # Every tag, newest image first; the first of the pipeline's form wins.
  tags=$(aws ecr describe-images --region "$REGION" --repository-name "$REPO" --filter tagStatus=TAGGED \
    --query "reverse(sort_by(imageDetails, &imagePushedAt))[].imageTags[]" --output text) \
    || die "cannot list $REPO's images"
  # shellcheck disable=SC2086  # split on whitespace: one tag per line
  matches=$(printf '%s\n' $tags | grep -E "^${TAG_PREFIX}[0-9a-f]{40}-[0-9a-f]{8}\$") \
    || die "no $REPO:${TAG_PREFIX}<commit40>-<base8> image in the registry"
  echo "${matches%%$'\n'*}"
}

image_pull() {
  local tag="${1:-}" reg eng image
  [ -n "$tag" ] || tag=$(image_latest)
  reg=$(registry); eng=$(engine)
  aws ecr get-login-password --region "$REGION" | "$eng" login --username AWS --password-stdin "$reg" >&2
  image="$reg/$REPO:$tag"
  "$eng" pull "$image" >&2
  mkdir -p "$STATE"
  echo "$image" > "$STATE/image"
  echo "$image"
}

image_current() {  # the image to use: --image, $RAPID_DEV_IMAGE, or the last pull
  if [ -n "${1:-}" ]; then echo "$1"
  elif [ -n "${RAPID_DEV_IMAGE:-}" ]; then echo "$RAPID_DEV_IMAGE"
  elif [ -f "$STATE/image" ]; then cat "$STATE/image"
  else die "no image: run 'scripts/dev.sh image pull' first, or pass --image"; fi
}

image_rev() {
  local image sha
  image=$(image_current "${1:-}")
  sha=$("$(engine)" image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image") \
    || die "cannot inspect $image (is it pulled?)"
  [ -n "$sha" ] || die "$image carries no revision label"
  echo "image:    $image"
  echo "commit:   $sha  (the package installed in the image: what a Batch job runs)"
  if git -C "$ROOT" cat-file -e "$sha^{commit}" 2>/dev/null; then
    echo "subject:  $(git -C "$ROOT" log -1 --format='%s (%ad)' --date=short "$sha")"
    echo "branches: $(git -C "$ROOT" branch -r --contains "$sha" --format='%(refname:short)' | tr '\n' ' ')"
  else
    echo "branches: (commit not in this checkout; git fetch and retry)"
  fi
  echo "checkout: $(git -C "$ROOT" rev-parse --short HEAD) $(git -C "$ROOT" branch --show-current || true)  (mounted at /code: what shell and run run)"
}

cmd_image() {
  case "${1:-}" in
    latest) image_latest ;;
    pull) image_pull "${2:-}" ;;
    rev) image_rev "${2:-}" ;;
    *) die "usage: image latest | pull [TAG] | rev [IMAGE]" ;;
  esac
}

# ---------------------------------------------------------------------------
# sync: this checkout at a pushed ref
# ---------------------------------------------------------------------------

cmd_sync() {
  local ref="${1:-}" dirty
  [ -n "$ref" ] || die "usage: sync REF   (a branch or a commit on origin)"
  dirty=$(git -C "$ROOT" status --porcelain --untracked-files=no)
  if [ -n "$dirty" ]; then
    echo "$dirty" >&2
    die "the working tree at $ROOT has uncommitted changes (above); commit or stash them before sync"
  fi
  git -C "$ROOT" fetch --quiet --prune origin || die "git fetch origin failed in $ROOT"
  if git -C "$ROOT" show-ref --verify --quiet "refs/remotes/origin/$ref"; then
    git -C "$ROOT" checkout --quiet -B "$ref" "origin/$ref"
    echo "sync: $ROOT at branch $ref ($(git -C "$ROOT" rev-parse --short HEAD)), tracking origin/$ref" >&2
  elif git -C "$ROOT" cat-file -e "$ref^{commit}" 2>/dev/null \
       && git -C "$ROOT" branch -r --contains "$ref" --format='%(refname)' | grep -q .; then
    git -C "$ROOT" checkout --quiet --detach "$ref"
    echo "sync: $ROOT at commit $(git -C "$ROOT" rev-parse --short HEAD), detached" >&2
  else
    die "'$ref' is not on origin: you forgot to push? (git push from the checkout that has it, then retry)"
  fi
}

# ---------------------------------------------------------------------------
# db: a throwaway PostgreSQL in the pod
# ---------------------------------------------------------------------------

# The containers share a network namespace: a podman pod (the fleet), where the
# database is 127.0.0.1, or a docker user network (a laptop), where it is the
# database container's name.
net_ensure() {
  local eng; eng=$(engine)
  if [ "$eng" = podman ]; then
    "$eng" pod exists "$POD" 2>/dev/null || "$eng" pod create --name "$POD" >/dev/null
  else
    "$eng" network inspect "$POD" >/dev/null 2>&1 || "$eng" network create "$POD" >/dev/null
  fi
}

# What puts a container beside the database, which it then reaches at 127.0.0.1, the only
# kind of address the database tests take (tests/support/localdb.py).
net_args() { if [ "$(engine)" = podman ]; then echo "--pod=$POD"; else echo "--network=container:$DB_CONTAINER"; fi; }

db_running() {
  local eng; eng=$(engine)
  # running, not merely existing: a container left stopped (a reboot, an earlier test) is down
  [ -n "$("$eng" ps -q --filter "name=^${DB_CONTAINER}$" 2>/dev/null)" ]
}

db_exists() { "$(engine)" container inspect "$DB_CONTAINER" >/dev/null 2>&1; }

db_start() {
  local eng net; eng=$(engine)
  if [ "$eng" = podman ]; then net="--pod=$POD"; else net="--network=$POD"; fi
  net_ensure
  if db_running; then echo "db: $DB_CONTAINER already running" >&2; return 0; fi
  if db_exists; then                               # stopped: it is throwaway, so a new one replaces it
    echo "db: $DB_CONTAINER was left stopped; removing it and starting a new one" >&2
    "$eng" rm -f "$DB_CONTAINER" >/dev/null
  fi
  "$eng" run -d "$net" --name "$DB_CONTAINER" -e POSTGRES_PASSWORD="$DB_PASSWORD" \
    -e POSTGRES_DB=rapid "$PG_IMAGE" >/dev/null
  until "$eng" exec "$DB_CONTAINER" pg_isready -h 127.0.0.1 -U postgres -d rapid >/dev/null 2>&1; do sleep 1; done
  "$eng" exec -i "$DB_CONTAINER" psql -U postgres -d rapid -X -q -v ON_ERROR_STOP=1 < "$ROOT/database/schema.sql"
  echo "db: $DB_CONTAINER up, schema applied ($(net_args), host 127.0.0.1, port 5432, user postgres, db rapid)" >&2
}

db_stop() {
  local eng; eng=$(engine)
  db_exists && "$eng" rm -f "$DB_CONTAINER" >/dev/null
  # the pod or network goes too, unless another container still uses it
  if [ "$eng" = podman ]; then "$eng" pod rm "$POD" >/dev/null 2>&1 || true
  else "$eng" network rm "$POD" >/dev/null 2>&1 || true; fi
  echo "db: stopped" >&2
}

db_status() {
  if db_running && "$(engine)" exec "$DB_CONTAINER" pg_isready -h 127.0.0.1 -U postgres -d rapid >/dev/null 2>&1; then
    echo "db: up ($(net_args), host 127.0.0.1)"
  else
    echo "db: down"; return 1
  fi
}

cmd_db() {
  case "${1:-}" in
    start) db_start ;;
    stop) db_stop ;;
    reset) db_stop; db_start ;;
    status) db_status ;;
    *) die "usage: db start | stop | reset | status" ;;
  esac
}

# ---------------------------------------------------------------------------
# shell / run
# ---------------------------------------------------------------------------

#: Put rapidpipe and the image's Python environment on PATH inside the
#: container, then hand over to the command. The image names its interpreter
#: only in the entrypoint script (the Containerfile's RAPID_PYTHON), so the
#: environment's bin directory is read from there.
ENTRY='py=$(sed -n "s/^exec \"\(.*\)\" -m rapidpipe.*/\1/p" /usr/local/bin/rapidpipe-entrypoint);
[ -n "$py" ] && export PATH="$(dirname "$py"):$PATH";
ln -sf /usr/local/bin/rapidpipe-entrypoint /usr/local/bin/rapidpipe; cd /code; exec "$@"'

checkout_revision() {  # this checkout's commit, ending -dirty when the working tree differs from it
  local sha
  sha=$(git -C "$ROOT" rev-parse HEAD 2>/dev/null) || return 0
  [ -z "$(git -C "$ROOT" status --porcelain 2>/dev/null)" ] || sha="$sha-dirty"
  echo "$sha"
}

container_args() {  # target -> the engine's run arguments, one per line
  local target="$1" label
  mkdir -p "$WORK/out"
  # LOGNAME: the container's user is root, and `rapidpipe run create` records who by the login name.
  printf '%s\n' --rm -v "$ROOT:/code:Z" -v "$WORK:/work:Z" -w /code \
    -e PYTHONPATH=/code -e RAPIDPIPE_LOG_LEVEL="${RAPIDPIPE_LOG_LEVEL:-INFO}" \
    -e RAPID_DEV_TARGET="$target" -e LOGNAME="$(id -un)"
  case "$target" in
    local)
      db_running || db_start >&2   # keeps a running one and its runs; `db reset` clears it
      printf '%s\n' "$(net_args)" -e PGHOST=127.0.0.1 -e PGPORT=5432 -e PGDATABASE=rapid \
        -e PGUSER=postgres -e PGPASSWORD="$DB_PASSWORD" \
        -e RAPIDPIPE_OUTPUTS_ROOT="${RAPIDPIPE_OUTPUTS_ROOT:-file:///work/out}" \
        -e RAPID_SOURCE_REVISION="$(checkout_revision)" \
        -e AWS_DEFAULT_REGION="$REGION" \
        -e RAPIDPIPE_KAFKA_BOOTSTRAP_SERVERS=127.0.0.1:9 -e RAPIDPIPE_KAFKA_TOPIC=local \
        -e RAPIDPIPE_KAFKA_MAX_REQUEST_BYTES=1048576
      # RAPID_SOURCE_REVISION: every job runs here, on the checkout. The three Kafka values
      # point a packet job's send at a closed port, so it fails, the job still publishes, and
      # nothing reaches the team's topic (without them the job reads the topic from SSM).
      ;;
    deployed)
      [ -n "${RAPIDPIPE_OUTPUTS_ROOT:-}" ] || die "the deployed target: export RAPIDPIPE_OUTPUTS_ROOT (an s3:// scratch prefix) first"
      [ -n "${RAPID_PARAMETER_PATH:-}" ] || die "the deployed target: export RAPID_PARAMETER_PATH (the environment's parameter tree, /<environment>/pipeline) first"
      printf '%s\n' -e RAPID_PARAMETER_PATH="$RAPID_PARAMETER_PATH" \
        -e RAPIDPIPE_OUTPUTS_ROOT="$RAPIDPIPE_OUTPUTS_ROOT" -e AWS_DEFAULT_REGION="$REGION"
      if [ -n "${RAPIDPIPE_EXPIRING_ROOT:-}" ]; then
        printf '%s\n' -e "RAPIDPIPE_EXPIRING_ROOT=$RAPIDPIPE_EXPIRING_ROOT"
      fi
      if [ -n "${RAPIDPIPE_BATCH_JOB_QUEUE:-}" ]; then
        printf '%s\n' -e "RAPIDPIPE_BATCH_JOB_QUEUE=$RAPIDPIPE_BATCH_JOB_QUEUE"
      fi
      # A Batch job runs the image's commit and `loop --local` the checkout's: the image's own
      # RAPID_SOURCE_REVISION stands only when the two are one, else `run create` asks for --revision.
      label=$("$(engine)" image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$IMAGE" 2>/dev/null || true)
      if [ -z "$label" ] || [ "$label" != "$(checkout_revision)" ]; then
        printf '%s\n' -e RAPID_SOURCE_REVISION=
      fi
      ;;
    *) die "unknown target '$target' (local or deployed)" ;;
  esac
  return 0
}

parse_target() {  # sets TARGET, IMAGE, REST from the argument list
  TARGET=local; IMAGE_ARG=""; REST=()
  while [ $# -gt 0 ]; do
    case "$1" in
      --target) TARGET="${2:-}"; [ -n "$TARGET" ] || die "--target needs a value (local or deployed)"; shift 2 ;;
      --target=*) TARGET="${1#--target=}"; shift ;;
      --image) IMAGE_ARG="${2:-}"; [ -n "$IMAGE_ARG" ] || die "--image needs a value"; shift 2 ;;
      --) shift; REST=("$@"); break ;;
      -*) die "unknown option $1" ;;
      *) REST=("$@"); break ;;
    esac
  done
  case "$TARGET" in local|deployed) ;; *) die "unknown target '$TARGET' (local or deployed)" ;; esac
  IMAGE=$(image_current "$IMAGE_ARG")
}

load_args() {  # ARGS <- container_args TARGET; a refusal there ends the script
  local text
  text=$(container_args "$TARGET") || { echo "dev.sh: not starting the container (above)" >&2; exit 1; }
  ARGS=()
  while IFS= read -r line; do ARGS+=("$line"); done <<< "$text"
}

cmd_shell() {
  parse_target "$@"
  load_args
  echo "dev.sh: target $TARGET, $IMAGE, checkout at /code, $WORK at /work" >&2
  exec "$(engine)" run -it "${ARGS[@]}" --entrypoint /bin/sh "$IMAGE" -c "$ENTRY" sh /bin/bash
}

cmd_run() {
  parse_target "$@"
  [ ${#REST[@]} -gt 0 ] || die "usage: run [--target local|deployed] [--image IMAGE] -- CMD [ARGS...]"
  load_args
  exec "$(engine)" run "${ARGS[@]}" --entrypoint /bin/sh "$IMAGE" -c "$ENTRY" sh "${REST[@]}"
}

# ---------------------------------------------------------------------------

case "${1:-}" in
  image) shift; cmd_image "$@" ;;
  sync) shift; cmd_sync "$@" ;;
  db) shift; cmd_db "$@" ;;
  shell) shift; cmd_shell "$@" ;;
  run) shift; cmd_run "$@" ;;
  -h|--help|help|"") sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//' ;;
  *) die "unknown command '$1' (image, sync, db, shell, run; --help)" ;;
esac
