---
name: cnref-docs-check
description: Validate cloud-native-ref documentation changes (links, backticked repo paths, and config-vs-doc claims) before opening or approving a PR.
metadata:
  maku-roles: "implementer reviewer"
---

# Cloud Native Reference documentation checks

Run these repository validators whenever a change touches `docs/` or `website/content/`:

1. **Relative Markdown links**
   ```bash
   ./scripts/ci/validate-links.sh
   ```
2. **Backticked repository paths** (every backticked path in `website/content/` must exist)
   ```bash
   ./scripts/ci/verify-doc-paths.sh
   ```
3. **Config-vs-doc agreement** (versions, flags, and cluster topology match config)
   ```bash
   ./scripts/ci/validate-doc-claims.sh
   ```

## Review checklist

- Lead with the conclusion; prefer tables and concrete commands over prose paragraphs.
- Say a fact once, on the page that owns it, and link to it instead of duplicating it.
- Keep comments focused on *why* (constraints, workarounds, deviations), never *how*.
- Cite exact exit codes or check counts from the validators above before approving or finishing.
