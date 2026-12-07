#!/usr/bin/env bash
# Fast diff-scoped pre-commit runner for .github/agent-checks.yaml.
#
# Full `pre-commit run --all-files` scans 1,470 files through gVisor VFS and takes ~2–3 min per
# invocation. CI's `Pre-commit checks 🛃` job always runs `--all-files`; in the sandbox we only
# scan files changed against the base branch (plus staged/untracked), falling back to `--all-files`
# when `.pre-commit-config.yaml` or `.secrets.baseline` itself changes or no base ref exists.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

skip="terraform_fmt,terraform_validate,terraform_tflint"
# Agent sandboxes sparse-exclude `.agents/skills/` (skip-worktree `S` bit), leaving
# `.claude/skills -> ../.agents/skills` dangling on disk. CI checks symlinks strictly.
if git ls-files -v .agents/skills | grep -q '^S '; then
  skip="${skip},check-symlinks"
fi

# pre-commit is a zipapp that unpacks its python under $HOME/.cache and execs it: the sandbox's
# HOME is a noexec tmpfs, so redirect HOME to the executable toolchain cache parent ONLY when
# $HOME cannot execute a probe script (never on a normal developer machine).
if [ -n "${XDG_CACHE_HOME:-}" ]; then
  probe="$(mktemp "$HOME/.agent-pre-commit-probe.XXXXXX" 2>/dev/null || true)"
  if [ -n "$probe" ]; then
    printf '#!/bin/sh\n' >"$probe"
    chmod +x "$probe"
    if ! "$probe" 2>/dev/null; then
      export HOME
      HOME="$(dirname "$XDG_CACHE_HOME")"
    fi
    rm -f "$probe"
  fi
fi
export SKIP="$skip"

base=""
for ref in origin/HEAD origin/main main; do
  if base="$(git merge-base "$ref" HEAD 2>/dev/null)"; then
    break
  fi
done

if [ -z "$base" ]; then
  exec pre-commit run --all-files --show-diff-on-failure
fi

mapfile -t changed < <(
  {
    git diff --name-only --diff-filter=ACMR "$base" HEAD
    git diff --name-only --diff-filter=ACMR
    git diff --cached --name-only --diff-filter=ACMR
    git ls-files --others --exclude-standard
  } | sort -u
)

for f in "${changed[@]}"; do
  case "$f" in
    .pre-commit-config.yaml|.secrets.baseline)
      exec pre-commit run --all-files --show-diff-on-failure
      ;;
  esac
done

files=()
for f in "${changed[@]}"; do
  [ -e "$f" ] && files+=("$f")
done

if [ "${#files[@]}" -eq 0 ]; then
  echo "agent-pre-commit: no changed files to check"
  exit 0
fi

exec pre-commit run --show-diff-on-failure --files "${files[@]}"
