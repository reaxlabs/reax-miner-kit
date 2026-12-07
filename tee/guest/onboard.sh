#!/usr/bin/env bash
# Install the T1 guest stack from a reviewed checkout.
set +x
set -euo pipefail
# No global umask 077: setup.sh writes apt keyring/source files that apt's _apt user must read.
# Private files below are created by mktemp (0600) and chmod'ed before the rename.
umask 022

usage() {
  cat <<'USAGE'
Usage: onboard.sh --pot global|eu --hotkey SS58 --serving-image REF@sha256:DIGEST
                  --cuda-test-image REF@sha256:DIGEST --wg-ipv4 ADDR --wg-template FILE
                  [--no-start]

Run as root, preserving the independently verified SN92_NVIDIA_KEY_FINGERPRINT.
Both pots need the WireGuard arguments (our verifier reaches the agent through the tunnel).
Use SN92_DRY_RUN=1 for a preview.
--no-start installs and checks the GPU without enabling the boot services.
SN92_ROOT is a test-only filesystem prefix accepted only in dry runs.
USAGE
}

die() { printf 'onboard: %s\n' "$*" >&2; exit 1; }
dry=${SN92_DRY_RUN:-0}
run() {
  if [[ $dry == 1 ]]; then
    printf '+'
    printf ' %q' "$@"
    printf '\n'
  else
    "$@"
  fi
}

pot= hotkey= serving_image= cuda_image= wg_ipv4= wg_template= no_start=0
while (($#)); do
  case $1 in
    --help) usage; exit 0 ;;
    --no-start) no_start=1; shift; continue ;;
    --pot|--hotkey|--serving-image|--cuda-test-image|--wg-ipv4|--wg-template) ;;
    *) die 'Unknown argument. See --help.' ;;
  esac
  [[ $# -ge 2 && -n $2 && $2 != --* ]] || die "Missing value for $1"
  case $1 in
    --pot) pot=$2 ;;
    --hotkey) hotkey=$2 ;;
    --serving-image) serving_image=$2 ;;
    --cuda-test-image) cuda_image=$2 ;;
    --wg-ipv4) wg_ipv4=$2 ;;
    --wg-template) wg_template=$2 ;;
  esac
  shift 2
done

[[ $dry == 0 || $dry == 1 ]] || die 'SN92_DRY_RUN must be 0 or 1'
root=${SN92_ROOT:-}
if [[ -n $root ]]; then
  [[ $dry == 1 && $root == /* && -d $root && ! $root -ef / ]] ||
    die 'SN92_ROOT requires a separate absolute test directory and SN92_DRY_RUN=1'
else
  [[ $EUID == 0 ]] || die 'Run as root'
fi
[[ $pot == global || $pot == eu ]] || die '--pot must be global or eu'
[[ $hotkey =~ ^[1-9A-HJ-NP-Za-km-z]{47,48}$ ]] || die '--hotkey must have SS58 shape'
image_re='^[^[:space:]@]+@sha256:[0-9a-f]{64}$'
[[ $serving_image =~ $image_re && $serving_image != -* ]] || die '--serving-image must be digest-pinned'
[[ $cuda_image =~ $image_re && $cuda_image != -* ]] || die '--cuda-test-image must be digest-pinned'
if [[ -z $wg_ipv4 || -z $wg_template ]]; then
  die '--wg-ipv4 and --wg-template are required'
fi
if [[ -n $wg_ipv4 ]]; then
  [[ $wg_ipv4 =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || die '--wg-ipv4 must be an IPv4 address'
  IFS=. read -r -a octets <<< "$wg_ipv4"
  for octet in "${octets[@]}"; do
    if [[ ! $octet =~ ^(0|[1-9][0-9]{0,2})$ ]] || ((10#$octet > 255)); then
      die '--wg-ipv4 must be an IPv4 address'
    fi
  done
fi
if [[ -n $wg_template ]]; then
  [[ -f $wg_template && ! -L $wg_template && -r $wg_template ]] || die 'Expected a readable WireGuard template file'
  # Read once so the content installed is the content checked. A successful read means a NUL was found.
  if IFS= read -r -d '' wg_config < "$wg_template"; then
    die 'WireGuard template must be a text file'
  fi
  [[ -n $wg_config ]] || die 'WireGuard template is empty'
  # Allow only the fields we hand out (Address, then [Peer] with PublicKey, AllowedIPs, Endpoint,
  # PersistentKeepalive). Anything else (PrivateKey, [Interface], PostUp/PreUp hooks, ...) is refused.
  wg_address_ok=0
  while IFS= read -r line || [[ -n $line ]]; do
    compact=${line//[[:space:]]/}
    if [[ $compact == \#* ]]; then
      [[ ${compact,,} != *privatekey* ]] && continue
      die 'WireGuard template may only contain Address, [Peer], PublicKey, AllowedIPs, Endpoint and PersistentKeepalive'
    fi
    [[ -z $compact ]] && continue
    [[ $compact == '[Peer]' ]] && continue
    [[ $compact =~ ^(Address|PublicKey|AllowedIPs|Endpoint|PersistentKeepalive)=[^=].*$ || $compact =~ ^PublicKey=[A-Za-z0-9+/]{43}=$ ]] ||
      die 'WireGuard template may only contain Address, [Peer], PublicKey, AllowedIPs, Endpoint and PersistentKeepalive'
    if [[ $compact == Address=* ]]; then
      [[ ${compact#Address=} == "$wg_ipv4" || ${compact#Address=} == "$wg_ipv4"/32 ]] ||
        die 'WireGuard template Address must match --wg-ipv4'
      wg_address_ok=1
    fi
  done <<< "$wg_config"
  ((wg_address_ok)) || die 'WireGuard template Address must match --wg-ipv4'
fi
[[ ${SN92_NVIDIA_KEY_FINGERPRINT:-} =~ ^[[:xdigit:]]{40}$ ]] ||
  die 'Set SN92_NVIDIA_KEY_FINGERPRINT to the independently verified 40-hex fingerprint'
if ! grep -Exq 'ID=(ubuntu|"ubuntu")' "$root/etc/os-release" ||
   ! grep -Exq 'VERSION_ID=(24\.04|"24\.04")' "$root/etc/os-release"; then
  die 'Ubuntu 24.04 is required'
fi
[[ -d $root/sys/kernel/config/tsm/report ]] || die 'TSM report unavailable'
nvidia-smi conf-compute -f | grep -E 'CC status:[[:space:]]*ON[[:space:]]*$' >/dev/null ||
  die 'NVIDIA confidential computing must be ON'

tee_source=$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
agent_dir=$root/opt/sn92-agent
src_dir=$agent_dir/src
venv=$agent_dir/venv
config_dir=$root/etc/sn92
agent_unit=$root/etc/systemd/system/sn92-attest.service
for target in "$agent_dir" "$src_dir" "$venv" "$config_dir" "$agent_unit" \
  "$config_dir"/{config,wg0.template,workload.json,agent.env}; do
  [[ ! -L $target ]] || die "Refusing symlink target $target"
done

write_file() (
  local path=$1 mode=$2 content=$3 tmp
  if [[ $dry == 1 ]]; then
    printf '+ write %q (mode %s)\n' "$path" "$mode"
  else
    tmp=$(mktemp "${path}.XXXXXX")
    trap 'rm -f -- "$tmp"' EXIT
    printf '%s' "$content" > "$tmp"
    chmod "$mode" "$tmp"
    mv -fT -- "$tmp" "$path"
  fi
)

shell_assignment() {
  printf "%s='%s'\n" "$1" "${2//\'/\'\\\'\'}"
}

if [[ $dry == 0 ]]; then
  exec 9>/run/sn92-onboard.lock
  flock -n 9 || die 'Another onboard.sh run is in progress'
  for unit in sn92-attest.service sn92-serving.service wg-quick@wg0.service sn92-wg-key.service; do
    if systemctl is-active --quiet "$unit"; then
      die "$unit is running. Stop it first (sudo systemctl stop sn92-serving sn92-attest wg-quick@wg0 sn92-wg-key), then re-run."
    fi
  done
  systemctl reset-failed sn92-gpu-check.service 2>/dev/null || true
  systemctl stop sn92-gpu-check.service 2>/dev/null || true
fi
run install -d -o root -g root -m 0700 "$agent_dir" "$src_dir"
if [[ $tee_source != "$src_dir" ]]; then
  run cp -R --remove-destination -- "$tee_source/." "$src_dir/"
fi
# The egress lock is a separate, reviewed step (RUNBOOK.md, "Egress lockdown"); never activate it here.
export SN92_ENABLE_EGRESS_LOCK=0
run env SN92_DRY_RUN="$dry" "$src_dir/guest/setup.sh"
if [[ $dry == 1 ]]; then
  SN92_DRY_RUN=1 "$tee_source/guest/setup.sh"
fi

config=$(
  shell_assignment SN92_SERVING_IMAGE "$serving_image"
  shell_assignment SN92_CUDA_TEST_IMAGE "$cuda_image"
  shell_assignment SN92_WG_IPV4 "$wg_ipv4"
)
write_file "$config_dir/config" 0600 "$config"$'\n'
write_file "$config_dir/wg0.template" 0600 "$wg_config"

run apt-get install -y python3-venv
run python3 -m venv "$venv"
run "$venv/bin/pip" install 'cryptography==50.0.2'
workload=$(python3 -IB - "$serving_image" <<'PY'
import json
import sys

print(json.dumps({"serving_image": sys.argv[1], "agent_version": "1.0", "runbook_version": "1"}))
PY
)
write_file "$config_dir/workload.json" 0600 "$workload"$'\n'
printf -v agent_env 'SN92_MINER_HOTKEY=%s\n' "$hotkey"
write_file "$config_dir/agent.env" 0600 "$agent_env"
unit_text=$(cat -- "$tee_source/agent/sn92-attest.service") || die 'Cannot read agent/sn92-attest.service'
[[ $unit_text == *'ExecStart='* ]] || die 'agent/sn92-attest.service looks incomplete'
write_file "$agent_unit" 0644 "$unit_text"$'\n'

# This runs the installed sn92-gpu-check and lets the boot chain reuse its readiness result.
run systemctl start sn92-gpu-check.service
if [[ $no_start == 0 ]]; then
  run env SN92_DRY_RUN="$dry" "$src_dir/guest/sn92-enable"
  # Same self-test as tee/agent/README.md; registration details only after the agent answers.
  if [[ $dry == 1 ]]; then
    printf '+ wait for https://127.0.0.1:8443/healthz ({"ok":true}, 60 s)\n'
  else
    healthy=0
    for _ in $(seq 1 30); do
      if curl -sk --max-time 3 https://127.0.0.1:8443/healthz | grep -q '"ok":[[:space:]]*true'; then healthy=1; break; fi
      sleep 2
    done
    ((healthy)) || die 'Agent self-test failed: https://127.0.0.1:8443/healthz did not answer {"ok":true} within 60 s (journalctl -u sn92-attest)'
  fi
else
  printf '\nNot started (--no-start). Next: sudo %q, then curl -k https://127.0.0.1:8443/healthz,\nthen re-run this command without --no-start to get the registration details.\n' "$src_dir/guest/sn92-enable"
  exit 0
fi

wg_public='(available after WireGuard starts)'
path=$root/run/sn92/wg-public
if [[ $dry == 0 && -f $path && ! -L $path ]]; then
  wg_public=$(< "$path")
  [[ $wg_public =~ ^[A-Za-z0-9+/]{43}=$ ]] || die 'Invalid WireGuard public key file'
elif [[ $dry == 0 && $no_start == 0 ]]; then
  die 'WireGuard public key is missing'
fi
printf '\nRegistration\nPot: %s\nHotkey: %s\n' "$pot" "$hotkey"
printf 'WireGuard public key: %s\n' "$wg_public"
printf 'Agent port: 8443 (TLS)\n'
printf '%s\n' 'When your node is ready, post in #92 on the Bittensor Discord. We will tell you how to send these details and the node IP privately. Do not post the IP publicly.'
