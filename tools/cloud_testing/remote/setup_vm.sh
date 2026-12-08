#!/usr/bin/env bash
# One-time (idempotent) provisioning of the Baseball browser-test VM. Run as root: sudo bash setup_vm.sh
# Adapted from Music QA's mpc-cloud-testing/remote/setup_vm.sh (same layout under /srv/bb, user bbjob).
# Installs: system libraries, Python 3.12 (uv; Streamlit Cloud runs 3.12), the Baseball package set,
# Playwright Chromium + its OS deps, an unprivileged job user, the job runner and the idle-shutdown timer.
# Nothing here needs a secret.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
STAGE=/tmp/bb-stage            # uploaded by bb_admin.py provision
ROOT=/srv/bb

apt-get update -y
apt-get install -y --no-install-recommends \
  ca-certificates curl git jq unzip xz-utils build-essential pkg-config \
  fonts-dejavu-core fonts-noto-color-emoji fonts-liberation procps psmisc coreutils

if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
fi

id bbjob >/dev/null 2>&1 || useradd --create-home --shell /bin/bash bbjob
mkdir -p "$ROOT"/{bin,jobs,venvs,slots,ports,inbox,state,cache}
install -m 0755 "$STAGE"/run_job.sh "$ROOT"/bin/run_job.sh
install -m 0755 "$STAGE"/idle_check.sh "$ROOT"/bin/idle_check.sh
install -m 0755 "$STAGE"/cleanup.sh "$ROOT"/bin/cleanup.sh
install -m 0644 "$STAGE"/requirements.lock "$ROOT"/requirements.lock
chown -R bbjob:bbjob "$ROOT"/jobs "$ROOT"/venvs "$ROOT"/slots "$ROOT"/ports "$ROOT"/state
# Uploads land here from the SSH user. Sticky + not listable: QA secret bundles are moved out of it
# (chmod 600, owned by the job) before a job starts; jobs themselves cannot see the inbox at all.
chmod 1733 "$ROOT"/inbox

VENV="$ROOT"/venvs/py312
if [ ! -x "$VENV/bin/python" ] || ! cmp -s "$ROOT"/requirements.lock "$VENV"/.lock; then
  sudo -u bbjob -H bash -lc "
    set -euo pipefail
    cd $ROOT/venvs
    export UV_PYTHON_INSTALL_DIR=$ROOT/venvs/pythons UV_CACHE_DIR=$ROOT/venvs/uv-cache
    uv python install 3.12
    uv venv --python 3.12 --allow-existing $VENV
    uv pip install --python $VENV/bin/python -r $ROOT/requirements.lock
    uv pip freeze --python $VENV/bin/python > $VENV/freeze.txt
    PLAYWRIGHT_BROWSERS_PATH=$ROOT/venvs/ms-playwright $VENV/bin/python -m playwright install chromium
  "
  cp "$ROOT"/requirements.lock "$VENV"/.lock
fi
(cd "$ROOT" && PLAYWRIGHT_BROWSERS_PATH="$ROOT"/venvs/ms-playwright "$VENV"/bin/python -m playwright install-deps chromium)

install -m 0644 "$STAGE"/bb-idle.service /etc/systemd/system/bb-idle.service
install -m 0644 "$STAGE"/bb-idle.timer /etc/systemd/system/bb-idle.timer
install -m 0644 "$STAGE"/bb-cleanup.service /etc/systemd/system/bb-cleanup.service
install -m 0644 "$STAGE"/bb-cleanup.timer /etc/systemd/system/bb-cleanup.timer
systemctl daemon-reload
systemctl enable --now bb-idle.timer bb-cleanup.timer
date -u +%FT%TZ > "$ROOT"/state/last_activity
echo "PROVISIONED $(date -u +%FT%TZ) python=$($VENV/bin/python --version) playwright=$($VENV/bin/python -m playwright --version) streamlit=$($VENV/bin/python -c 'import streamlit;print(streamlit.__version__)')"
