#!/usr/bin/env bash
#
# verify-doc-paths.sh — assert that every repository path named in the docs site
# still exists.
#
# scripts/ci/validate-links.sh resolves Markdown *links*. It cannot see the far more
# common failure in this repository's prose: a backticked path in running text
# ("configured in `opentofu/aws/eks/configure/locals.tf`") that silently stops being
# true after a refactor. This closes that gap, and is what makes the design's
# "verify-on-migrate" rule mechanical rather than a promise.
#
# Only strings that look like repository paths are checked: they contain a `/`
# and start with a known top-level directory. Everything else in backticks —
# commands, field names, prose — is ignored.
#
# NOTE: this walks `git ls-files`, so it only sees TRACKED files. Run it after
# `git add`, or a brand-new page passes without ever being checked.
#
# Usage:
#   ./scripts/ci/verify-doc-paths.sh          # fail on the first missing path
#   ./scripts/ci/verify-doc-paths.sh --list   # print every missing path, exit 0

set -euo pipefail
cd "$(dirname "$0")/../.."

MODE="${1:-check}"

mapfile -t MISSING < <(python3 - <<'PY'
import os, re, subprocess

TOP = ('apps/', 'clusters/', 'container-images/', 'crds/', 'docs/', 'flux/',
       'infrastructure/', 'namespaces/', 'observability/', 'opentofu/',
       'scripts/', 'security/', 'tooling/', 'website/', '.github/', '.claude/')

files = subprocess.run(['git', 'ls-files', 'website/content/*.md'],
                       capture_output=True, text=True).stdout.split()
# Agent sandboxes sparse-exclude `.agents/skills/` (skip-worktree `S` bit), leaving
# `.claude/skills -> ../.agents/skills` dangling. Normal checkouts and CI check everything.
sparse_skills = any(
    line.startswith('S ')
    for line in subprocess.run(['git', 'ls-files', '-v', '.agents/skills'],
                               capture_output=True, text=True).stdout.splitlines()
)
# Backticked spans only. Prose mentions without backticks are not claims about
# the tree; treating them as such produces noise nobody acts on.
span = re.compile(r'`([^`\n]+)`')

for f in files:
    with open(f, encoding='utf-8') as fh:
        for n, line in enumerate(fh, 1):
            for raw in span.findall(line):
                # Strip a trailing line-range suffix such as ":123-145".
                p = re.sub(r':\d+(-\d+)?$', '', raw.strip())
                if not p.startswith(TOP):
                    continue
                # A glob or a placeholder is not a claim about a concrete file.
                # But it IS a claim about its own parent: `foo/bar/{a,b}/` asserts
                # that `foo/bar/` exists. Skipping the whole string let a path
                # survive a directory that had been deleted out from under it, so
                # check the fixed prefix before the first wildcard instead.
                if any(c in p for c in '*?<>${}'):
                    head = re.split(r'[*?<>${}]', p, maxsplit=1)[0]
                    head = head.rsplit('/', 1)[0]
                    # head has no trailing slash after the rsplit, so compare
                    # against TOP with one appended — otherwise a wildcard sitting
                    # directly under a top-level dir ('docs/*' -> head 'docs')
                    # never matches TOP and the check silently no-ops.
                    if (head + '/').startswith(TOP) and not os.path.exists(head):
                        print(f'{f}:{n}\t{head}/... (parent of a glob)')
                    continue
                if sparse_skills and (
                    p.rstrip('/') in ('.agents/skills', '.claude/skills')
                    or p.startswith(('.agents/skills/', '.claude/skills/'))
                ):
                    continue
                if not os.path.exists(p):
                    print(f'{f}:{n}\t{p}')
PY
)

if [ "$MODE" = "--list" ]; then
    printf '%s\n' "${MISSING[@]}"
    exit 0
fi

if [ ${#MISSING[@]} -gt 0 ] && [ -n "${MISSING[0]}" ]; then
    echo "==> Documentation names paths that do not exist:"
    printf '    %s\n' "${MISSING[@]}"
    echo
    echo "Fix the path, or drop the reference. Do not add an allowlist."
    exit 1
fi

echo "==> Every repository path named in the docs site exists."
