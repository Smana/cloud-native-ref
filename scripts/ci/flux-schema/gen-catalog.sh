#!/usr/bin/env bash
# Build the local JSON-Schema catalog consumed by `flux schema validate`.
#
# Sources (SPEC-007 FR-002):
#   1. The repo's own Crossplane XRDs  -> cloud.ogenki.io/*
#   2. Envoy AI Gateway CRDs           -> aigateway.envoyproxy.io/*
#      (absent from the hosted ecosystem catalog)
#   3. Karpenter CRDs                  -> karpenter.k8s.aws/*, karpenter.sh/*
#      (PRESENT in the hosted ecosystem catalog but STALE: it pins an older
#      provider release that predates fields we use — e.g. EC2NodeClass
#      amiSelectorTerms[].ssmParameter, required for the Bottlerocket NVIDIA
#      variant. Generating them here from the same OCI pin Flux installs makes
#      the local catalog win over the stale ecosystem entry, matching the
#      deployed CRD exactly.)
#   4. GKE ComputeClass CRD            -> cloud.google.com/v1 ComputeClass
#      (VENDORED rather than rendered: unlike the three above, GKE installs this
#      CRD itself and publishes no chart to render it from.)
#   5. agent-sandbox CRDs              -> agents.x-k8s.io/*
#      (the chart and its CRDs exist only in the git repository, SP1 S2)
#   6. Room CRD -> maku.ogenki.io/* (vendored, SP2; agents.ogenki.io/* before maku v0.31.0)
#      Factory, Repository, MergePolicy, Routine -> maku.ogenki.io/v1alpha1 (vendored from maku v0.53.1
#      under vendored-crds/; the Task CRD is not vendored)
#   7. agentgateway CRDs               -> agentgateway.dev/*
#      (PRESENT in the hosted ecosystem catalog, but that tracks upstream daily,
#      not our pin, and v1alpha1 breaks on every minor: the local copy must win)
#
# The catalog is generated, never committed, so it cannot drift from the XRDs.
#
# Built into a scratch directory and only swapped onto ${SCHEMA_DIR} once
# verified complete: `flux schema extract crd` exits 0 and writes 0 files
# when given an input with no CRDs in it (verified against flux 2.9.2), so
# a chart that stops shipping CRDs in its rendered output (or a helm
# template call missing --include-crds) would otherwise silently drop a
# whole schema group while the build still reports success. A failed or
# incomplete run must never leave a half-built (or emptied) catalog on
# disk for `flux schema validate` to trust (SPEC-007 review I1/I2).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$REPO_ROOT"

# Resolves FLUX_BIN / HELM_BIN / KUSTOMIZE_BIN and hard-fails on a
# too-old flux client or a missing schema plugin, instead of silently
# picking up whatever stale binary happens to be first on PATH.
# shellcheck source=./preflight.sh
source "${REPO_ROOT}/scripts/ci/flux-schema/preflight.sh"

SCHEMA_DIR="${SCHEMA_DIR:-.schemas}"

# An exactly pinned OCI chart, from the cache render-bundle.py shares (same dir, same key), so a
# cached run sends no request to a registry that rations anonymous pulls per runner IP (#2356).
# Prints the chart to hand to `helm template`: the cached .tgz, or the URL for a range pin.
OCI_CHART_CACHE="${HELM_CACHE_HOME:-${HOME}/.cache/helm}/oci-charts"
oci_chart() {
  local url="$1" version="$2" tgz dest delay err
  if ! [[ "${version}" =~ ^v?[0-9]+\.[0-9]+\.[0-9]+([-+][0-9A-Za-z.+-]+)?$ ]]; then
    echo "${url}"
    return
  fi
  tgz="${OCI_CHART_CACHE}/$(printf '%s' "${url#oci://}@${version}" | tr -c 'A-Za-z0-9._-' '_').tgz"
  if [[ ! -f "${tgz}" ]]; then
    mkdir -p "${OCI_CHART_CACHE}"
    dest="$(mktemp -d)"
    for delay in 20 60 0; do
      if err="$("${HELM_BIN}" pull "${url}" --version "${version}" --destination "${dest}" 2>&1)"; then
        mv "${dest}"/*.tgz "${tgz}"
        break
      fi
      if [[ "${delay}" -eq 0 || "${err}" != *429* && "${err}" != *toomanyrequests* ]]; then
        echo "${err}" >&2
        rm -rf "${dest}"
        return 1
      fi
      sleep "${delay}"
    done
    rm -rf "${dest}"
  fi
  echo "${tgz}"
}

# Single source of truth: the same OCIRepository pin Flux uses to install the
# CRDs on the cluster. Renovate bumps that file; this script follows it.
# Portable (no GNU-only `grep -oP`): sed -E is extended-regex on both GNU
# and BSD/macOS sed. The trailing `|| true` matters: under `set -e` +
# `pipefail`, a failing sed/grep would otherwise abort the script *before*
# the "could not read the version" guard below ever runs.
if [[ -f "flux/sources/ocirepo-envoy-ai-gateway-crds.yaml" ]]; then
  AI_GATEWAY_SOURCE="flux/sources/ocirepo-envoy-ai-gateway-crds.yaml"
  # BOTH the chart URL and its version come from the OCIRepository Flux uses to
  # install these CRDs, so the catalog can never drift from what is applied
  # (the URL was previously hardcoded and would silently diverge on a registry
  # move). The tag regex accepts an optional leading `v` (v1.2.3 is a valid tag).
  AI_GATEWAY_CHART="$(sed -nE 's#^[[:space:]]*url:[[:space:]]*"?(oci://[^"[:space:]]+)"?[[:space:]]*$#\1#p' "${AI_GATEWAY_SOURCE}" | head -n1 || true)"
  AI_GATEWAY_VERSION="$(sed -nE 's/^[[:space:]]*tag:[[:space:]]*"?(v?[0-9][^"[:space:]]*)"?[[:space:]]*$/\1/p' "${AI_GATEWAY_SOURCE}" | head -n1 || true)"

  if [[ -z "${AI_GATEWAY_CHART}" ]]; then
    echo "error: could not read the AI Gateway CRD chart url from ${AI_GATEWAY_SOURCE}" >&2
    exit 1
  fi
  if [[ -z "${AI_GATEWAY_VERSION}" ]]; then
    echo "error: could not read the AI Gateway CRD chart version from ${AI_GATEWAY_SOURCE}" >&2
    exit 1
  fi
fi

# Same single-source-of-truth approach for Karpenter: chart URL + version come
# from the OCIRepository Flux installs. NOTE the version key differs from the AI
# Gateway source — Karpenter's OCIRepository pins `ref.semver:`, not `ref.tag:`
# — so this regex reads `semver:` (a bare version or a range like ">=1.0.0"; the
# leading token is enough for `helm template --version`).
KARPENTER_SOURCE="flux/sources/ocirepo-karpenter.yaml"
KARPENTER_CHART="$(sed -nE 's#^[[:space:]]*url:[[:space:]]*"?(oci://[^"[:space:]]+)"?[[:space:]]*$#\1#p' "${KARPENTER_SOURCE}" | head -n1 || true)"
KARPENTER_VERSION="$(sed -nE 's/^[[:space:]]*semver:[[:space:]]*"?(v?[0-9][^"[:space:]]*)"?[[:space:]]*$/\1/p' "${KARPENTER_SOURCE}" | head -n1 || true)"

if [[ -z "${KARPENTER_CHART}" ]]; then
  echo "error: could not read the Karpenter chart url from ${KARPENTER_SOURCE}" >&2
  exit 1
fi
if [[ -z "${KARPENTER_VERSION}" ]]; then
  echo "error: could not read the Karpenter chart version from ${KARPENTER_SOURCE}" >&2
  exit 1
fi

# Same single-source-of-truth approach for the platform's own APIs. The XRDs
# left this repo in the Configuration extraction, so the version comes from the
# Configuration package Flux installs: a claim is validated against the schemas
# the cluster actually serves, and bumping the package bumps the catalog with it.
# The tag is read from the `package:` image reference, which is v-prefixed and
# identical to the git tag the release was cut from.
XPKG_SOURCE="infrastructure/base/crossplane/configuration-aws/configuration-packages.yaml"
XPKG_VERSION="$(sed -nE 's#^[[:space:]]*package:[[:space:]]*"?[^":[:space:]]+:(v?[0-9][^"[:space:]]*)"?[[:space:]]*$#\1#p' "${XPKG_SOURCE}" | head -n1 || true)"

if [[ -z "${XPKG_VERSION}" ]]; then
  echo "error: could not read the crossplane-configuration package version from ${XPKG_SOURCE}" >&2
  exit 1
fi

# Barman Cloud CNPG-I plugin: the ObjectStore CRD (barmancloud.cnpg.io/v1) is
# absent from the hosted ecosystem catalog and the plugin ships no Helm chart,
# so extract it straight from the GitRepository Flux installs from. URL + tag
# come from that same source file (single source of truth — Renovate bumps the
# tag, this follows it). The URL is https (git), not oci, hence a distinct regex.
BARMAN_PLUGIN_SOURCE="flux/sources/gitrepo-barman-cloud-plugin.yaml"
BARMAN_PLUGIN_URL="$(sed -nE 's#^[[:space:]]*url:[[:space:]]*"?(https?://[^"[:space:]]+)"?[[:space:]]*$#\1#p' "${BARMAN_PLUGIN_SOURCE}" | head -n1 || true)"
BARMAN_PLUGIN_VERSION="$(sed -nE 's/^[[:space:]]*tag:[[:space:]]*"?(v?[0-9][^"[:space:]]*)"?[[:space:]]*$/\1/p' "${BARMAN_PLUGIN_SOURCE}" | head -n1 || true)"

if [[ -z "${BARMAN_PLUGIN_URL}" ]]; then
  echo "error: could not read the barman-cloud plugin git url from ${BARMAN_PLUGIN_SOURCE}" >&2
  exit 1
fi
if [[ -z "${BARMAN_PLUGIN_VERSION}" ]]; then
  echo "error: could not read the barman-cloud plugin tag from ${BARMAN_PLUGIN_SOURCE}" >&2
  exit 1
fi

# agent-sandbox ships its Helm chart (and CRDs) only in the git repository, in
# no registry (SP1 S2) — same single-source-of-truth approach as Barman above.
AGENT_SANDBOX_SOURCE="flux/sources/gitrepo-agent-sandbox.yaml"
AGENT_SANDBOX_URL="$(sed -nE 's#^[[:space:]]*url:[[:space:]]*"?(https?://[^"[:space:]]+)"?[[:space:]]*$#\1#p' "${AGENT_SANDBOX_SOURCE}" | head -n1 || true)"
AGENT_SANDBOX_VERSION="$(sed -nE 's/^[[:space:]]*tag:[[:space:]]*"?(v?[0-9][^"[:space:]]*)"?[[:space:]]*$/\1/p' "${AGENT_SANDBOX_SOURCE}" | head -n1 || true)"
if [[ -z "${AGENT_SANDBOX_URL}" || -z "${AGENT_SANDBOX_VERSION}" ]]; then
  echo "error: could not read the agent-sandbox git url or tag from ${AGENT_SANDBOX_SOURCE}" >&2
  exit 1
fi

# Same single-source-of-truth approach for agentgateway: the first document is the
# CRD chart's OCIRepository (url ends in -crds), read like the AI Gateway's above.
AGW_SOURCE="infrastructure/base/agentgateway/ocirepositories.yaml"
AGW_CHART="$(sed -nE 's#^[[:space:]]*url:[[:space:]]*"?(oci://[^"[:space:]]+-crds)"?[[:space:]]*$#\1#p' "${AGW_SOURCE}" | head -n1 || true)"
AGW_VERSION="$(sed -nE 's/^[[:space:]]*tag:[[:space:]]*"?(v?[0-9][^"[:space:]]*)"?[[:space:]]*$/\1/p' "${AGW_SOURCE}" | head -n1 || true)"
if [[ -z "${AGW_CHART}" || -z "${AGW_VERSION}" ]]; then
  echo "error: could not read the agentgateway CRD chart url or tag from ${AGW_SOURCE}" >&2
  exit 1
fi

tmp="$(mktemp -d)"
trap 'rm -rf "${tmp}"' EXIT

build_dir="${tmp}/schemas"
mkdir -p "${build_dir}"

# The cloud.ogenki.io schemas have exactly one requirement: a multi-doc YAML of
# CustomResourceDefinitions for `flux schema extract crd` to read. Today that is
# produced locally from the XRDs in this repo. Once the XRDs move to
# github.com/Smana/crossplane-configuration, the same file arrives as a release
# asset pinned to the installed Configuration version, and only XRD_CRDS_FILE
# changes — the extract step below is already file-based and does not care.
#
# Verified equivalent (2026-08-19): `flux schema extract crd` over a standalone
# xrd-crds.yaml produced schemas byte-identical to the local-glob path for all 5
# APIs (`diff -r` clean), so the cutover cannot silently alter validation.
#
# Keep this a single seam. If the fetch ever grows conditional logic, the catalog
# can drift from the Configuration package that is actually installed — the exact
# failure the AI Gateway / Karpenter pins above are written to prevent.
if [[ -n "${XRD_CRDS_FILE:-}" ]]; then
  echo "==> Using pre-built Crossplane XRD CRDs from ${XRD_CRDS_FILE}"
  if [[ ! -s "${XRD_CRDS_FILE}" ]]; then
    echo "error: XRD_CRDS_FILE is set but '${XRD_CRDS_FILE}' is missing or empty" >&2
    exit 1
  fi
  cp "${XRD_CRDS_FILE}" "${tmp}/xrd-crds.yaml"
else
  echo "==> Fetching Crossplane XRD CRDs from crossplane-configuration ${XPKG_VERSION}"
  # The release asset is produced by `make crds` in that repo, using the SAME
  # converter that used to run here — so the schemas cannot diverge from the
  # XRDs the installed package actually serves.
  curl -fsSL --retry 3 --retry-delay 2 \
    "https://github.com/Smana/crossplane-configuration/releases/download/${XPKG_VERSION}/xrd-crds.yaml" \
    -o "${tmp}/xrd-crds.yaml"
fi

# Guard the count either way: `flux schema extract crd` exits 0 on an input with
# no CRDs (see the header note), so an empty or truncated artifact would drop the
# whole cloud.ogenki.io group while the build still reported success — and every
# claim in the repo would then fail against `skipMissingSchemas: false`.
xrd_crd_count="$(grep -c '^kind: CustomResourceDefinition' "${tmp}/xrd-crds.yaml" || true)"
if [[ "${xrd_crd_count}" -lt 1 ]]; then
  echo "error: no CustomResourceDefinitions in ${tmp}/xrd-crds.yaml (got ${xrd_crd_count})" >&2
  exit 1
fi
echo "    ${xrd_crd_count} cloud.ogenki.io CRD(s)"

if [[ -f "flux/sources/ocirepo-envoy-ai-gateway-crds.yaml" ]]; then
  echo "==> Rendering Envoy AI Gateway CRDs (chart ${AI_GATEWAY_VERSION})"
  # --include-crds: Helm skips a chart's crds/ directory by default. Without
  # this flag a chart that packages its CRDs there (rather than as regular
  # templates) renders zero CRDs, and helm still exits 0.
  chart="$(oci_chart "${AI_GATEWAY_CHART}" "${AI_GATEWAY_VERSION}")"
  "${HELM_BIN}" template aigw-crds "${chart}" --version "${AI_GATEWAY_VERSION}" --include-crds \
    > "${tmp}/aigateway-crds.yaml"
fi

echo "==> Rendering Karpenter CRDs (chart ${KARPENTER_VERSION})"
# The pinned OCIRepository is the FULL karpenter chart (controller + CRDs), not
# a dedicated CRD chart, so `helm template` also renders the controller
# templates — and the Deployment template hard-fails without settings.clusterName
# ("Chart cannot be installed without a valid settings.clusterName!"). The value
# is render-only: `flux schema extract crd` below picks out ONLY the CRDs, so
# this throwaway name never reaches the catalog.
chart="$(oci_chart "${KARPENTER_CHART}" "${KARPENTER_VERSION}")"
"${HELM_BIN}" template karpenter "${chart}" --version "${KARPENTER_VERSION}" --include-crds \
  --set settings.clusterName=catalog \
  > "${tmp}/karpenter-crds.yaml"

echo "==> Rendering agentgateway CRDs (chart ${AGW_VERSION})"
chart="$(oci_chart "${AGW_CHART}" "${AGW_VERSION}")"
"${HELM_BIN}" template agw-crds "${chart}" --version "${AGW_VERSION}" --include-crds \
  > "${tmp}/agentgateway-crds.yaml"

echo "==> Fetching Barman Cloud plugin ObjectStore CRD (git ${BARMAN_PLUGIN_VERSION})"
# The plugin ships no Helm chart (only manifest/Kustomize install), so its CRD
# comes from a shallow clone of the pinned Git tag Flux installs from - not a
# helm render. config/crd/bases is the same path the crds-barman-cloud-plugin
# Kustomization applies (single source of truth for what lands on the cluster).
git clone --quiet --depth 1 --branch "${BARMAN_PLUGIN_VERSION}" "${BARMAN_PLUGIN_URL}" "${tmp}/barman-plugin"
cat "${tmp}/barman-plugin/config/crd/bases"/*.yaml > "${tmp}/barman-crds.yaml"

echo "==> Fetching agent-sandbox CRDs (git ${AGENT_SANDBOX_VERSION})"
git clone --quiet --depth 1 --branch "${AGENT_SANDBOX_VERSION}" "${AGENT_SANDBOX_URL}" "${tmp}/agent-sandbox"
cat "${tmp}/agent-sandbox/helm/crds"/*.yaml > "${tmp}/agent-sandbox-crds.yaml"

echo "==> Extracting JSON Schemas into ${build_dir}/"
"${FLUX_BIN}" schema extract crd "${tmp}/xrd-crds.yaml" -d "${build_dir}"
if [[ -f "flux/sources/ocirepo-envoy-ai-gateway-crds.yaml" ]]; then
  "${FLUX_BIN}" schema extract crd "${tmp}/aigateway-crds.yaml" -d "${build_dir}"
fi
"${FLUX_BIN}" schema extract crd "${tmp}/karpenter-crds.yaml" -d "${build_dir}"
"${FLUX_BIN}" schema extract crd "${tmp}/barman-crds.yaml" -d "${build_dir}"
"${FLUX_BIN}" schema extract crd "${tmp}/agentgateway-crds.yaml" -d "${build_dir}"
"${FLUX_BIN}" schema extract crd "${tmp}/agent-sandbox-crds.yaml" -d "${build_dir}"
# GKE ComputeClass. Vendored rather than rendered: unlike every source above, GKE
# installs this CRD itself and publishes no chart to render it from. See the
# header of the file for how it was captured and when to refresh it.
"${FLUX_BIN}" schema extract crd "${REPO_ROOT}/scripts/ci/flux-schema/vendored-crds/gke-computeclass.yaml" -d "${build_dir}"
# The Room CRD (SP2), vendored beside the broker that serves it (ruling P16).
"${FLUX_BIN}" schema extract crd "${REPO_ROOT}/infrastructure/base/room-broker/crd-rooms.yaml" -d "${build_dir}"
# Factory, Repository, MergePolicy and Routine (maku v0.53.1; Routine since v0.57.2, whose
# agent-factory chart renders its starter Routine catalog), committed under vendored-crds/ because
# ai-native-ref commits manifests of those kinds and so cannot supply the CRDs to its own check.
for kind in factory repository mergepolicy routine; do
  "${FLUX_BIN}" schema extract crd "${REPO_ROOT}/scripts/ci/flux-schema/vendored-crds/maku-${kind}.yaml" -d "${build_dir}"
done

echo "==> Verifying the catalog is complete"
for kind in app sqlinstance inferenceservice epi; do
  schema_file="${build_dir}/cloud.ogenki.io/${kind}_v1alpha1.json"
  if [[ ! -s "${schema_file}" ]]; then
    echo "error: catalog build produced no (or an empty) schema at cloud.ogenki.io/${kind}_v1alpha1.json" >&2
    exit 1
  fi
done

if [[ -f "flux/sources/ocirepo-envoy-ai-gateway-crds.yaml" ]]; then
  if ! compgen -G "${build_dir}/aigateway.envoyproxy.io/*.json" >/dev/null; then
    echo "error: catalog build produced zero aigateway.envoyproxy.io schemas (chart ${AI_GATEWAY_VERSION} rendered no CRDs?)" >&2
    exit 1
  fi
fi

# EC2NodeClass is the schema this source exists to fix (the stale ecosystem
# entry lacks ssmParameter); assert it specifically, not just "some karpenter
# schema landed".
if [[ ! -s "${build_dir}/karpenter.k8s.aws/ec2nodeclass_v1.json" ]]; then
  echo "error: catalog build produced no karpenter.k8s.aws/ec2nodeclass_v1.json (chart ${KARPENTER_VERSION} rendered no CRDs?)" >&2
  exit 1
fi

for kind in agentgatewaybackend agentgatewaypolicy agentgatewayparameters agentgatewaymodel; do
  if [[ ! -s "${build_dir}/agentgateway.dev/${kind}_v1alpha1.json" ]]; then
    echo "error: catalog build produced no agentgateway.dev/${kind}_v1alpha1.json (chart ${AGW_VERSION} rendered no CRDs?)" >&2
    exit 1
  fi
done

# The ObjectStore CRD (barmancloud.cnpg.io/v1) is the reason the barman-cloud
# source block exists; assert it specifically, not just "some barman schema landed".
if [[ ! -s "${build_dir}/barmancloud.cnpg.io/objectstore_v1.json" ]]; then
  echo "error: catalog build produced no barmancloud.cnpg.io/objectstore_v1.json (plugin ${BARMAN_PLUGIN_VERSION} shipped no ObjectStore CRD at config/crd/bases?)" >&2
  exit 1
fi

if [[ ! -s "${build_dir}/agents.x-k8s.io/sandbox_v1beta1.json" ]]; then
  echo "error: catalog build produced no agents.x-k8s.io/sandbox_v1beta1.json (agent-sandbox ${AGENT_SANDBOX_VERSION} shipped no Sandbox CRD in helm/crds?)" >&2
  exit 1
fi

# maku v0.31.0 moved the Room CRD from agents.ogenki.io to maku.ogenki.io; either one satisfies it.
if [[ ! -s "${build_dir}/maku.ogenki.io/room_v1alpha1.json" && ! -s "${build_dir}/agents.ogenki.io/room_v1alpha1.json" ]]; then
  echo "error: catalog build produced no maku.ogenki.io/room_v1alpha1.json (infrastructure/base/room-broker/crd-rooms.yaml)" >&2
  exit 1
fi

for kind in factory repository mergepolicy routine; do
  if [[ ! -s "${build_dir}/maku.ogenki.io/${kind}_v1alpha1.json" ]]; then
    echo "error: catalog build produced no maku.ogenki.io/${kind}_v1alpha1.json (scripts/ci/flux-schema/vendored-crds/maku-${kind}.yaml)" >&2
    exit 1
  fi
done

# Atomic swap: the on-disk catalog is only ever replaced by a build that's
# already been proven complete above.
rm -rf "${SCHEMA_DIR}"
mv "${build_dir}" "${SCHEMA_DIR}"

find "${SCHEMA_DIR}" -name '*.json' | sort
