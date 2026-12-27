#!/bin/sh
# Keeps RunLore's outcome ledger in a bucket. Usage: ledger-backup.sh restore|save
# The rule: while the bucket's state is unknown, nothing is uploaded, so the good copy survives.
set -u
LEDGER=${LEDGER:-/var/lib/runlore/catalog/outcomes.jsonl}
STATE=${STATE:-/state}          # emptyDir shared by the two containers
MARK="$LEDGER.unrestored"       # on the volume: this ledger lacks the saved history
PREFIX="$CLUSTER_NAME/outcomes" # AWS overwrites $PREFIX.jsonl; GCS adds $PREFIX-<time>.jsonl
log() { echo "ledger-backup: $*"; }

# Prints the saved copy's URL, or nothing when there is none. Fails when unknown.
latest() {
  case "$CLOUD" in
    aws)
      # shellcheck disable=SC2016 # JMESPath literal, not a shell expansion
      n=$(timeout 30 aws s3api list-objects-v2 --bucket "$BUCKET_NAME" --prefix "$PREFIX.jsonl" \
        --query 'length(Contents || `[]`)' --output text) || return 1
      [ "$n" = 0 ] || echo "s3://$BUCKET_NAME/$PREFIX.jsonl" ;;
    gcp)
      # `objects list`, not `ls`: `ls` also fails when nothing matches. It lists deleted
      # versions too, which carry a noncurrent_time and cannot be read by name.
      names=$(timeout 30 gcloud storage objects list "gs://$BUCKET_NAME/$CLUSTER_NAME/**" \
        --format='value(name,noncurrent_time)') || return 1
      name=$(printf '%s\n' "$names" | sed -n "s|^\($PREFIX-[^[:space:]]*\.jsonl\)[[:space:]]*$|\1|p" | sort | tail -n 1)
      [ -z "$name" ] || echo "gs://$BUCKET_NAME/$name" ;;
    *) return 1 ;;
  esac
}
# A new name per save on GCS: overwriting needs storage.objects.delete, which RunLore must not have.
target() {
  case "$CLOUD" in
    aws) echo "s3://$BUCKET_NAME/$PREFIX.jsonl" ;;
    gcp) echo "gs://$BUCKET_NAME/$PREFIX-$(date -u +%Y%m%dT%H%M%S.%NZ).jsonl" ;;
  esac
}
copy() {
  case "$CLOUD" in
    aws) timeout 30 aws s3 cp --only-show-errors "$1" "$2" ;;
    gcp) timeout 30 gcloud storage cp --quiet "$1" "$2" ;;
  esac
}

# Puts $STATE/in in front of the ledger on the volume, atomically.
merge() {
  cp "$STATE/in" "$LEDGER.restore" || return 1
  if [ -s "$LEDGER" ]; then
    [ -z "$(tail -c 1 "$LEDGER.restore")" ] || echo >>"$LEDGER.restore"
    cat "$LEDGER" >>"$LEDGER.restore" || return 1
  fi
  chmod 600 "$LEDGER.restore" && mv "$LEDGER.restore" "$LEDGER"
}
allow() { rm -f "$MARK" "$STATE/told" && : >"$STATE/may-save"; }

restore() {
  rm -f "$STATE/last" # from an earlier run of this pod
  if [ -s "$LEDGER" ] && [ ! -e "$MARK" ]; then log "ledger found on the volume"; allow; return; fi
  : >"$MARK" # first, so that being killed by the timeout leaves it
  for try in 1 2 3; do
    if url=$(latest); then
      if [ -z "$url" ]; then log "no saved ledger for $CLUSTER_NAME"; allow; return; fi
      if copy "$url" "$STATE/in" && merge; then
        log "restored $(wc -l <"$STATE/in") lines"
        mv "$STATE/in" "$STATE/last"; allow; return
      fi
    fi
    sleep "${RETRY:-$((try * 5))}"
  done
  log "ERROR restore failed: starting without memory, saving is off until a start restores it"
}

# RunLore removes its whole directory when a first git clone fails, the ledger with it.
# True when the ledger no longer starts like the last copy.
lost() {
  [ -s "$STATE/last" ] || return 1
  [ -s "$LEDGER" ] || return 0
  first=$(head -n 1 "$LEDGER")
  [ "$first" != "$(head -n 1 "$STATE/last")" ] || return 1
  case "$first" in *'"event":"checkpoint"'*) return 1 ;; esac # RunLore compacted it
}

# Never writes to the ledger: RunLore is running, and a second writer could lose a line.
save() {
  if [ -f "$STATE/may-save" ] && lost; then
    rm -f "$STATE/may-save"
    : >"$STATE/told"
    log "ERROR the history was lost on the volume, saving is off, the next pod start restores it"
  fi
  # Re-marked each round: the clone failure above removes the mark too.
  [ -f "$STATE/may-save" ] || { : >"$MARK"; return 0; }
  [ -s "$LEDGER" ] || return 0
  cp "$LEDGER" "$STATE/out" || return 0 # a stable copy: RunLore keeps writing
  ! cmp -s "$STATE/out" "$STATE/last" || return 0
  if copy "$STATE/out" "$(target)"; then
    mv "$STATE/out" "$STATE/last"; log "saved"
  else
    log "ERROR save failed"
  fi
}

# The bucket or its grant arrived after the restore gave up. No copy in it: saving is safe.
# A copy: say once that a restart is needed to load it.
recheck() {
  [ ! -f "$STATE/may-save" ] && [ ! -e "$STATE/told" ] || return 0
  url=$(latest) || return 0
  if [ -z "$url" ]; then log "no saved ledger for $CLUSTER_NAME, saving is on"; allow; return; fi
  log "ERROR a saved ledger exists but was not restored: restart the pod to load it"
  : >"$STATE/told"
}

case "$1" in
  restore) restore; exit 0 ;;
  save)
    trap 'save; exit 0' TERM INT
    while :; do save; recheck; sleep "${INTERVAL:-300}" & wait $!; done ;;
esac
