#!/usr/bin/env bash
# Install the T1 guest stack from a reviewed checkout.
set +x
set -euo pipefail
umask 077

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
  if grep -Eiq '^[[:space:]]*\[[[:space:]]*Interface[[:space:]]*\]|\bPrivateKey\b' <<< "$wg_config"; then
    die 'WireGuard template must contain neither [Interface] nor PrivateKey'
  elif [[ $? != 1 ]]; then
    die 'Could not validate WireGuard template'
  fi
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

run install -d -o root -g root -m 0700 "$agent_dir" "$src_dir"
if [[ $tee_source != "$src_dir" ]]; then
  run cp -R --remove-destination -- "$tee_source/." "$src_dir/"
fi
if [[ $no_start == 1 ]]; then
  export SN92_ENABLE_EGRESS_LOCK=0
fi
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
run install -m 0644 "$src_dir/agent/sn92-attest.service" "$agent_unit"

# This runs the installed sn92-gpu-check and lets the boot chain reuse its readiness result.
run systemctl start sn92-gpu-check.service
if [[ $no_start == 0 ]]; then
  run env SN92_DRY_RUN="$dry" "$src_dir/guest/sn92-enable"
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
