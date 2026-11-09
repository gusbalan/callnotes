#!/usr/bin/env bash
# Publica uma pasta de relatório no branch "me-ci-report" (ci/<destino>), sem segredos.
# Uso: publish_report.sh <pasta-origem> <destino>
set -u
SRC="$1"; DEST="$2"
REPO_URL="https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git"
WORK="$(mktemp -d)"
for attempt in 1 2 3 4; do
  rm -rf "$WORK/rep"
  if git clone -q --depth 1 --branch me-ci-report "$REPO_URL" "$WORK/rep" 2>/dev/null; then :; else
    mkdir -p "$WORK/rep" && (cd "$WORK/rep" && git init -q && git checkout -q -b me-ci-report && git remote add origin "$REPO_URL")
  fi
  mkdir -p "$WORK/rep/ci/$DEST" && rm -rf "$WORK/rep/ci/$DEST"/* && cp -r "$SRC"/. "$WORK/rep/ci/$DEST/" 2>/dev/null
  cd "$WORK/rep"
  git config user.name "callnotes-ci"; git config user.email "callnotes-ci@users.noreply.github.com"
  git add -A ci && git commit -q -m "Relatório $DEST ${GITHUB_RUN_ID}" || { echo "nada a publicar"; exit 0; }
  git push -q origin me-ci-report && { echo "relatório publicado em me-ci-report/ci/$DEST"; exit 0; }
  cd - > /dev/null; sleep $((attempt * 5))
done
echo "::warning::não consegui publicar o relatório"
