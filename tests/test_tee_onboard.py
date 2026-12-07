import os
import subprocess
from pathlib import Path

import pytest


REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / 'tee/guest/onboard.sh'
HOTKEY = '5' * 48
SERVING_IMAGE = 'registry.example/serving@sha256:' + 'a' * 64
CUDA_IMAGE = 'registry.example/cuda@sha256:' + 'b' * 64


@pytest.fixture
def guest(tmp_path):
    root = tmp_path / 'guest'
    (root / 'etc').mkdir(parents=True)
    (root / 'etc/os-release').write_text('ID=ubuntu\nVERSION_ID="24.04"\n')
    (root / 'sys/kernel/config/tsm/report').mkdir(parents=True)

    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    smi = bin_dir / 'nvidia-smi'
    smi.write_text('#!/bin/sh\n[ "$*" = "conf-compute -f" ] || exit 99\nprintf "CC status: ON\\n"\n')
    smi.chmod(0o755)
    for cmd in ('apt-get', 'apt-mark', 'cp', 'curl', 'install', 'mktemp', 'podman', 'systemctl', 'wg'):
        stub = bin_dir / cmd
        stub.write_text('#!/bin/sh\nprintf "Unexpected command: %s\\n" "$0" >&2\nexit 99\n')
        stub.chmod(0o755)

    template = tmp_path / 'gateway peer.template'
    template.write_text('Address = 192.0.2.2/32\n[Peer]\nPublicKey = fixture-public-key\n')
    return root, bin_dir, template


def onboard(guest, *, pot='eu', hotkey=HOTKEY, serving=SERVING_IMAGE, cuda=CUDA_IMAGE,
            wg=True, ipv4='192.0.2.2', extra=(), dry='1'):
    root, bin_dir, template = guest
    result = subprocess.run(
        [str(SCRIPT), '--pot', pot, '--hotkey', hotkey,
         '--serving-image', serving, '--cuda-test-image', cuda]
        + (['--wg-ipv4', ipv4, '--wg-template', str(template)] if wg else [])
        + list(extra),
        cwd=REPO, capture_output=True, text=True, timeout=10,
        env={
            'PATH': str(bin_dir) + os.pathsep + os.defpath,
            'SN92_DRY_RUN': dry,
            'SN92_ROOT': str(root),
            'SN92_NVIDIA_KEY_FINGERPRINT': '1' * 40,
        },
    )
    assert not (root / 'opt').exists()
    assert not (root / 'etc/sn92').exists()
    assert 'Unexpected command:' not in result.stderr
    return result


@pytest.mark.parametrize(('kwargs', 'error'), [
    ({'serving': 'registry.example/serving:latest'}, '--serving-image must be digest-pinned'),
    ({'cuda': 'registry.example/cuda@sha256:abc'}, '--cuda-test-image must be digest-pinned'),
    ({'hotkey': '0' * 48}, '--hotkey must have SS58 shape'),
    ({'extra': ('--unknown',)}, 'Unknown argument'),
    ({'wg': False}, '--wg-ipv4 and --wg-template are required'),
    ({'wg': False, 'pot': 'global'}, '--wg-ipv4 and --wg-template are required'),
    ({'ipv4': '256.0.2.2'}, '--wg-ipv4 must be an IPv4 address'),
])
def test_invalid_arguments_stop_before_setup(guest, kwargs, error):
    result = onboard(guest, **kwargs)
    assert result.returncode != 0
    assert error in result.stderr
    assert result.stdout == ''


@pytest.mark.parametrize('bad_line', [
    '  pRiVaTeKeY = fixture-private-key',
    '# PrivateKey = fixture-private-key',
    '\t[Interface]',
    'PostUp = cat /run/sn92/wg-private',
    'Table = off',
])
def test_forbidden_template_stops_before_setup(guest, bad_line):
    _, _, template = guest
    template.write_text(template.read_text() + bad_line + '\n')
    result = onboard(guest)
    assert result.returncode != 0
    assert 'WireGuard template may only contain' in result.stderr
    assert 'fixture-private-key' not in result.stdout + result.stderr
    assert result.stdout == ''


def test_eu_dry_run_orders_setup_and_registration(guest):
    result = onboard(guest)
    assert result.returncode == 0, result.stderr
    steps = [
        '/guest/setup.sh', '/etc/sn92/config (mode 0600)', '/etc/sn92/wg0.template (mode 0600)',
        'bin/pip install cryptography==50.0.2', '/etc/sn92/workload.json (mode 0600)',
        '/etc/sn92/agent.env (mode 0600)', '/etc/systemd/system/sn92-attest.service',
        '+ systemctl start sn92-gpu-check.service', '/guest/sn92-enable',
        'Registration',
    ]
    offset = 0
    for step in steps:
        offset = result.stdout.index(step, offset) + len(step)
    assert '+ apt-get update' in result.stdout
    assert 'fixture-public-key' not in result.stdout
    assert 'Pot: eu' in result.stdout
    assert f'Hotkey: {HOTKEY}' in result.stdout
    assert 'WireGuard public key: (available after WireGuard starts)' in result.stdout
    assert 'Agent port: 8443 (TLS)' in result.stdout
    assert '#92 on the Bittensor Discord' in result.stdout


def test_global_uses_the_same_tunnel_path(guest):
    result = onboard(guest, pot='global')
    assert result.returncode == 0, result.stderr
    assert 'wg0.template (mode 0600)' in result.stdout
    assert "SN92_WG_IPV4" not in result.stdout  # values are written, never echoed
    assert 'WireGuard public key: (available after WireGuard starts)' in result.stdout
    assert 'Pot: global' in result.stdout


def test_sn92_enable_is_unchanged_boot_chain():
    import pathlib
    text = (pathlib.Path(__file__).resolve().parents[1] / 'tee/guest/sn92-enable').read_text()
    assert 'units=(wg-quick@wg0.service sn92-gpu-check.service sn92-attest.service)' in text


def test_no_start_still_checks_gpu(guest):
    result = onboard(guest, extra=('--no-start',))
    assert result.returncode == 0, result.stderr
    assert '+ systemctl start sn92-gpu-check.service' in result.stdout
    assert 'systemctl enable' not in result.stdout
    assert '+ env SN92_DRY_RUN=1' not in result.stdout.split('Not started (--no-start)')[0].split('sn92-gpu-check.service')[-1]
    assert 'Not started (--no-start)' in result.stdout


def test_test_root_cannot_be_used_for_real_install(guest):
    result = onboard(guest, dry='0')
    assert result.returncode != 0
    assert 'SN92_ROOT requires' in result.stderr
    assert result.stdout == ''


def test_template_address_must_match_tunnel_ip(guest):
    _, _, template = guest
    template.write_text('Address = 192.0.2.99/32\n[Peer]\nPublicKey = fixture-public-key\n')
    result = onboard(guest)
    assert result.returncode != 0
    assert 'Address must match --wg-ipv4' in result.stderr


def test_dry_run_waits_for_agent_health_before_registration(guest):
    result = onboard(guest)
    assert result.returncode == 0, result.stderr
    assert result.stdout.index('/healthz') < result.stdout.index('Registration')


def test_egress_lock_is_never_enabled_by_the_wrapper():
    import pathlib
    text = (pathlib.Path(__file__).resolve().parents[1] / 'tee/guest/onboard.sh').read_text()
    assert 'export SN92_ENABLE_EGRESS_LOCK=0' in text
    assert 'umask 077' not in text.split('\n# No global umask', 1)[0]


def test_no_start_prints_no_registration(guest):
    result = onboard(guest, extra=('--no-start',))
    assert result.returncode == 0, result.stderr
    assert 'Registration' not in result.stdout


def test_any_mismatching_address_line_is_refused(guest):
    _, _, template = guest
    template.write_text('Address = 192.0.2.2/32\nAddress = 10.0.0.9/32\n[Peer]\nPublicKey = fixture-public-key\n')
    result = onboard(guest)
    assert result.returncode != 0
    assert 'Address must match --wg-ipv4' in result.stderr
