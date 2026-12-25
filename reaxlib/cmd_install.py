"""Installation and shared runtime adapters; no external imports on the CLI path."""
import json
import os
import re
import pathlib
import secrets
import shutil
import subprocess
import sys
import tarfile
import time
from .cli import add_common
from .result import Result
from .descriptor import PLACEHOLDER_DIGEST, pool_enabled


def runner(cmd, timeout=120, env=None, spawn=False, log=None, foreground=False):
    """The sole subprocess boundary, replaceable by tests."""
    try:
        from .state import child_env
        env = dict(child_env(env), HF_HUB_DISABLE_TELEMETRY='1', DO_NOT_TRACK='1', PIP_DISABLE_PIP_VERSION_CHECK='1', GIT_TERMINAL_PROMPT='0')
        if spawn:
            return subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, start_new_session=True)
        p = subprocess.run(cmd, env=env, timeout=timeout, stdin=subprocess.DEVNULL,
                           stdout=sys.stderr if foreground else subprocess.PIPE,
                           stderr=sys.stderr if foreground else subprocess.PIPE, universal_newlines=True)
        return p.returncode, p.stdout or '', p.stderr or ''
    except (OSError, subprocess.TimeoutExpired) as e:
        return 13, '', str(e)


def detail(err):
    """Last stderr line of a failed tool, bounded and with tokens masked."""
    lines = err.strip().splitlines() or ['']
    line = next((x for x in reversed(lines) if x.lower().startswith(('fatal:', 'error:'))), lines[-1])
    line = re.sub(r'(hf_|gh[opsur]_|github_pat_)[A-Za-z0-9_]{8,}', r'\1***', line)
    line = re.sub(r'://[^/@\s]+@', '://***@', line)  # credentials embedded in a URL
    line = re.sub(r'(?i)\b(bearer|basic)\s+\S+', r'\1 ***', line)
    return re.sub(r'(?i)(authorization:)\s+(?!bearer\b|basic\b)\S+', r'\1 ***', line)[:300]


def home_of(args):
    from .state import home
    return home(args)


def read_config(home):
    try:
        from .state import read_config as read
        return read(home)
    except ImportError:
        p = home / 'config.json'
        return json.loads(p.read_text()) if p.exists() else {}


def write_config(home, value):
    try:
        from .state import write_config as write
        return write(home, value)
    except ImportError:
        write_json(home / 'config.json', value)


def write_json(path, value):
    from .state import write_json as atomic_write
    atomic_write(path, value)


def mark(home, name, info):
    try:
        from .state import mark_step
        mark_step(home, name, info)
    except ImportError:
        p = home / 'state.json'
        s = json.loads(p.read_text()) if p.exists() else {}
        s.setdefault('steps', {})[name] = {'at': time.time(), 'info': info}
        write_json(p, s)


def descriptor(home):
    try:
        from .descriptor import load
        return load(home, fetch=True)
    except ImportError:
        p = home / 'releases/current.json'
        if not p.exists():
            p = pathlib.Path(__file__).resolve().parent.parent / 'releases/current.json'
        return json.loads(p.read_text())


def human(command, action, why, steps, link=None):
    return Result(command, 'needs_human', action, needs_human={
        'action': action, 'why': why, 'steps': steps,
        'cost': {'kind': 'none', 'note': 'No payment is performed by reaxctl.'}, 'link': link})


def pool_of(d, name):
    """A legacy pool, or a pool-shaped view of a `models[]` entry (reaxlib/models.py)."""
    found = next((p for p in d['pools'] if p['id'] == name), None)
    if found is None and d.get('models'):
        from .models import pool_view
        found = pool_view(d, name)
    return found


def gate(d, mode, confirm=False):
    status = d['status']
    uid = status.get('testnet_netuid') if mode == 'testnet' else status.get('netuid')
    if mode != 'localnet' and (not status.get('live') or uid is None):
        return Result('install', 'blocked', 'The release descriptor does not mark REAX as live. Real-network modes require live status and their own configured netuid.', exit_code=12,
                      next=[{'command': 'reaxctl plan', 'why': 'Review what you can prepare today.'}])
    if mode == 'mainnet' and not confirm:
        return human('install', 'Confirm the mainnet setup.', 'A human-approved mainnet flow is required.',
                     ['Repeat install with --confirm-mainnet after human approval.'])


def prepare_source(home, d):
    from .descriptor import validate
    validate(d)
    provided = os.environ.get('REAX_SOURCE_DIR') or read_config(home).get('source_dir')
    if provided:
        source = pathlib.Path(provided).expanduser().resolve()
        if not (source / 'scripts/localnet/start.sh').is_file():
            return None, Result('install', 'blocked', 'REAX_SOURCE_DIR is not a subnet checkout.', exit_code=10)
        if not d['source'].get('public'):
            return source, None
        if not (source / '.git').exists():
            return None, Result('install', 'blocked', 'Public source override needs a verifiable Git checkout.', exit_code=10)
    elif not d['source'].get('public'):
        return None, Result('install', 'blocked', 'The release descriptor does not mark the source as available; provide REAX_SOURCE_DIR for rehearsal.', exit_code=12)
    else:
        source = home / 'source'
    if not (source / '.git').exists():
        rc, _, err = runner(['git', 'clone', '--no-checkout', '--', d['source']['git'], str(source)], timeout=300)
        if rc:
            return None, Result('install', 'error', 'Source download failed.', data={'detail': detail(err)}, exit_code=13)
    rc, origin, _ = runner(['git', '-C', str(source), 'config', '--get', 'remote.origin.url'])  # raw value: `remote get-url` applies insteadOf rewrites
    if rc or origin.strip() != d['source']['git']:
        return None, Result('install', 'blocked', 'Existing source origin differs from descriptor.', exit_code=10)
    rc, _, err = runner(['git', '-C', str(source), 'fetch', '--tags', 'origin'])
    if rc:
        return None, Result('install', 'error', 'Source tag fetch failed.', data={'detail': detail(err)}, exit_code=13)
    rc, _, err = runner(['git', '-C', str(source), 'checkout', '--detach', d['source']['ref'], '--'])
    if rc:
        return None, Result('install', 'error', 'Pinned source checkout failed.', data={'detail': detail(err)}, exit_code=13)
    if d['source'].get('commit'):
        rc, commit, _ = runner(['git', '-C', str(source), 'rev-parse', 'HEAD'])
        if rc or commit.strip().lower() != d['source']['commit'].lower():
            return None, Result('install', 'blocked', 'Checked-out source commit differs from descriptor.', exit_code=10)
    return source, None


def prepare_tools(home, d):
    from .descriptor import validate
    validate(d)
    py = home / 'venv/bin/python'
    # A venv created without ensurepip has a python but no pip; recreate it once venv support exists.
    if not py.exists() or not (home / 'venv/bin/pip').exists():
        if (home / 'venv').is_symlink():  # never empty a directory the kit does not own
            return Result('install', 'blocked', '{} is a symlink; remove it and retry install.'.format(home / 'venv'), exit_code=10)
        rc, _, _ = runner([sys.executable, '-I', '-m', 'venv', '--clear', str(home / 'venv')])
        if rc:
            return Result('install', 'blocked', 'Python venv support is missing. On Debian/Ubuntu run: sudo apt-get install -y python3-venv, then retry install.', exit_code=10)
    specs = [k + (v if v.startswith(('=', '<', '>', '~', '!')) else '==' + v) for k, v in d.get('tools', {}).items()]
    # pip's resolver verifies descriptor constraints even when the venv predates this tool.
    check = "import importlib.metadata as m; from packaging.requirements import Requirement; import sys; rs=[Requirement(x) for x in sys.argv[1:]]; sys.exit(0 if all(m.version(r.name) in r.specifier for r in rs) else 1)"
    rc, _, _ = runner([str(py), '-I', '-c', check] + specs)
    if rc:
        rc, _, err = runner([str(py), '-I', '-m', 'pip', '--isolated', 'install', '--index-url', 'https://pypi.org/simple'] + specs, timeout=900)
        if rc:
            return Result('install', 'error', 'Pinned tool installation failed; retry install.', data={'detail': detail(err)}, exit_code=13)
    mark(home, 'tools', {'requirements': specs})


CCFIX_MOUNT = '/opt/reax-ccfix'


def pool_ccfix(pool, config):
    """True when the confidential-compute UVA fix is requested and this pool's descriptor defines it."""
    return bool(config.get('cc_fix') and config.get('ccfix_dir') and (pool.get('runtime') or {}).get('cc_fix_env'))


def pool_runtime_env(pool, config):
    """Extra runtime sidecar environment from the descriptor (deterministic flags, optional CC fix)."""
    runtime = pool.get('runtime') or {}
    env = dict(runtime.get('env') or {})
    if pool_ccfix(pool, config):
        env.update(runtime['cc_fix_env'])
        env['PYTHONPATH'] = CCFIX_MOUNT
    for key, value in env.items():
        if not re.fullmatch(r'[A-Z][A-Z0-9_]*', key) or not re.fullmatch(r'[A-Za-z0-9_./:-]*', str(value)):
            raise ValueError('invalid runtime environment in descriptor')
    return env


def image_ref(d, key):
    images = d['images']
    digest = (images.get('digests') or {}).get(key)
    if digest and not PLACEHOLDER_DIGEST.fullmatch(digest):
        return images[key] + '@' + digest
    return images[key] + ':' + (images.get('tag') or d['release_id'])


SIDECAR_PORTS = (8101, 8102, 8103, 8104, 8000)
GGUF_POOLS = ('s1-lite', 's1-cpu')


def weights_dir(home, pool):
    if (pool.get('runtime') or {}).get('contract') or pool.get('catalog'):
        return home / 'weights' / pool['id'] / pool['weights']['revision']
    return home / 'weights' / pool['id']


def packaged_cache(home, pool):
    return home / 'weights' / pool['id'] / 'packaged'


def packaged_items(pool):
    weights = pool['weights']
    return [weights] + list(weights.get('dependencies') or [])


def runtime_locks(home, pool):
    """(host file, container path) of the lock file the packaged runtime opens in each weights revision.

    The image's runtime.py takes an flock on <cache>/<cache_id>/<revision>/.runtime.lock before it
    verifies the files, so it needs that one file writable; everything else under /weights stays read-only."""
    root = packaged_cache(home, pool)
    return [(root / item['cache_id'] / item['revision'] / '.runtime.lock',
             '/weights/' + item['cache_id'] + '/' + item['revision'] + '/.runtime.lock') for item in packaged_items(pool)]


def ensure_lock_file(path):
    """Create an empty regular lock file (never through a symbolic link); return False if the path is unusable."""
    import stat
    try:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0), 0o644)
    except OSError:
        return False
    try:
        return stat.S_ISREG(os.fstat(fd).st_mode)
    finally:
        os.close(fd)


def verified_configs(runtime):
    import hashlib
    name = runtime.get('configs')
    if name != 'rtx-pro-6000-blackwell-server':
        raise ValueError('Unknown pinned FLA configs; update the kit.')
    directory = pathlib.Path(__file__).resolve().parent.parent / 'configs' / name
    sums = directory / 'SHA256SUMS'
    if not sums.is_file() or sums.is_symlink():
        raise ValueError('Pinned FLA configs missing; reinstall kit 0.1.9 or newer.')
    if hashlib.sha256(sums.read_bytes()).hexdigest() != '2afd76102700d3a26673cd4bcc4372bbf8cf0bc548580aa5da6b4560eab0fc9d':
        raise ValueError('Pinned FLA checksum list differs; reinstall the kit.')
    for line in sums.read_text().splitlines():
        digest, filename = line.split()
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', filename) or filename in ('.', '..'):
            raise ValueError('Invalid pinned FLA config filename.')
        path = directory / filename
        if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError('Pinned FLA config checksum failed; reinstall the kit.')
    return directory


def runtime_image_key(pool, jetson=False):
    base = pool['id'].replace('-', '_') + '_runtime'
    return base + '_jetson' if jetson and pool.get('jetson') else base


def render(home, d, config, source=None, path=None, env_path=None):
    from .descriptor import validate
    from .models import PACKAGED_RUNTIME
    validate(d)
    pool = pool_of(d, config['pool'])
    packaged = (pool.get('runtime') or {}).get('contract') == PACKAGED_RUNTIME
    q = lambda value: json.dumps(str(value).replace("$", "$$"))  # JSON quoted scalars are valid YAML scalars.
    on_jetson = bool(config.get('jetson')) and bool(pool.get('jetson'))
    key = runtime_image_key(pool, on_jetson)
    gguf = pool['id'] in GGUF_POOLS
    nvidia = pool.get('accelerator', 'nvidia') == 'nvidia'
    private = not d['images'].get('public')
    uid = '{}:{}'.format(os.getuid(), os.getgid())
    token = str(home / 'secrets/runtime-token')
    wallet = pathlib.Path(os.environ.get('REAX_WALLET_DIR') or config.get('wallet_path', '~/.bittensor/wallets')).expanduser() / config.get('wallet_name', 'reax')
    hotkey = config.get('hotkey_name', 'miner1')
    import re
    if any(not re.fullmatch(r'[A-Za-z0-9_.-]+', str(x)) or x in ('.', '..') for x in (config.get('wallet_name', 'reax'), hotkey)):
        raise ValueError('Wallet and hotkey names must be single safe path components')
    port = config.get('miner_port', 8091)
    if type(port) is not int or not 1024 <= port <= 65535 or port in SIDECAR_PORTS or port in d['requirements']['never_publish_ports']:
        raise ValueError('miner_port must be an integer 1024–65535 excluding sidecar ports')
    if config.get('external_ip'):
        import ipaddress
        try:
            address = ipaddress.ip_address(config['external_ip'])
            valid_ip = address.is_global and not address.is_multicast and '%' not in str(address)
        except (ValueError, TypeError):
            valid_ip = False
        if not valid_ip:
            raise ValueError('external_ip must be a global IPv4 or IPv6 literal')
    services = ['services:']
    if pool.get('catalog') and not pool.get('image_ref'):
        raise ValueError('The runtime image of this model is not pinned in the release descriptor.')
    gpu_index = config.get('gpu_index')
    if gpu_index is not None and (type(gpu_index) is not int or not 0 <= gpu_index <= 64):
        raise ValueError('gpu_index must be a small non-negative integer')
    for name, imagekey in [('runtime', key), ('miner', 'miner')]:
        ref = pool['image_ref'] if name == 'runtime' and pool.get('catalog') else image_ref(d, imagekey)
        services += ['  ' + name + ':', '    image: ' + q(ref), '    user: ' + q(uid),
                     '    init: true', '    restart: unless-stopped', '    cap_drop: [ALL]', '    security_opt: ["no-new-privileges:true"]', '    logging:', '      driver: json-file', '      options:', '        max-size: "10m"', '        max-file: "3"']
        if packaged and name == 'runtime':
            services += ['    ports:', '      - ' + q('127.0.0.1:{}:8080'.format(pool['sidecar_port']))]
        else:
            services += ['    network_mode: host']
        if private and source and not (pool.get('catalog') and name == 'runtime'):
            runtime_dir = 'runtimes/s1-gguf' if gguf else 'runtimes/' + pool['id']
            services += ['    build:', '      context: ' + q(str(source)), '      dockerfile: ' + q('Dockerfile' if name == 'miner' else runtime_dir + ('/Dockerfile.jetson' if on_jetson else '/Dockerfile'))]
        if name == 'runtime':
            runtime_env = ['      ' + k + ': ' + q(v) for k, v in sorted(pool_runtime_env(pool, config).items())]
            ccfix = ['      - ' + q(config['ccfix_dir'] + ':' + CCFIX_MOUNT + ':ro')] if pool_ccfix(pool, config) else []
            runtime = pool.get('runtime') or {}
            host_var, port_var = (runtime.get('host_var', 'RUNTIME_HOST'), runtime.get('port_var', 'RUNTIME_PORT')) if runtime.get('contract') or pool.get('catalog') else (('RUNTIME_HOST', 'RUNTIME_PORT') if pool['id'] == 's1-fast' or gguf else ('RUNE_HOST', 'RUNE_PORT'))
            if runtime.get('contract') == 'mammoth-reference/1':
                configs = verified_configs(runtime)
                services += ['    read_only: true', '    tmpfs:', '      - ' + q(runtime['tmpfs']), '    shm_size: ' + q(runtime['shm_size']), '    pids_limit: ' + str(runtime['pids_limit'])]
                ccfix += ['      - ' + q(str(configs) + ':' + runtime['env']['FLA_CONFIG_DIR'] + ':ro')]
            if on_jetson:
                services += ['    runtime: nvidia']  # Jetson exposes its integrated GPU through the nvidia runtime, not a device reservation
            services += ['    environment:', '      S1M_INTERNAL_TOKEN_FILE: /run/runtime-token']
            if packaged:
                services += ['      RUNTIME_PORT: "8080"', '      HF_HUB_OFFLINE: "1"']
                weight_mount = str(packaged_cache(home, pool)) + ':/weights:ro'
            else:
                services += ['      ' + host_var + ': 127.0.0.1', '      ' + port_var + ': ' + q(str(pool['sidecar_port']))]
                weight_mount = str(weights_dir(home, pool)) + ':/model:ro'
            if gguf:
                services += ['      GGUF_MODEL_DIR: /model', '      GGUF_N_GPU_LAYERS: ' + q('-1' if nvidia else '0')]
            services += runtime_env
            locks = ['      - ' + q('{}:{}'.format(host, container)) for host, container in runtime_locks(home, pool)] if packaged else []
            services += ['    volumes:', '      - ' + q(token + ':/run/runtime-token:ro'),
                         '      - ' + q(weight_mount)] + locks + ccfix
            if nvidia and not on_jetson:
                # --gpu N pins the sidecar to one GPU of a multi-GPU machine (device_ids and count are mutually exclusive in compose)
                services += ['    deploy:', '      resources:', '        reservations:',
                             '          devices:', '            - driver: nvidia',
                             '              count: 1' if gpu_index is None else '              device_ids: [' + q(str(gpu_index)) + ']',
                             '              capabilities: [gpu]']
        else:
            services += ['    env_file: ' + q(str(home / 'miner.env')),
                         '    depends_on:', '      runtime:', '        condition: service_healthy',
                         '    volumes:', '      - ' + q(token + ':/run/runtime-token:ro'),
                         '      - ' + q(str(wallet / 'hotkeys' / hotkey) + ':/wallets/' + config.get('wallet_name', 'reax') + '/hotkeys/' + hotkey + ':ro'),
                         '      - ' + q(str(wallet / 'coldkeypub.txt') + ':/wallets/' + config.get('wallet_name', 'reax') + '/coldkeypub.txt:ro'),
                         '    ulimits:', '      nofile: {soft: 65536, hard: 65536}']
    from .state import write_text
    write_text(path or home / 'compose.yml', '\n'.join(services) + '\n', 0o644)
    values = {'REAX_MECHANISM': 's1', 'REAX_MODEL': pool['id'], 'REAX_NETWORK': config['network'],
              'REAX_NETUID': config['netuid'], 'REAX_WALLET_PATH': '/wallets',
              'REAX_WALLET_NAME': config.get('wallet_name', 'reax'), 'REAX_WALLET_HOTKEY': hotkey,
              'REAX_RUNTIME_TOKEN_FILE': '/run/runtime-token', 'REAX_PUBLISH_COMMITMENT': '1',
              'REAX_' + pool['id'].upper().replace('-', '_') + '_RUNTIME_URL': 'http://127.0.0.1:' + str(pool['sidecar_port']),
              'REAX_EXTERNAL_IP': config.get('external_ip', ''), 'REAX_MINER_PORT': config.get('miner_port', 8091),
              'REAX_EXTERNAL_PORT': config.get('miner_port', 8091)}
    if pool.get('tier', 'gpu') != 'gpu' or pool.get('dev_only'):
        values['REAX_FEATURE_TIERED_POOLS'] = '1'  # the miner config needs the tier switch for s1-lite / s1-cpu
    for key_, value_ in sorted((pool.get('miner_env') or {}).items()):
        values[key_] = value_  # per-model miner switches from the descriptor (validated: REAX_* keys, plain values)
    if pool.get('dev_only'):
        values['REAX_ALLOW_DEV_MODELS'] = '1'  # refused on mainnet by the miner; install already refuses dev pools there
    if any('\n' in str(v) or '\r' in str(v) for v in values.values()):
        raise ValueError('Environment values cannot contain newlines')
    envfile = env_path or home / 'miner.env'
    from .state import write_text
    write_text(envfile, '\n'.join(k + '=' + str(v).replace('$', '$$') for k, v in values.items()) + '\n')


def install(args):
    from .models import PACKAGED_RUNTIME
    home = home_of(args)
    d = descriptor(args)
    config = read_config(home)
    mode = getattr(args, 'mode', None) or config.get('mode', 'localnet')
    failure = gate(d, mode, getattr(args, 'confirm_mainnet', False))
    if failure:
        return failure
    minimum_python = tuple(int(x) for x in d.get('requirements', {}).get('python_min', '3.10').split('.'))
    if sys.version_info[:2] < minimum_python:
        return Result('install', 'blocked', 'Run install with Python {} or newer for the miner tools.'.format('.'.join(map(str, minimum_python))), exit_code=10)
    if mode == 'localnet' and not hasattr(tarfile, 'data_filter'):
        from .cmd_doctor import TARFILE_MESSAGE, TARFILE_FIX
        return Result('install', 'blocked', TARFILE_MESSAGE + ' ' + TARFILE_FIX, exit_code=10)
    name = getattr(args, 'pool', None) or config.get('pool', 's1-fast')
    pool = pool_of(d, name)
    if not pool:
        return Result('install', 'error', 'Unknown pool.', exit_code=2)
    packaged = (pool.get('runtime') or {}).get('contract') == PACKAGED_RUNTIME
    if pool.get('dev_only') and mode == 'mainnet':
        return Result('install', 'blocked', 'Pool {} is a development-network pool and cannot be installed on mainnet; use --mode localnet or testnet, or choose a launch pool.'.format(name), exit_code=12)
    if 'manifest_id' in config and config['manifest_id'] != pool['manifest_id'] and not getattr(args, 'accept_manifest_change', False):
        return human('install', 'Approve the manifest change.', 'A changed manifest resets the miner score.', ['Review and repeat with --accept-manifest-change.'])
    if pool.get('catalog') and mode != 'localnet':
        from .models import availability, get
        ok, reason = availability(d, get(d, name))
        if not ok:
            return Result('install', 'blocked', reason, exit_code=12, next=[{'command': 'reaxctl models', 'why': 'List the models you can mine now.'}])
        if not d['images'].get('public'):
            return Result('install', 'blocked', 'Release images are not yet marked available.', exit_code=12)
    if mode != 'localnet' and pool.get('status') == 'retired':
        from .models import availability, get
        _, reason = availability(d, get(d, name))
        return Result('install', 'blocked', reason, exit_code=12, next=[{'command': 'reaxctl models', 'why': 'List the models you can mine now.'}])
    if mode != 'localnet' and not pool_enabled(pool) and not (pool.get('dev_only') and mode == 'testnet'):
        return Result('install', 'blocked', 'This pool is not enabled.', exit_code=12)
    if getattr(args, 'cc_fix', False) and not (pool.get('runtime') or {}).get('cc_fix_env'):
        return Result('install', 'blocked', '--cc-fix is unverified for mammoth-1; remove it and use the pinned reference contract.', exit_code=12)
    if (pool.get('runtime') or {}).get('contract') == 'mammoth-reference/1':
        verified_configs(pool['runtime'])
        config.pop('cc_fix', None)
        config.pop('ccfix_dir', None)
    ancestor = home
    while not ancestor.exists():
        ancestor = ancestor.parent
    from .models import disk_required
    required = 1 if mode == 'localnet' else disk_required(d, pool)
    if shutil.disk_usage(str(ancestor)).free < required * 1024 ** 3:
        return Result('install', 'blocked', 'Free at least {} GB before installing.'.format(required), exit_code=10)
    if mode != 'localnet':
        for cmd in (['docker', 'info'], ['docker', 'compose', 'version']):
            if runner(cmd)[0]:
                return Result('install', 'blocked', 'Docker daemon and compose plugin must be available.', exit_code=10)
        if packaged:
            rc, version, _ = runner(['docker', 'version', '--format', '{{.Server.Version}}'])
            if rc or not docker_loopback_safe(version):
                return Result('install', 'blocked', 'Update Docker Engine to {} or later for isolated loopback access to this model.'.format(DOCKER_FLOOR_TEXT), exit_code=10)
        if not d['images'].get('public') and not os.environ.get('REAX_SOURCE_DIR'):
            return Result('install', 'blocked', 'Release images are not yet marked available; supply REAX_SOURCE_DIR for a local build.', exit_code=12)
    if (mode == 'localnet' or not d['images'].get('public')) and not (os.environ.get('REAX_SOURCE_DIR') or read_config(home).get('source_dir') or d['source'].get('public')):
        missing = 'source' if mode == 'localnet' else 'source and images'
        return Result('install', 'blocked', 'The release descriptor does not yet mark the REAX {} as public, so this cannot run until launch unless REAX_SOURCE_DIR points to a subnet checkout you have reviewed. Doctor, plan and wallet guidance work today; see https://reax.dev/mine/ for status.'.format(missing),
                      exit_code=12, next=[{'command': 'reaxctl doctor', 'why': 'Check this machine.'}])
    from .state import private_dir
    private_dir(home)
    failure = prepare_tools(home, d)
    if failure:
        return failure
    source = None
    if mode == 'localnet' or not d['images'].get('public'):
        source, failure = prepare_source(home, d)
        if failure:
            return failure
        mark(home, 'source', {'path': str(source), 'ref': d['source']['ref']})
    config.update(mode=mode, pool=name, release_id=d['release_id'], manifest_id=pool['manifest_id'])
    if getattr(args, 'cc_fix', False):
        if not (pool.get('runtime') or {}).get('cc_fix_env'):
            return Result('install', 'blocked', '--cc-fix is unverified for mammoth-1 and refused; it only applies to the old Rune vLLM runtime.', exit_code=12)
        checkout = os.environ.get('REAX_SOURCE_DIR') or config.get('source_dir')
        fixdir = pathlib.Path(checkout).expanduser().resolve() / 'runtimes' / 'vllm-ccfix' if checkout else None
        if not fixdir or not (fixdir / 'sitecustomize.py').is_file() or fixdir.is_symlink():
            return Result('install', 'blocked', 'The confidential-compute fix needs runtimes/vllm-ccfix/sitecustomize.py from a reviewed subnet checkout; set REAX_SOURCE_DIR to it and repeat with --cc-fix.', exit_code=12)
        config.update(cc_fix=True, ccfix_dir=str(fixdir))
    if mode == 'mainnet':
        config['mainnet_confirmed'] = True
    if getattr(args, 'gpu', None) is not None:
        config['gpu_index'] = args.gpu
    config.setdefault('wallet_name', 'reax')
    config.setdefault('hotkey_name', 'miner1')
    config.setdefault('miner_port', 8091)
    config['network'] = 'local' if mode == 'localnet' else ('test' if mode == 'testnet' else d['status']['network'])
    config['netuid'] = None if mode == 'localnet' else d['status']['testnet_netuid' if mode == 'testnet' else 'netuid']
    if source:
        config['source_dir'] = str(source)
    if pool.get('jetson'):
        from .sysprobe import detect_jetson
        config['jetson'] = bool(detect_jetson())
    else:
        config.pop('jetson', None)
    secret = home / 'secrets/runtime-token'
    private_dir(secret.parent)
    if secret.is_symlink():
        return Result('install', 'blocked', 'Runtime token path must not be a symbolic link.', exit_code=10)
    if not secret.exists():
        fd = os.open(str(secret), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as f:
            f.write(secrets.token_hex(32) + '\n')
    fd = os.open(str(secret), os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    try:
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
    (home / 'logs').mkdir(exist_ok=True)
    if mode != 'localnet':
        # Stage the new compose file next to the live one; it replaces compose.yml only after
        # images and weights are in place, so a failed install never leaves compose.yml pointing
        # at a model whose weights are missing while config.json still names the old one.
        staged, staged_env = home / 'compose.next.yml', home / 'miner.env.next'
        def discard():
            for leftover in (staged, staged_env):
                try:
                    leftover.unlink()
                except OSError:
                    pass
        try:
            render(home, d, config, source, path=staged, env_path=staged_env)
            failure = stage(runner, home, d, pool, packaged, staged)
        except BaseException:
            discard()
            raise
        if failure:
            discard()
            return failure
        # miner.env first: the live compose.yml always reads miner.env, so both name the same model
        # from here on; config.json follows immediately.
        os.replace(str(staged_env), str(home / 'miner.env'))
        os.replace(str(staged), str(home / 'compose.yml'))
        mark(home, 'weights', pool['weights'])
    write_config(home, config)
    mark(home, 'install', {'release_id': d['release_id'], 'mode': mode})
    return Result('install', summary='Installation prepared.', data={'home': str(home), 'mode': mode, 'token_path': str(secret)},
                  next=[{'command': 'reaxctl localnet up' if mode == 'localnet' else 'reaxctl wallet status', 'why': 'Continue setup.'}])


def stage(runner, home, d, pool, packaged, compose_file):
    """Pull or build the images and download the pinned weights; return a failure Result or None."""
    rc, _, _ = runner(['docker', 'compose', '-f', str(compose_file), 'pull' if d['images'].get('public') else 'build'], timeout=1800)
    if rc:
        return Result('install', 'error', 'Image download or build failed.', exit_code=13)
    mark(home, 'images', {'images': d['images']})
    weights = pool['weights']
    if packaged:
        root = packaged_cache(home, pool)
        downloads = [(item, root / item['cache_id'] / item['revision']) for item in packaged_items(pool)]
    else:
        downloads = [(weights, weights_dir(home, pool))]
    script = 'from huggingface_hub import snapshot_download; import sys; snapshot_download(repo_id=sys.argv[1],revision=sys.argv[2],local_dir=sys.argv[3],allow_patterns=sys.argv[4:] or None)'
    # Keep the Hugging Face cache under this kit home, which may run as a non-root user.
    hf_env = dict(os.environ, HF_HOME=str(home / 'hf-cache'))
    if packaged:
        hf_env['HF_HUB_DISABLE_IMPLICIT_TOKEN'] = '1'
    for item, target in downloads:
        target.mkdir(parents=True, exist_ok=True)
        command = [str(home / 'venv/bin/python'), '-I', '-c', script,
                   item['repo'], item['revision'], str(target)] + item.get('files', [])
        rc, _, hf_err = runner(command, timeout=7200, env=hf_env)
        if rc and weights.get('gated'):
            return human('install', 'Accept the weights gate with your own Hugging Face account.',
                         'The gated model requires account access; reaxctl never asks for your token.',
                         ['Accept access on the model page.', str(home / 'venv/bin/hf') + ' auth login', 'Retry reaxctl install.'],
                         'https://huggingface.co/' + weights['repo'])
        if rc:
            return Result('install', 'error', 'Pinned weights download failed; retry install.', data={'detail': detail(hf_err)}, exit_code=13)
        missing = missing_files(target, item.get('files'))
        if missing:
            return Result('install', 'error', 'Pinned weights download is incomplete; retry install.',
                          data={'repo': item['repo'], 'missing': missing[:10]}, exit_code=13)
    if packaged:
        for lock, _ in runtime_locks(home, pool):
            if not ensure_lock_file(lock):
                return Result('install', 'error', 'Cannot create the runtime lock file in the weights cache; check its permissions.',
                              data={'path': str(lock)}, exit_code=13)
    return None


def missing_files(target, files):
    """Files of a download that are absent, empty, not regular or reached through a symbolic link."""
    import stat
    target = pathlib.Path(target)
    if not files:
        found = any(p.is_file() and not p.is_symlink() and p.stat().st_size > 0
                    for p in target.rglob('*') if not any(part.startswith('.') for part in p.relative_to(target).parts))
        return [] if found else ['(no files)']
    bad = []
    for name in files:
        path, ok = target, True
        for part in name.split('/'):
            path = path / part
            try:
                info = os.lstat(str(path))
            except OSError:
                ok = False
                break
            if stat.S_ISLNK(info.st_mode):
                ok = False
                break
        if not ok or not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
            bad.append(name)
    return bad


# Docker Engine 28.2.0 up to 28.3.2 drops the rules that keep 127.0.0.1-published ports local
# when firewalld reloads (CVE-2025-54388, fixed in 28.3.3); older engines lack the loopback isolation.
DOCKER_FLOOR = (28, 3, 3)
DOCKER_FLOOR_TEXT = '28.3.3'


def docker_loopback_safe(version):
    match = re.match(r'\s*(\d+)\.(\d+)(?:\.(\d+))?', version or '')
    if not match:
        return False
    return tuple(int(x or 0) for x in match.groups()) >= DOCKER_FLOOR


def register(sub):
    p = sub.add_parser('install')
    add_common(p)
    p.add_argument('--pool', default=None)
    p.add_argument('--accept-manifest-change', action='store_true')
    p.add_argument('--cc-fix', action='store_true', help='legacy Rune-only UVA fix; refused for mammoth-1')
    p.add_argument('--confirm-mainnet', action='store_true')
    p.add_argument('--gpu', type=int, default=None, metavar='N', help='use GPU number N of a multi-GPU machine for the runtime sidecar')
    p.set_defaults(func=install)
