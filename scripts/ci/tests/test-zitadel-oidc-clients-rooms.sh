#!/usr/bin/env bash
# shellcheck disable=SC2034,SC2218
# (functions lifted from zitadel-oidc-clients.sh read these globals; eval defines them before
# the calls, so shellcheck sees only the later stubs and wrongly reports SC2218)
# requires: jq openssl
#
# The rooms-proxy consumer (SP2 ruling P12) and the agent groups. JWT access
# tokens that survive a redirect repair; a hyphenated oauth2-proxy payload that
# reaches OpenBao's agents mount through the existing mirror, not a second
# OpenBao writer (ruling AU); force-sync that finds agent-system's ExternalSecret;
# and --grant adding a role to an existing grant instead of failing on a second
# one. Functions are lifted verbatim with sed, like the sibling suites: a
# restatement would test the copy, not the script.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$HERE/../../.." && pwd)"
SRC="${ZITADEL_OIDC_CLIENTS_SCRIPT:-$HERE/../../provision/zitadel-oidc-clients.sh}"
fail=0
check() { if [ "$2" = "$3" ]; then printf '  ok   %s\n' "$1"; else printf '  FAIL %s: expected %q got %q\n' "$1" "$2" "$3"; fail=1; fi }
load_function() {
    local body
    body="$(sed -n "/^${1}() {/,/^}/p" "$2")"
    # mirror_to_openbao is a subshell function: `() (` ... `)`.
    [ -n "$body" ] || body="$(sed -n "/^${1}() (/,/^)/p" "$2")"
    [ -n "$body" ] || { echo "could not extract ${1}() from $2" >&2; exit 1; }
    eval "$body"
}
for f in oidc_config_payload app_set_redirect merge_secret converge_secret grant_role grant_user_role search_all \
         mirror_to_openbao force_sync_mirrored stored_client_id stored_client_secret secret_sha \
         previous_client_id cmd_sync; do
    case "$f" in mirror_to_openbao|force_sync_mirrored) load_function "$f" "$REPO_ROOT/scripts/lib/openbao-mirror.sh" ;; *) load_function "$f" "$SRC" ;; esac
done
# shellcheck source=scripts/lib/bao-map.sh
. "$REPO_ROOT/scripts/lib/bao-map.sh"
eval "$(sed -n '/^MIRRORED_FIELDS=(/,/^)/p' "$REPO_ROOT/scripts/lib/openbao-mirror.sh")"
eval "$(grep -E '^ZITADEL_PROJECT_ROLES=\(' "$SRC")"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
IDP_URL=https://auth.example; HEADLAMP_OIDC_SCOPES=profile; APPLY=true
# Cases stub store_probe; like the real one, this is false for "absent" and "cannot tell" alike.
store_exists() { store_probe "$1"; }
# ZITADEL accepts every stored secret here; the probe's own cases are in
# test-zitadel-oidc-clients-convergence.sh.
probe_client_secret() { cat >/dev/null; }

echo "== 1. JWT access tokens, on create AND on the redirect repair =="
check "create: JWT" OIDC_TOKEN_TYPE_JWT "$(oidc_config_payload https://rooms.x/oauth2/callback rooms-proxy jwt | jq -r .accessTokenType)"
check "update: JWT kept" OIDC_TOKEN_TYPE_JWT "$(oidc_config_payload https://rooms.x/oauth2/callback '' jwt | jq -r .accessTokenType)"
# rooms oauth2-proxy requests offline_access and refreshes hourly: that needs this grant.
check "refresh_token grant" true "$(oidc_config_payload https://rooms.x/oauth2/callback rooms-proxy jwt | jq '.grantTypes | index("OIDC_GRANT_TYPE_REFRESH_TOKEN") != null')"
check "others: bearer" OIDC_TOKEN_TYPE_BEARER "$(oidc_config_payload https://grafana.x/cb grafana | jq -r .accessTokenType)"
api() { printf '%s' "$4" > "$T/put"; }
app_set_redirect p1 a1 https://rooms.x/oauth2/callback jwt
check "repair PUT: JWT kept" OIDC_TOKEN_TYPE_JWT "$(jq -r .accessTokenType "$T/put")"
app_set_redirect p1 a1 https://grafana.x/cb
check "repair PUT: others bearer" OIDC_TOKEN_TYPE_BEARER "$(jq -r .accessTokenType "$T/put")"
unset -f api

echo "== 2. The oauth2-proxy payload: cookie secret exactly 32 characters, and preserved =="
store_probe() { return 1; }
store_read() { echo '{}'; }
p="$(merge_secret agents-rooms-proxy rooms-proxy CID SECRET)"
check "client-id" CID "$(jq -r '."client-id"' <<<"$p")"
check "client-secret" SECRET "$(jq -r '."client-secret"' <<<"$p")"
check "cookie length" 32 "$(jq -r '."cookie-secret" | length' <<<"$p")"
store_probe() { return 0; }
store_read() { echo '{"cookie-secret":"kept-cookie-fixture"}'; }  # pragma: allowlist secret
check "an existing cookie secret is kept" kept-cookie-fixture \
    "$(merge_secret agents-rooms-proxy rooms-proxy CID SECRET | jq -r '."cookie-secret"')"
check "converge keeps the secret" SECRET "$(converge_secret rooms-proxy CID2 "$p" | jq -r '."client-secret"')"
check "converge updates the id" CID2 "$(converge_secret rooms-proxy CID2 "$p" | jq -r '."client-id"')"
check "converge keeps the cookie" "$(jq -r '."cookie-secret"' <<<"$p")" "$(converge_secret rooms-proxy CID2 "$p" | jq -r '."cookie-secret"')"
# The project id rides with the client (S2): oauth2-proxy's audience scope and the
# broker's aud check need it on both clouds, and only this sync knows it.
check "create: project-id" p1 "$(merge_secret agents-rooms-proxy rooms-proxy CID SECRET p1 | jq -r '."project-id"')"
check "converge: project-id follows the directory" p2 "$(converge_secret rooms-proxy CID2 "$p" p2 | jq -r '."project-id"')"
check "other consumers: no project-id" null "$(merge_secret k grafana CID SECRET p1 | jq -r '."project-id"')"
check "project-id is a mirrored field" true "$(printf '%s\n' "${MIRRORED_FIELDS[@]}" | grep -qx project-id && echo true || echo false)"

echo "== 3. The mirror writes agents/data/rooms-proxy (the agents mount, P38; ruling AU) =="
check "bao-map: agents-rooms-proxy" agents/rooms-proxy "$(bao_target_for agents-rooms-proxy 2>/dev/null)"
openbao_token_config_write() { : >"$1"; }
openbao_req() {
    printf '%s %s\n' "$1" "$2" >>"$T/calls"
    local method="$1" out=/dev/null
    shift 2
    while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2 ;; *) shift ;; esac; done
    case "$method" in
        GET)  printf '{"errors":[]}' >"$out"; printf 404 ;;
        POST) cat >"$T/body" ;;
    esac
}
MIRROR_OPENBAO=true; OPENBAO_ROOT_TOKEN_SECRET=fixture
printf '%s' "$p" | mirror_to_openbao agents-rooms-proxy >/dev/null 2>&1
check "mirror path" "POST agents/data/rooms-proxy" "$(grep '^POST' "$T/calls" 2>/dev/null)"
check "mirror body: the whole payload" "$(jq -cS . <<<"$p")" "$(jq -cS .data "$T/body" 2>/dev/null)"

echo "== 4. force-sync finds agent-system's ExternalSecret (store agents-secrets, not openbao-agents) =="
kubectl() {
    printf '%s\n' "$*" >>"$T/kubectl"
    case "$1" in
        get) printf '%s' '{"items":[
          {"metadata":{"namespace":"agent-system","name":"rooms-proxy"},"spec":{"secretStoreRef":{"name":"agents-secrets","kind":"SecretStore"},"dataFrom":[{"extract":{"key":"rooms-proxy"}}]}},
          {"metadata":{"namespace":"agent-system","name":"other"},"spec":{"secretStoreRef":{"name":"agents-secrets","kind":"SecretStore"},"dataFrom":[{"extract":{"key":"github-app"}}]}},
          {"metadata":{"namespace":"agent-system","name":"foreign-store"},"spec":{"secretStoreRef":{"name":"agents","kind":"SecretStore"},"dataFrom":[{"extract":{"key":"rooms-proxy"}}]}}]}' ;;
        annotate) return 0 ;;
    esac
}
force_sync_mirrored agents-rooms-proxy >/dev/null 2>&1
check "force-sync: exactly the rooms-proxy ExternalSecret" "agent-system/rooms-proxy" \
    "$(grep '^annotate' "$T/kubectl" 2>/dev/null | awk '{print $5"/"$3}')"
unset -f kubectl

echo "== 5. --grant: add the role to an existing grant (PUT), else a new grant (POST) =="
GRANTS_JSON='{"result":[{"id":"g1","userId":"u1","projectId":"p1","roleKeys":["backend"]}]}'
# xdev@x first: a loosened (contains) email match would grant the wrong human.
api_or_fail() {
    case "$2" in
        */users/_search) echo '{"result":[{"id":"u0","userName":"xdev@x"},{"id":"u1","userName":"dev@x"}]}' ;;
        */users/grants/_search) echo "$GRANTS_JSON" ;;
    esac
}
api() { printf '%s %s %s\n' "$1" "$2" "$(jq -c .)" >> "$T/api"; }
: > "$T/api"
grant_role agents-member dev@x p1 >/dev/null
check "grant: PUT the union" "PUT /management/v1/users/u1/grants/g1" "$(cut -d' ' -f1,2 "$T/api")"
check "grant: roles" '["agents-member","backend"]' "$(cut -d' ' -f3- "$T/api" | jq -c '.roleKeys | sort')"
: > "$T/api"
grant_role backend dev@x p1 >/dev/null
check "grant: a held role is not written again" "" "$(cat "$T/api")"
: > "$T/api"
GRANTS_JSON='{"result":[{"id":"g9","userId":"u1","projectId":"OTHER","roleKeys":["admin"]}]}'
grant_role agents-admin dev@x p1 >/dev/null
check "grant: no grant on this project -> POST" "POST /management/v1/users/u1/grants" "$(cut -d' ' -f1,2 "$T/api")"
check "grant: POST body" '{"projectId":"p1","roleKeys":["agents-admin"]}' "$(cut -d' ' -f3- "$T/api" | jq -c .)"
: > "$T/api"
APPLY=false grant_role agents-admin dev@x p1 >/dev/null
check "grant: nothing on a dry run" "" "$(cat "$T/api")"
grant_role agents-admin nobody@x p1 >/dev/null 2>&1
check "grant: an unknown user fails" 1 "$?"

# I1: cmd_sync calls grant_role under `||`, which turns errexit off inside it, so
# a refused write must fail on its own rather than print [granted].
api() { cat >/dev/null; return 22; }
GRANTS_JSON='{"result":[{"id":"g1","userId":"u1","projectId":"p1","roleKeys":["backend"]}]}'
o="$(grant_role agents-member dev@x p1 2>&1)"; r=$?
check "grant: a refused PUT fails" "1 FAILED" "$r $(grep -q '^\[FAILED' <<<"$o" && echo FAILED || echo "$o")"
GRANTS_JSON='{"result":[]}'
o="$(grant_role agents-admin dev@x p1 2>&1)"; r=$?
check "grant: a refused POST fails" "1 FAILED" "$r $(grep -q '^\[FAILED' <<<"$o" && echo FAILED || echo "$o")"
api() { printf '%s %s %s\n' "$1" "$2" "$(jq -c .)" >> "$T/api"; }

# I1: ZITADEL pages at 200. The user's grant on the second page must be found, or
# the POST that follows is a duplicate ZITADEL refuses.
api_or_fail() {
    local off
    off="$(jq -r '.query.offset // "0"' <<<"$4")"
    case "$2:$off" in
        */users/_search:0) echo '{"result":[{"id":"u1","userName":"dev@x"}]}' ;;
        */users/grants/_search:0) jq -cn '{result: [range(200) | {id: "o\(.)", userId: "other", projectId: "p1", roleKeys: ["backend"]}]}' ;;
        */users/grants/_search:200) echo '{"result":[{"id":"g2","userId":"u1","projectId":"p1","roleKeys":["backend"]}]}' ;;
        *) echo '{"result":[]}' ;;
    esac
}
: > "$T/api"
grant_role agents-member dev@x p1 >/dev/null
check "grant: a grant past the first page is found (PUT)" "PUT /management/v1/users/u1/grants/g2" "$(cut -d' ' -f1,2 "$T/api")"
# A server that ignores the offset would page forever: fail loudly instead.
api_or_fail() { jq -cn '{result: [range(200) | {id: "u\(.)", userName: "dev@x", userId: "other", projectId: "p1"}]}'; }
o="$(timeout 20 bash -c "$(declare -f grant_role grant_user_role search_all api_or_fail); api() { cat >/dev/null; }; APPLY=true grant_role agents-member dev@x p1" 2>&1)"; r=$?
check "grant: an endless listing fails loudly, it does not hang" "1 loud" "$r $(grep -q 'did not end' <<<"$o" && echo loud || echo quiet)"
unset -f api api_or_fail

echo "== 6. The agent groups exist as project roles =="
check "agents-admin role" true "$(printf '%s\n' "${ZITADEL_PROJECT_ROLES[@]}" | grep -qx agents-admin && echo true || echo false)"
check "agents-member role" true "$(printf '%s\n' "${ZITADEL_PROJECT_ROLES[@]}" | grep -qx agents-member && echo true || echo false)"

echo "== 7. cmd_sync: the rooms-proxy entry, JWT on both paths, grants before the loop =="
PRIVATE_DOMAIN=priv.example; CLUSTER=c0; CLOUD=gcp; ZITADEL_PROJECT_NAME=platform; APP_SUFFIX=""
entry="$(grep -E '^[[:space:]]*"rooms-proxy\|' "$SRC" | head -1)"
eval "CONSUMERS=(${entry})"
check "entry: redirect|key|token" "https://rooms.priv.example/oauth2/callback|agents-rooms-proxy|jwt" "$(cut -d'|' -f2- <<<"${CONSUMERS[0]:-}")"
ensure_project() { echo p1; }
ensure_project_role_assertion() { :; }
ensure_project_roles() { :; }
grant_role() { printf '%s %s %s\n' "$1" "$2" "$3" >> "$T/grants"; }
reconcile_workforce_audience() { :; }
publish_project_id() { :; }
reconcile_openbao_oidc() { :; }
force_sync_mirrored() { :; }
ensure_machine_user() { :; }
restart_rotated_consumers() { :; } # its own suite: test-zitadel-oidc-clients-restart.sh
restart_rooms_proxy() { :; }       # its own suite: test-zitadel-onboarding.sh
mirror_read() { :; }               # previous_client_id's fallback: test-zitadel-oidc-clients-previous-id.sh
store_probe() { return 0; }
store_read() { printf '%s' "$p"; }
store_write_and_mirror() { cat > "$T/written-$1"; }
api_or_fail() { printf '%s' "$4" > "$T/create"; printf '{"clientId":"NEW","clientSecret":"S"}'; }  # pragma: allowlist secret
api() { printf '%s' "$4" > "$T/put"; }
run_cmd_sync() { out="$( ( set -o errexit -o nounset -o pipefail; cmd_sync ) 2>&1 )"; rc=$?; }

app_id_by_name() { echo ""; }
GRANT_ADMIN=a@x; GRANTS=("agents-member=dev@x")
: > "$T/grants"
run_cmd_sync
check "create: cmd_sync succeeds" 0 "$rc"
check "create: JWT" OIDC_TOKEN_TYPE_JWT "$(jq -r .accessTokenType "$T/create" 2>/dev/null)"
check "create: written to agents-rooms-proxy" NEW "$(jq -r '."client-id"' "$T/written-agents-rooms-proxy" 2>/dev/null)"
check "create: with the project id" p1 "$(jq -r '."project-id"' "$T/written-agents-rooms-proxy" 2>/dev/null)"
check "grants: both --grant-admin and --grant" "agents-member dev@x p1
admin a@x p1" "$(sort -r "$T/grants")"

# #2086: an unreadable store stops the create before ZITADEL mints a client
# secret it returns only once, and before the stored blob is replaced.
store_probe() { STORE_PROBE_ERR="An error occurred (ThrottlingException): Rate exceeded"; return 2; }
rm -f "$T/create" "$T/written-agents-rooms-proxy"
run_cmd_sync
check "throttled store: exit 1, no app created, nothing written" "1 none none" \
    "$rc $([ -e "$T/create" ] && echo created || echo none) $([ -e "$T/written-agents-rooms-proxy" ] && echo written || echo none)"
check "throttled store: shows the store error" yes "$(grep -q ThrottlingException <<<"$out" && echo yes || echo no)"
store_probe() { return 0; }

grant_role() { return 1; }
rm -f "$T/create"
run_cmd_sync
check "a failed grant: exit 1, before any app is created" "1 none" "$rc $([ -e "$T/create" ] && echo created || echo none)"

app_id_by_name() { echo app-1; }
app_get() { jq -n '{app: {oidcConfig: {redirectUris: ["https://rooms.stale/oauth2/callback"], clientId: "CID"}}}'; }
GRANT_ADMIN=""; GRANTS=()
rm -f "$T/put"
run_cmd_sync
check "repair: cmd_sync succeeds" 0 "$rc"
check "repair: JWT kept" OIDC_TOKEN_TYPE_JWT "$(jq -r .accessTokenType "$T/put" 2>/dev/null)"
rm -f "$T/put"
app_get() { jq -n '{app: {oidcConfig: {redirectUris: ["https://rooms.priv.example/oauth2/callback"], clientId: "CID"}}}'; }
run_cmd_sync
check "token drift (bearer, redirect correct): repaired to JWT" OIDC_TOKEN_TYPE_JWT "$(jq -r .accessTokenType "$T/put" 2>/dev/null)"
rm -f "$T/put"
app_get() { jq -n '{app: {oidcConfig: {redirectUris: ["https://rooms.priv.example/oauth2/callback"], clientId: "CID", accessTokenType: "OIDC_TOKEN_TYPE_JWT"}}}'; }
run_cmd_sync
check "no drift: no PUT" absent "$([ -e "$T/put" ] && echo sent || echo absent)"
rm -f "$T/written-agents-rooms-proxy"
store_read() { jq -c 'del(."project-id")' <<<"$p"; }
run_cmd_sync
check "existing app: the project id is converged in" p1 "$(jq -r '."project-id"' "$T/written-agents-rooms-proxy" 2>/dev/null)"

echo "== 8. --grant is parsed, and a malformed one is refused before any call =="
mkdir -p "$T/bin"
for cli in curl gcloud aws kubectl bao; do
    printf '#!/usr/bin/env bash\necho %s >> "%s/cli-calls"\nexit 1\n' "$cli" "$T" > "$T/bin/$cli"
    chmod +x "$T/bin/$cli"
done
for bad in agents-admin agents-owner=dev@x =dev@x agents-admin=; do
    o="$(PATH="$T/bin:$PATH" timeout 10 bash "$SRC" sync --cluster c0 --cloud gcp --grant "$bad" 2>&1)"; r=$?
    check "--grant ${bad}: exit 2, no CLI called" "2 none" "$r $([ -e "$T/cli-calls" ] && echo called || echo none)"
    grep -qF -- '--grant takes' <<<"$o" || { printf '  FAIL --grant %s: no usage message: %s\n' "$bad" "$(head -2 <<<"$o")"; fail=1; }
done

echo "== 9. roomctl: a native app, no secret, the device flow, JWT access tokens (SP2 phase 6) =="
n="$(oidc_config_payload http://localhost:8765/callback roomctl native)"
check "native: app type" OIDC_APP_TYPE_NATIVE "$(jq -r .appType <<<"$n")"
check "native: no secret" OIDC_AUTH_METHOD_TYPE_NONE "$(jq -r .authMethodType <<<"$n")"
check "native: device code" true "$(jq '.grantTypes | index("OIDC_GRANT_TYPE_DEVICE_CODE") != null' <<<"$n")"
check "native: refresh token" true "$(jq '.grantTypes | index("OIDC_GRANT_TYPE_REFRESH_TOKEN") != null' <<<"$n")"
check "native: no authorization code" false "$(jq '.grantTypes | index("OIDC_GRANT_TYPE_AUTHORIZATION_CODE") != null' <<<"$n")"
check "native: JWT" OIDC_TOKEN_TYPE_JWT "$(jq -r .accessTokenType <<<"$n")"
check "a web app stays web" OIDC_APP_TYPE_WEB "$(oidc_config_payload https://rooms.x/oauth2/callback rooms-proxy jwt | jq -r .appType)"
api() { printf '%s' "$4" > "$T/put"; }
app_set_redirect p1 a1 http://localhost:8765/callback native
check "repair PUT: native kept" "OIDC_APP_TYPE_NATIVE OIDC_AUTH_METHOD_TYPE_NONE" "$(jq -r '"\(.appType) \(.authMethodType)"' "$T/put")"
# Its id is not a credential, but the broker, oauth2-proxy and SP3's factory all need it (ruling P12).
store_probe() { return 1; }
check "payload: the client id alone" '{"client-id":"RID"}' "$(merge_secret agents-roomctl roomctl RID '' | jq -c .)"
check "converge: the client id follows ZITADEL" '{"client-id":"RID2"}' "$(converge_secret roomctl RID2 '{"client-id":"RID"}' | jq -c .)"
check "bao-map: agents-roomctl" agents/roomctl "$(bao_target_for agents-roomctl 2>/dev/null)"
entry="$(grep -E '^[[:space:]]*"roomctl\|' "$SRC" | head -1)"
eval "CONSUMERS=(${entry})"
check "entry: redirect|key|type" "http://localhost:8765/callback|agents-roomctl|native" "$(cut -d'|' -f2- <<<"${CONSUMERS[0]:-}")"
app_id_by_name() { echo ""; }
api_or_fail() { printf '%s' "$4" > "$T/create"; printf '{"clientId":"RID"}'; }
rm -f "$T/written-agents-roomctl"
run_cmd_sync
check "create: no secret comes back, and none is needed" 0 "$rc"
check "create: a native app" OIDC_APP_TYPE_NATIVE "$(jq -r .appType "$T/create" 2>/dev/null)"
check "create: written to agents-roomctl" '{"client-id":"RID"}' "$(jq -c . "$T/written-agents-roomctl" 2>/dev/null)"
# A native app whose key is missing lost nothing ZITADEL keeps: write its id again.
app_id_by_name() { echo app-9; }
app_get() { jq -n '{app: {oidcConfig: {redirectUris: ["http://localhost:8765/callback"], clientId: "RID", accessTokenType: "OIDC_TOKEN_TYPE_JWT"}}}'; }
store_probe() { return 1; }
rm -f "$T/written-agents-roomctl" "$T/put"
run_cmd_sync
check "existing, no stored key: converged, not refused" 0 "$rc"
check "existing, no stored key: the id written" '{"client-id":"RID"}' "$(jq -c . "$T/written-agents-roomctl" 2>/dev/null)"
check "existing, JWT and redirect right: no PUT" absent "$([ -e "$T/put" ] && echo sent || echo absent)"
# A web app with its key missing gets a new secret from ZITADEL (rotation).
entry="$(grep -E '^[[:space:]]*"rooms-proxy\|' "$SRC" | head -1)"
eval "CONSUMERS=(${entry})"
app_get() { jq -n '{app: {oidcConfig: {redirectUris: ["https://rooms.priv.example/oauth2/callback"], clientId: "CID", accessTokenType: "OIDC_TOKEN_TYPE_JWT"}}}'; }
api_or_fail() { printf '%s\n' "$2" > "$T/rotate"; printf '{"clientSecret":"ROTATED"}'; }  # pragma: allowlist secret
rm -f "$T/written-agents-rooms-proxy"
run_cmd_sync
check "a web app with no stored secret: rotated" "0 /management/v1/projects/p1/apps/app-9/oidc_config/_generate_client_secret" \
    "$rc $(cat "$T/rotate" 2>/dev/null)"
check "a web app with no stored secret: the new secret and the project id written" "ROTATED p1" \
    "$(jq -r '"\(."client-secret") \(."project-id")"' "$T/written-agents-rooms-proxy" 2>/dev/null)"
unset -f api

echo "== 10. maku-mcp-spike: a public Native app using authorization code + PKCE =="
MCP_REDIRECTS="http://localhost:8976/callback,http://127.0.0.1:8976/callback"
n="$(oidc_config_payload "$MCP_REDIRECTS" maku-mcp-spike native-pkce)"
check "native-pkce: app type" OIDC_APP_TYPE_NATIVE "$(jq -r .appType <<<"$n")"
check "native-pkce: no secret" OIDC_AUTH_METHOD_TYPE_NONE "$(jq -r .authMethodType <<<"$n")"
check "native-pkce: authorization code" true "$(jq '.grantTypes | index("OIDC_GRANT_TYPE_AUTHORIZATION_CODE") != null' <<<"$n")"
check "native-pkce: no device code" false "$(jq '.grantTypes | index("OIDC_GRANT_TYPE_DEVICE_CODE") != null' <<<"$n")"
check "native-pkce: refresh token" true "$(jq '.grantTypes | index("OIDC_GRANT_TYPE_REFRESH_TOKEN") != null' <<<"$n")"
check "native-pkce: JWT" OIDC_TOKEN_TYPE_JWT "$(jq -r .accessTokenType <<<"$n")"
check "native-pkce: both loopback redirects" '["http://localhost:8976/callback","http://127.0.0.1:8976/callback"]' "$(jq -c .redirectUris <<<"$n")"
store_probe() { return 1; }
check "native-pkce payload: the client id alone" '{"client-id":"MID"}' "$(merge_secret agents-maku-mcp-spike maku-mcp-spike MID '' | jq -c .)"
check "native-pkce converge: the client id follows ZITADEL" '{"client-id":"MID2"}' "$(converge_secret maku-mcp-spike MID2 '{"client-id":"MID"}' | jq -c .)"
entry="$(grep -E '^[[:space:]]*"maku-mcp-spike\|' "$SRC" | head -1)"
eval "CONSUMERS=(${entry})"
check "native-pkce entry: redirect|key|type" "${MCP_REDIRECTS}|agents-maku-mcp-spike|native-pkce" "$(cut -d'|' -f2- <<<"${CONSUMERS[0]:-}")"
app_id_by_name() { echo ""; }
api_or_fail() { printf '%s' "$4" > "$T/create"; printf '{"clientId":"MID"}'; }
rm -f "$T/written-agents-maku-mcp-spike"
run_cmd_sync
check "native-pkce create: no secret is needed" 0 "$rc"
check "native-pkce create: a Native app" OIDC_APP_TYPE_NATIVE "$(jq -r .appType "$T/create" 2>/dev/null)"
check "native-pkce create: written to agents-maku-mcp-spike" '{"client-id":"MID"}' "$(jq -c . "$T/written-agents-maku-mcp-spike" 2>/dev/null)"
app_id_by_name() { echo app-10; }
app_get() { jq -n '{app: {oidcConfig: {redirectUris: ["http://localhost:8976/callback", "http://127.0.0.1:8976/callback"], clientId: "MID", accessTokenType: "OIDC_TOKEN_TYPE_JWT"}}}'; }
rm -f "$T/written-agents-maku-mcp-spike" "$T/put" "$T/rotate"
run_cmd_sync
check "native-pkce existing: converged without a secret" 0 "$rc"
check "native-pkce existing: the id written" '{"client-id":"MID"}' "$(jq -c . "$T/written-agents-maku-mcp-spike" 2>/dev/null)"
check "native-pkce existing: no rotation" absent "$([ -e "$T/rotate" ] && echo rotated || echo absent)"
check "native-pkce existing: no redirect PUT" absent "$([ -e "$T/put" ] && echo sent || echo absent)"

[ "$fail" -eq 0 ] && echo "all checks passed"
exit "$fail"
