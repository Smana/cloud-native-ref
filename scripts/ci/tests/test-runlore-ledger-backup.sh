#!/usr/bin/env bash
# requires: timeout cmp
#
# RunLore's ledger backup (observability/base/runlore/scripts/ledger-backup.sh), run with sh against
# fake `aws` and `gcloud` that keep the bucket in a folder. The rule under test: an unknown bucket
# state never leads to an upload, because it would replace the good copy.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
SCRIPT="$ROOT/observability/base/runlore/scripts/ledger-backup.sh"
WORK="$(mktemp -d)"
trap 'find "$WORK" -delete' EXIT
mkdir "$WORK/bin"

cat >"$WORK/bin/aws" <<'FAKE'
#!/usr/bin/env bash
if [ "$1 $2" = "s3api list-objects-v2" ]; then
  [ -e "$FAKE/fail-list" ] && exit 255
  while [ $# -gt 0 ]; do case "$1" in --prefix) prefix=$2 ;; esac; shift; done
  [ -e "$FAKE/bucket/$prefix" ] && echo 1 || echo 0
elif [ "$1 $2" = "s3 cp" ]; then
  src=${*: -2:1} dst=${*: -1}
  case "$src" in
    s3://*) [ -e "$FAKE/fail-get" ] && { printf 'half' >"$dst"; exit 1; }; cp "$FAKE/bucket/${src#s3://b/}" "$dst" ;;
    *) [ -e "$FAKE/fail-put" ] && exit 1; mkdir -p "$(dirname "$FAKE/bucket/${dst#s3://b/}")"
       cp "$src" "$FAKE/bucket/${dst#s3://b/}"; echo put >>"$FAKE/puts" ;;
  esac
else exit 2; fi
FAKE

# Like GCS without storage.objects.delete, the fake refuses to overwrite an object.
cat >"$WORK/bin/gcloud" <<'FAKE'
#!/usr/bin/env bash
if [ "$1 $2 $3" = "storage objects list" ]; then
  [ -e "$FAKE/fail-list" ] && exit 1
  # value(name,noncurrent_time): the real command lists deleted versions too.
  (cd "$FAKE/bucket" && find . -type f | sed 's|^\./||; s|$|\t|')
  [ -e "$FAKE/noncurrent" ] && printf '%s\t2026-01-01T00:00:00+0000\n' "$(cat "$FAKE/noncurrent")"
  exit 0
elif [ "$1 $2" = "storage cp" ]; then
  src=${*: -2:1} dst=${*: -1}
  case "$src" in
    gs://*) [ -e "$FAKE/fail-get" ] && { printf 'half' >"$dst"; exit 1; }; cp "$FAKE/bucket/${src#gs://b/}" "$dst" ;;
    *) [ -e "$FAKE/fail-put" ] && exit 1; [ -e "$FAKE/bucket/${dst#gs://b/}" ] && exit 1
       mkdir -p "$(dirname "$FAKE/bucket/${dst#gs://b/}")"; cp "$src" "$FAKE/bucket/${dst#gs://b/}"; echo put >>"$FAKE/puts" ;;
  esac
else exit 2; fi
FAKE
chmod +x "$WORK/bin/aws" "$WORK/bin/gcloud"

fails=0
ok() { # ok <what> <command...>
  local what=$1; shift
  if "$@"; then echo "  ok   $what"; else echo "  FAIL $what"; sed 's/^/       /' "$D/log" 2>/dev/null; fails=$((fails + 1)); fi
}
fresh() {
  D="$(mktemp -d "$WORK/case.XXXXXX")"
  mkdir "$D/bucket" "$D/volume" "$D/state"
  : >"$D/puts"; : >"$D/log"
  L="$D/volume/outcomes.jsonl"
}
run() { # run restore|save
  env PATH="$WORK/bin:$PATH" FAKE="$D" CLOUD="$CLOUD" BUCKET_NAME=b CLUSTER_NAME=c \
    LEDGER="$L" STATE="$D/state" RETRY=0 INTERVAL="${INTERVAL:-30}" sh "$SCRIPT" "$1" >>"$D/log" 2>&1
}
bg_save() {
  env PATH="$WORK/bin:$PATH" FAKE="$D" CLOUD="$CLOUD" BUCKET_NAME=b CLUSTER_NAME=c \
    LEDGER="$L" STATE="$D/state" INTERVAL="$1" sh "$SCRIPT" save >>"$D/log" 2>&1 &
  PID=$!
}
seed() { # seed <content>: the saved copy, under the name each cloud uses
  mkdir -p "$D/bucket/c"
  if [ "$CLOUD" = aws ]; then printf '%s' "$1" >"$D/bucket/c/outcomes.jsonl"
  else printf '%s' "$1" >"$D/bucket/c/outcomes-20200101T000000.000000000Z.jsonl"; fi
}
saved() { # the newest saved copy
  local f
  f=$(find "$D/bucket" -type f | sort | tail -n 1)
  [ -n "$f" ] && cat "$f"
}
is() { [ "$(cat "$1" 2>/dev/null)" = "$2" ]; }
saved_is() { [ "$(saved)" = "$1" ]; }
puts() { [ "$(wc -l <"$D/puts")" -eq "$1" ]; }
may_save() { [ -e "$D/state/may-save" ]; }
not() { ! "$@"; }
logged() { [ "$(grep -c -- "$1" "$D/log")" -eq "$2" ]; } # logged <pattern> <times>
wait_for() { for _ in $(seq 100); do "$@" && return 0; sleep 0.1; done; return 1; }

for CLOUD in aws gcp; do
  echo "== $CLOUD"

  fresh; seed old; echo mine >"$L"
  ok "volume has a ledger: exit 0" run restore
  ok "volume has a ledger: nothing downloaded" is "$L" mine
  ok "volume has a ledger: saving allowed" may_save

  fresh; seed $'one\ntwo'
  ok "restore: exit 0" run restore
  ok "restore: content" is "$L" $'one\ntwo'
  ok "restore: mode 0600" [ "$(stat -c %a "$L")" = 600 ]
  ok "restore: saving allowed" may_save
  bg_save 30; sleep 1; kill -TERM "$PID"; wait "$PID"
  ok "restored and unchanged: no upload" puts 0

  if [ "$CLOUD" = gcp ]; then
    fresh; seed kept; echo c/outcomes-29990101T000000.000000000Z.jsonl >"$D/noncurrent"
    ok "deleted newest copy: exit 0" run restore
    ok "deleted newest copy: the newest live one is restored" is "$L" kept
  fi

  fresh
  ok "bucket has no copy: exit 0" run restore
  ok "bucket has no copy: no ledger created" [ ! -e "$L" ]
  ok "bucket has no copy: saving allowed" may_save

  for failure in fail-list fail-get; do
    fresh; seed good; : >"$D/$failure"
    ok "$failure: exit 0" run restore
    ok "$failure: no partial ledger" [ ! -e "$L" ]
    ok "$failure: saving not allowed" not may_save
    rm "$D/$failure"
    echo new >"$L"
    bg_save 0.1; sleep 0.5; kill -TERM "$PID"; wait "$PID"
    ok "$failure: not allowed means no upload" puts 0
    ok "$failure: the good copy is untouched" saved_is good
    if [ "$failure" = fail-get ]; then
      ok "$failure: a readable, unrestored copy is reported once" logged 'was not restored: restart the pod' 1
    fi
    # The pod restarts: the volume now has a short ledger, which must not replace the copy.
    find "$D/state" -type f -delete
    : >"$D/fail-list"; run restore
    ok "$failure: still not allowed at the next start while unknown" not may_save
    rm "$D/fail-list"; run restore
    ok "$failure: next good start keeps both histories" is "$L" $'good\nnew'
    ok "$failure: next good start allows saving" may_save
  done

  fresh; seed good; : >"$D/fail-list"; run restore
  bg_save 0.1; sleep 0.5
  ok "bucket unreadable: nothing claimed about a copy" logged 'was not restored' 0
  rm "$D/fail-list"
  ok "bucket readable later: reported" wait_for grep -q 'ERROR a saved ledger exists but was not restored: restart the pod to load it' "$D/log"
  sleep 0.5
  ok "bucket readable later: reported once" logged 'was not restored' 1
  ok "bucket readable later: still no upload" puts 0
  kill -TERM "$PID"; wait "$PID"

  # The first cluster ever: the bucket is created next to RunLore, often after it.
  fresh; : >"$D/fail-list"; run restore; echo a >"$L"
  bg_save 0.1; sleep 0.5
  ok "bucket created late: nothing saved while unknown" puts 0
  rm "$D/fail-list"
  ok "bucket created late: an empty bucket turns saving on" wait_for saved_is a
  sleep 0.3; kill -TERM "$PID"; wait "$PID"
  ok "bucket created late: the marker is gone" [ ! -e "$L.unrestored" ]
  ok "bucket created late: saved once" puts 1

  fresh; run restore; : >"$D/fail-list"; echo a >"$L"
  bg_save 0.1; sleep 0.5; kill -TERM "$PID"; wait "$PID"
  ok "saving allowed: no restore report" logged 'was not restored' 0

  fresh; run restore; echo a >"$L"; : >"$D/fail-put"
  bg_save 0.2
  ok "upload fails: logged" wait_for grep -q 'ERROR save failed' "$D/log"
  ok "upload fails: the loop goes on" kill -0 "$PID"
  rm "$D/fail-put"
  ok "upload fails: a later round saves" wait_for saved_is a
  sleep 0.6
  ok "ledger unchanged: no second upload" puts 1
  kill -TERM "$PID"; wait "$PID"

  fresh; run restore; echo a >"$L"
  bg_save 30
  wait_for saved_is a
  echo b >>"$L"; kill -TERM "$PID"
  ok "TERM during the wait: exit 0" wait "$PID"
  ok "TERM during the wait: last save" saved_is $'a\nb'

  # RunLore removes its whole directory when the first git clone fails (internal/catalog/sync.go).
  # The sidecar only detects it: a second writer on the live file could lose a line.
  for loss in deleted emptied replaced; do
    fresh; seed $'one\ntwo\n'; run restore
    case $loss in deleted) rm "$L" ;; emptied) : >"$L" ;; replaced) echo three >"$L" ;; esac
    bg_save 0.1
    ok "ledger $loss: marker written" wait_for [ -e "$L.unrestored" ]
    [ "$loss" = replaced ] || echo three >>"$L" # RunLore goes on writing
    sleep 0.5; kill -TERM "$PID"; wait "$PID"
    ok "ledger $loss: no upload" puts 0
    ok "ledger $loss: saving off" not may_save
    ok "ledger $loss: the live file is untouched" is "$L" three
    ok "ledger $loss: the good copy is untouched" saved_is $'one\ntwo'
    ok "ledger $loss: one ERROR" logged ERROR 1
    ok "ledger $loss: it says so" logged 'history was lost on the volume, saving is off, the next pod start restores it' 1
    run restore
    ok "ledger $loss: next start restores the history before the new line" is "$L" $'one\ntwo\nthree'
    ok "ledger $loss: next start allows saving" may_save
  done

  # Compaction rewrites the ledger behind a checkpoint line: that one is saved as it is.
  fresh; seed $'one\ntwo\n'; run restore
  echo '{"event":"checkpoint"}' >"$L"
  bg_save 30; wait_for saved_is '{"event":"checkpoint"}'; kill -TERM "$PID"; wait "$PID"
  ok "compacted ledger: not merged with the old one" is "$L" '{"event":"checkpoint"}'
  ok "compacted ledger: saved" saved_is '{"event":"checkpoint"}'
done

[ "$fails" -eq 0 ] || { echo "$fails check(s) failed"; exit 1; }
echo PASS
