"""Offline host diagnosis and the dry-run onboarding graph."""
from __future__ import annotations

import json
import re
import urllib.error
import ipaddress
import os
import urllib.request

from . import descriptor, state, sysprobe
from .cli import add_common
from .models import RAM_TOLERANCE
from .result import Result

DOCKER_DOC = 'https://docs.docker.com/engine/install/'
TARFILE_MESSAGE = 'This Python lacks tarfile extraction filters, which the rehearsal needs to unpack the chain image safely.'
TARFILE_FIX = 'Use Python 3.10.12+, 3.11.4+ or 3.12+ (Ubuntu 22.04+ or Debian 13 ship one) and run reaxctl with it, for example python3.12 ./reaxctl install.'
NVIDIA_DOC = 'https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html'


HF_API = 'https://huggingface.co/api/models/'


def hf_token_present(environ=None, home=None):
    """Whether a Hugging Face token is configured; the value is never read into any output."""
    environ = os.environ if environ is None else environ
    if environ.get('HF_TOKEN') or environ.get('HUGGING_FACE_HUB_TOKEN'):
        return True
    root = environ.get('HF_HOME') or os.path.join(str(home or os.path.expanduser('~')), '.cache', 'huggingface')
    return os.path.isfile(os.path.join(root, 'token'))


def hf_gate_status(weights, check_network, opener=None):
    """Token presence and, when asked, whether the pinned gated revision is accessible with it."""
    info = {'gated': bool(weights.get('gated')), 'token_present': hf_token_present(), 'checked': False, 'accessible': None}
    if not (check_network and info['gated']):
        return info
    token = os.environ.get('HF_TOKEN') or os.environ.get('HUGGING_FACE_HUB_TOKEN')
    if not token:
        try:
            with open(os.path.join(os.environ.get('HF_HOME') or os.path.join(os.path.expanduser('~'), '.cache', 'huggingface'), 'token')) as handle:
                token = handle.read(512).strip()
        except OSError:
            pass
    request = urllib.request.Request(HF_API + weights['repo'] + '/revision/' + weights['revision'], method='GET')
    if token:
        request.add_header('Authorization', 'Bearer ' + token)
    info['checked'] = True
    try:
        with (opener or urllib.request.urlopen)(request, timeout=5) as response:
            info['accessible'] = 200 <= response.status < 300
    except urllib.error.HTTPError as exc:
        info['accessible'] = False if exc.code in (401, 403, 404) else None
    except (OSError, ValueError):
        info['accessible'] = None
    return info


def confidential_compute(call):
    """nvidia-smi conf-compute -f prints 'CC status: ON' on confidential-compute GPUs."""
    result = call(['nvidia-smi', 'conf-compute', '-f'])
    if result['returncode'] != 0:
        return {'checked': False, 'on': None}
    return {'checked': True, 'on': bool(re.search(r'\bON\b', result['stdout']))}


def unmeasured_gpus(pool, gpus):
    if (pool.get('runtime') or {}).get('contract') == 'mammoth-reference/1':
        return sorted({gpu['name'] for gpu in gpus if 'rtx pro 6000' not in gpu['name'].lower() or 'server edition' not in gpu['name'].lower()})
    tokens = pool['gpu'].get('unmeasured') or []
    return sorted({gpu['name'] for gpu in gpus if any(t.lower() in gpu['name'].lower() for t in tokens)})


def pool_host_reason(pool, host):
    """Why this pool cannot run on the host's OS/architecture, or None."""
    arch = sysprobe.normalized_arch(host['arch'])
    archs = pool.get('arch', ['x86_64'])
    if host['os'] not in ('linux', 'wsl2') or arch not in archs:
        if archs == ['x86_64']:
            return 'Linux x86_64 or WSL2 is required.'
        return 'Linux on {} is required.'.format(' or '.join(archs))
    if pool.get('accelerator', 'nvidia') == 'nvidia' and arch == 'aarch64' and not (pool.get('jetson') and host.get('jetson')):
        return 'NVIDIA pools on aarch64 need a Jetson Orin with JetPack 6 (L4T R36+).'
    return None


def diagnose(args, probe=None, host=None, release=None):
    probe = probe or sysprobe.run
    release = release or descriptor.load(args, fetch=True)
    config = state.load_config(args)
    host = host or sysprobe.facts(state.home(args), config.get('miner_port', 8091))
    blockers, warnings, gpus = [], [], []
    mode = state.mode(args)
    jetson = host.get('jetson')
    pools = release['pools']
    selected_id = getattr(args, 'pool', None) or config.get('pool') or 's1-fast'
    accel = lambda pool: pool.get('accelerator', 'nvidia')
    is_active = lambda pool: selected_id == pool['id']
    selected = next((p for p in pools if p['id'] == selected_id), None)
    # Host-wide blockers (GPU, driver, toolkit, OS, size) describe the selected pool only (default s1-fast): s1-pro, s1-lite and s1-cpu must not block hosts that mine another pool.
    target = [p for p in pools if is_active(p)]
    needs_nvidia = any(accel(p) == 'nvidia' for p in target)

    def block(key, message, fix):
        blockers.append({'id': key, 'message': message, 'fix': fix})

    def call(cmd):
        return probe(cmd, timeout=10)  # a cold nvidia-smi or docker CLI can take several seconds

    smi = call(['nvidia-smi', '--query-gpu=name,memory.total,driver_version', '--format=csv,noheader,nounits'])
    if smi['returncode'] == 0:
        for line in smi['stdout'].splitlines():
            fields = [part.strip() for part in line.split(',')]
            try:
                name, memory, driver = fields
                major = int(driver.split('.')[0])
                gpus.append({'name': name, 'vendor': 'NVIDIA', 'vram_gb': float(memory) / 1024,
                             'driver_version': driver, 'driver_ok': major >= 580})
            except (ValueError, IndexError):
                warnings.append('Could not parse one nvidia-smi GPU row.')
    if jetson:
        # Jetson has unified memory: the GPU can use system RAM, and the "driver" is the L4T release of JetPack.
        l4t = jetson.get('l4t')
        try:
            l4t_ok = bool(l4t) and int(str(l4t).split('.')[0]) >= 36
        except ValueError:
            l4t_ok = False
        gpus = [{'name': jetson.get('model') or 'NVIDIA Jetson', 'vendor': 'NVIDIA', 'vram_gb': host.get('ram_gb'),
                 'driver_version': 'L4T ' + str(l4t) if l4t else None, 'driver_ok': l4t_ok, 'jetson': True}]
    if not gpus:
        pci = call(['lspci'])
        for line in pci['stdout'].splitlines():
            if re.search(r'VGA|3D controller|Display controller', line, re.I):
                vendor = 'AMD' if re.search(r'\bAMD\b|Radeon|\bATI\b', line, re.I) else 'NVIDIA' if 'NVIDIA' in line else 'unknown'
                gpus.append({'name': line, 'vendor': vendor, 'vram_gb': None, 'driver_version': None, 'driver_ok': False})
        if host['os'] == 'macos' and host['arch'] in ('arm64', 'aarch64'):
            gpus.append({'name': 'Apple GPU', 'vendor': 'Apple', 'vram_gb': None, 'driver_version': None, 'driver_ok': False})
    if not needs_nvidia:
        pass
    elif not any(gpu['vendor'] == 'NVIDIA' and gpu['vram_gb'] is not None for gpu in gpus):
        block('gpu', 'No usable NVIDIA GPU detected; AMD and Apple GPUs are unsupported for mining.', 'Use a Linux machine with an NVIDIA GPU and driver R580+ (a Mac or AMD machine can only act as a controller): https://www.nvidia.com/en-us/drivers/')
    elif any(not gpu['driver_ok'] for gpu in gpus if gpu['vendor'] == 'NVIDIA'):
        if jetson:
            block('driver', 'JetPack 6 (L4T R36 or newer) is required on Jetson.', 'Flash JetPack 6 or newer: https://developer.nvidia.com/embedded/jetpack')
        else:
            block('driver', 'NVIDIA driver R580 or newer is required for CUDA 13.', 'Install an R580+ driver using https://www.nvidia.com/en-us/drivers/')
    unsupported = [reason for reason in (pool_host_reason(p, host) for p in target) if reason]
    if unsupported:
        if all(accel(p) == 'nvidia' and p.get('arch', ['x86_64']) == ['x86_64'] for p in target):
            block('os', 'Real mining requires Linux x86_64 or WSL2 with NVIDIA passthrough.', 'Mine on Linux x86_64 (or WSL2 with an NVIDIA GPU). WSL: https://docs.nvidia.com/cuda/wsl-user-guide/index.html')
        else:
            block('os', 'Real mining requires a supported OS and CPU architecture for the selected pool. ' + unsupported[0], 'Use Linux on x86_64 or aarch64 for CPU pools; Jetson Orin (JetPack 6) or x86_64 for the small-GPU pool.')
    version = call(['docker', '--version'])
    info = call(['docker', 'info', '--format', '{{json .}}'])
    compose = call(['docker', 'compose', 'version'])
    info_data = {}
    if info['returncode'] == 0:
        try:
            info_data = json.loads(info['stdout'])
        except ValueError:
            warnings.append('Docker info was not valid JSON; NVIDIA runtime could not be verified.')
    runtimes = list(info_data.get('Runtimes') or {}) if isinstance(info_data, dict) else []  # docker prints "Runtimes": null when the daemon is unreachable
    docker = {'client': version['returncode'] == 0, 'daemon_reachable': info['returncode'] == 0,
              'in_group': 'docker' in host.get('groups', []), 'compose': compose['returncode'] == 0,
              'runtimes': runtimes, 'nvidia_runtime': 'nvidia' in runtimes}
    if not docker['client']:
        block('docker_client', 'Docker Engine is not installed.', 'Install Docker Engine for your distro: ' + DOCKER_DOC)
    elif not docker['daemon_reachable']:
        denied = 'permission denied' in (info['stderr'] + info['stdout']).lower()
        fix = ('Grant this user Docker access, then log out and back in: https://docs.docker.com/engine/install/linux-postinstall/' if denied else 'Start Docker Engine and check its daemon: ' + DOCKER_DOC)
        block('docker_daemon', 'Docker daemon access denied.' if denied else 'Docker daemon is unreachable.', fix)
    server_version = info_data.get('ServerVersion') if isinstance(info_data, dict) else None
    docker['server_version'] = server_version
    if docker['daemon_reachable'] and isinstance(server_version, str):
        from .cmd_install import DOCKER_FLOOR_TEXT, docker_loopback_safe
        if not docker_loopback_safe(server_version):
            warnings.append('Docker Engine {} is older than {}: portfolio models (packaged runtimes) will not install. Engines 28.2.0 to 28.3.2 can expose loopback-only ports after a firewalld reload (CVE-2025-54388); update Docker Engine: {}'.format(server_version, DOCKER_FLOOR_TEXT, DOCKER_DOC))
    if not docker['compose']:
        block('compose', 'Docker Compose plugin is unavailable.', 'Install the Compose plugin: https://docs.docker.com/compose/install/linux/')
    toolkit = call(['nvidia-container-cli', '--version'])
    toolkit_ok = toolkit['returncode'] == 0 or docker['nvidia_runtime']
    if needs_nvidia and (not toolkit_ok or not docker['nvidia_runtime']):
        block('toolkit', 'NVIDIA container runtime is not configured.', 'Install NVIDIA Container Toolkit for your distro and configure Docker: ' + NVIDIA_DOC)
    ntp = call(['timedatectl', 'show', '-p', 'NTPSynchronized', '--value'])
    ntp_ok = ntp['returncode'] == 0 and ntp['stdout'].strip().lower() in ('yes', 'true', 'ntpsynchronized=yes')
    ntp_known = ntp['returncode'] == 0
    if not ntp_ok:
        chrony = call(['chronyc', 'tracking'])
        ntp_known = ntp_known or chrony['returncode'] == 0
        ntp_ok = chrony['returncode'] == 0 and bool(re.search(r'Leap status\s*:\s*Normal', chrony['stdout']))
    if not ntp_ok and not ntp_known:
        warnings.append('Clock synchronization could not be checked here (no timedatectl or chrony, typical in containers). Make sure the host clock is synchronized: validators reject requests with more than a few seconds of skew.')
    elif not ntp_ok:
        block('ntp', 'Clock synchronization could not be verified.', 'Enable your OS time synchronization service; on Linux use timedatectl set-ntp true or configure chrony: https://chrony-project.org/documentation.html')
    if not host['miner_port_free']:
        block('miner_port', 'The configured miner port is in use.', 'Stop the conflicting listener or choose a free miner_port in config.json; keep sidecar ports private.')
    req = release['requirements']
    def need(pool, key):
        """(nominal minimum, minimum the host must reach) for cpu_cores/ram_gb; per-pool overrides win over the global requirement."""
        override = pool.get('min_' + key if key == 'ram_gb' else 'min_cpu_cores')
        nominal = req[key] if override is None else override
        return nominal, nominal * (RAM_TOLERANCE if key == 'ram_gb' else 1)
    for key, label in [('cpu_cores', 'CPU cores'), ('ram_gb', 'RAM GB')]:
        minimum = max([need(p, key) for p in target] or [need({}, key)], key=lambda pair: pair[1])
        if host.get(key) is None or host[key] < minimum[1]:
            block(key, 'Mining requires at least {} {}.'.format(minimum[0], label), 'Use a host with the required capacity.')
    python_version = tuple(int(x) for x in host['python_version'].split('.')[:2])
    python_min = tuple(int(x) for x in req['python_min'].split('.')[:2])
    rehearsal = python_version >= python_min
    if not rehearsal:
        block('python', 'The rehearsal requires Python ' + req['python_min'] + ' or newer.', 'Install the required Python version: https://www.python.org/downloads/')
    elif not host.get('python_venv', True):
        rehearsal = False
        block('python_venv', 'Python venv support (ensurepip) is missing; install cannot create the tool environment.', 'On Debian/Ubuntu run: sudo apt-get install -y python3-venv')
    elif not host.get('python_tar_filter', True):
        rehearsal = False
        block('python_tarfile', TARFILE_MESSAGE, TARFILE_FIX)
    eligible, fits = [], {}
    if selected and selected.get('dev_only') and mode == 'mainnet':
        block('dev_pool_mainnet', selected['id'] + ' is a development-network pool and cannot be used on mainnet.', 'Use --mode localnet or testnet, or select a launch pool such as s1-fast.')
    placeholders = descriptor.placeholder_digests(release)
    if placeholders:
        warnings.append('This release descriptor still has placeholder image digests (' + ', '.join(placeholders) + '); it is a release candidate in preparation. Do not use it for real mining.')
    cc = {'checked': False, 'on': None}
    hf_gate = None
    for pool in pools:
        active = is_active(pool)
        gpu_req = pool['gpu']
        reasons = []
        host_reason = pool_host_reason(pool, host)
        if accel(pool) == 'nvidia':
            fitting = [gpu for gpu in gpus if gpu['vendor'].lower() == gpu_req['vendor'].lower() and gpu['driver_ok'] and gpu['vram_gb'] is not None and gpu['vram_gb'] >= gpu_req['min_vram_gb'] - 1 and (gpu_req.get('max_vram_gb') is None or gpu['vram_gb'] <= gpu_req['max_vram_gb'])]
            if len(fitting) < gpu_req['count']:
                reasons.append('Requires {} {} GPU(s) with {} GB VRAM and {}.'.format(gpu_req['count'], gpu_req['vendor'], gpu_req['min_vram_gb'], 'JetPack 6 (L4T R36+)' if pool.get('jetson') and jetson else 'R580+ driver'))
                if pool in target:
                    block('gpu_capacity_' + pool['id'], reasons[-1], 'Select a pool matching your GPU capacity; supported hardware is listed in the release descriptor.')
            # a '24 GB' card reports ~23.99 GiB, so only warn well below the nominal size
            elif pool in target and any(gpu['vram_gb'] < gpu_req['min_vram_gb'] * 0.97 for gpu in fitting) and not jetson:
                warnings.append(pool['id'] + ': usable VRAM is slightly below the nominal minimum; accepted within 1 GB tolerance.')
            if active and pool['id'] == 's1-pro':
                unmeasured = unmeasured_gpus(pool, gpus if (pool.get('runtime') or {}).get('contract') else fitting)
                if unmeasured:
                    warnings.append('s1-pro: ' + ', '.join(unmeasured) + ' has not been measured bit-identical to the reference ('
                                    + (gpu_req.get('unmeasured_note') or 'run reaxctl selfcheck before committing') + ' Run reaxctl selfcheck before committing on chain.')
                cc = confidential_compute(call)
                if cc['on'] and (pool.get('runtime') or {}).get('cc_fix_env'):
                    warnings.append('s1-pro: confidential-compute mode is ON on this GPU. Without the UVA fix vLLM returns garbage; install with reaxctl install --pool s1-pro --cc-fix (sets REAX_VLLM_DISABLE_UVA=1 and mounts runtimes/vllm-ccfix from a reviewed subnet checkout).')
                hf_gate = hf_gate_status(pool['weights'], getattr(args, 'check_hf', False))
                if hf_gate['gated'] and not hf_gate['token_present']:
                    warnings.append('s1-pro: no Hugging Face token found. The weights are gated: accept the gate for ' + pool['weights']['repo'] + ' with your own account at https://huggingface.co/' + pool['weights']['repo'] + ' and run hf auth login (reaxctl never reads or prints the token).')
                elif hf_gate['checked'] and hf_gate['accessible'] is False:
                    warnings.append('s1-pro: the pinned weights revision is not accessible with your Hugging Face token; accept the gate at https://huggingface.co/' + pool['weights']['repo'] + ' with the same account.')
        if host_reason:
            reasons.append(host_reason)
        resources = True
        for key, label in [('cpu_cores', 'CPU cores'), ('ram_gb', 'GB RAM')]:
            nominal, floor = need(pool, key)
            if host.get(key) is None or host[key] < floor:
                resources = False
                if pool.get('min_' + key if key == 'ram_gb' else 'min_cpu_cores') is not None:
                    reasons.append('Requires at least {} {}.'.format(nominal, label))
        if host['disk_free_gb'] < req['disk_gb'][pool['id']]:
            reasons.append('Insufficient free disk space for this pool.')
            if pool in target:
                block('disk_' + pool['id'], reasons[-1], 'Free space in REAX_HOME or select a larger disk; {} GB required.'.format(req['disk_gb'][pool['id']]))
        hardware_ok = not reasons
        fits[pool['id']] = hardware_ok and resources
        if pool.get('dev_only'):
            if mode == 'mainnet':
                reasons.append('Development networks only (localnet/testnet); not available on mainnet.')
            elif hardware_ok and not active:
                reasons.append('Development-network pool; select it with --pool {} to use it.'.format(pool['id']))
        eligible.append({'id': pool['id'], 'ok': not reasons, 'hardware_ok': hardware_ok, 'enabled_at_launch': descriptor.pool_enabled(pool),
                         'dev_only': bool(pool.get('dev_only')), 'tier': pool.get('tier', 'gpu'),
                         'reasons': reasons if active or pool.get('dev_only') else ['Not the selected pool; listed for reference.']})
    recommended = next((i for i in ('s1-fast', 's1-lite', 's1-cpu')
                        if fits.get(i)
                        and next(p for p in pools if p['id'] == i).get('status') != 'retired'
                        and not (mode == 'mainnet' and next(p for p in pools if p['id'] == i).get('dev_only'))), None)
    available = any(item['ok'] for item in eligible if item['id'] in {p['id'] for p in target})  # a no-GPU host must not look ready just because s1-cpu fits
    common_blockers = [item for item in blockers if not item['id'].startswith(('disk_', 'gpu_capacity_'))]
    launch_pools = {pool['id'] for pool in release['pools'] if descriptor.pool_enabled(pool)}
    ready = any(pool['ok'] and pool['id'] in launch_pools and pool['id'] in {p['id'] for p in target} for pool in eligible) and not common_blockers and release['status']['live'] and release['status']['netuid'] is not None and release['images']['public']
    source_ok = bool(os.environ.get('REAX_SOURCE_DIR')) or bool(release['source'].get('public'))
    data = dict(host, jetson=jetson, recommended_pool=recommended, gpus=gpus, docker=docker, nvidia_container_toolkit=toolkit_ok, ntp_synchronized=ntp_ok,
                eligible_pools=eligible, rehearsal_capable=rehearsal, rehearsal_possible=bool(rehearsal and source_ok), rehearsal_source_available=source_ok, real_mining_possible=bool(ready), blockers=blockers,
                mode_default='localnet', huggingface={'checked': False, 'reachable': None}, public_ip=None,
                confidential_compute=cc, hf_gate=hf_gate, placeholder_digests=placeholders)
    if getattr(args, 'probe_ip', False):
        for endpoint, key in [('https://api.ipify.org', 'public_ip'), ('https://huggingface.co', 'huggingface')]:
            try:
                with urllib.request.urlopen(endpoint, timeout=1) as response:
                    value = response.read(128).decode().strip()
                data[key] = str(ipaddress.ip_address(value)) if key == 'public_ip' else {'checked': True, 'reachable': True}
            except (OSError, ValueError):
                warnings.append('Network probe failed: ' + endpoint)
                if key == 'huggingface':
                    data[key] = {'checked': True, 'reachable': False}
    warnings.extend(item['message'] + ' Fix: ' + item['fix'] for item in blockers)
    if rehearsal and source_ok:
        summary, nxt = 'Localnet rehearsal is possible; see mining requirements.', {'command': 'reaxctl plan --mode localnet', 'why': 'Review the rehearsal steps.'}
    elif rehearsal:
        summary = 'Host checked. The free rehearsal needs the REAX source, which the release descriptor does not yet mark as available.'
        nxt = {'command': 'reaxctl plan', 'why': 'Review what you can prepare today.'}
    else:
        summary, nxt = 'Host requirements checked.', {'command': 'reaxctl plan', 'why': 'Review the setup steps.'}
    return Result('doctor', status='ok' if rehearsal or available else 'blocked', summary=summary, data=data, warnings=warnings, next=[nxt])


def step_graph(mode='localnet', pool='s1-fast', live=False, unavailable=None):
    entries = [('doctor', 'agent', 'none', True, 'reaxctl doctor'),
               ('choose-mode', 'agent', 'none', True, 'reaxctl plan --mode ' + mode),
               ('install', 'agent', 'none', True, 'reaxctl install --pool ' + pool + ' --mode ' + mode),
               ('selfcheck', 'agent', 'none', True, 'reaxctl selfcheck'),
               ('hotkey', 'agent', 'none', False, 'reaxctl wallet hotkey'),
               ('coldkey', 'human', 'none', False, None),
               ('coldkeypub', 'agent', 'none', True, 'reaxctl wallet coldkeypub --ss58 <public-address>'),
               ('register', 'agent' if mode == 'localnet' else 'human', 'none' if mode == 'localnet' else 'tao', False, 'reaxctl register --mode ' + mode),
               ('start', 'agent', 'none', True, 'reaxctl start'),
               ('verify', 'agent', 'none', True, 'reaxctl verify'),
               ('service', 'agent', 'none', True, 'reaxctl service install'),
               ('update-timer', 'agent', 'none', True, 'reaxctl update timer install')]
    steps = []
    for ident, who, cost, reversible, command in entries:
        if mode == 'localnet' and ident in ('selfcheck', 'coldkey', 'coldkeypub'):
            continue
        item = {'id': ident, 'who': who, 'cost': {'kind': cost, 'note': 'Test TAO only.' if ident == 'register' and mode == 'localnet' else 'The registration page shows the live fee; you approve in your own wallet' if cost == 'tao' else 'No payment by reaxctl.'}, 'reversible': reversible, 'command': command}
        if ident == 'coldkey':
            item['instructions'] = 'Create the coldkey in Talisman or btcli on another machine; never paste its recovery phrase here.'
        if mode != 'localnet' and (not live or unavailable) and ident not in ('doctor', 'choose-mode'):
            item['blocked'] = unavailable or 'launching_soon'
        steps.append(item)
    return steps


def plan(args):
    release = descriptor.load(args, fetch=True)
    chosen = state.mode(args)
    pool = getattr(args, 'pool', None) or state.load_config(args).get('pool', 's1-fast')
    if pool not in [p['id'] for p in release['pools']]:
        return Result('plan', status='error', summary='Unknown pool.', exit_code=2)
    diagnosis = diagnose(args, release=release)
    def graph(mode):
        selected = next(p for p in release['pools'] if p['id'] == pool)
        reason = None
        if release['status']['live']:
            if release['status']['testnet_netuid' if mode == 'testnet' else 'netuid'] is None:
                reason = 'network_unavailable'
            elif not descriptor.pool_enabled(selected):
                reason = 'pool_disabled'
        return step_graph(mode, pool, release['status']['live'], reason)
    return Result('plan', summary='Review the ordered setup steps before making changes.',
                  data={'mode': chosen, 'pool': pool, 'steps': graph(chosen),
                        'mainnet_steps': graph('mainnet'), 'doctor': diagnosis.data},
                  warnings=['Rewards are variable subnet emissions; can be zero.'],
                  next=[{'command': 'reaxctl install --pool ' + pool + ' --mode ' + chosen, 'why': 'Prepare the selected mode.'}])


def register(sub):
    parser = sub.add_parser('doctor'); add_common(parser)
    parser.add_argument('--probe-ip', action='store_true')
    parser.add_argument('--check-hf', action='store_true', help='check pinned weights access only when the descriptor marks them gated')
    parser.add_argument('--pool', default=None)
    parser.set_defaults(func=diagnose)
    parser = sub.add_parser('plan'); add_common(parser)
    parser.add_argument('--pool', default=None)
    parser.set_defaults(func=plan)
