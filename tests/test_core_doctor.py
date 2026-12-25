import os as _os; _os.environ.setdefault("REAX_OFFLINE", "1")  # tests never touch the network
import argparse
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from reaxlib import descriptor, sysprobe
from reaxlib.cmd_doctor import diagnose, plan
from release_fixtures import registered_pending_release

FIXTURES = Path(__file__).parent / 'fixtures'


class DoctorTests(unittest.TestCase):
    def test_fixture_hosts(self):
        for path in sorted(FIXTURES.glob('core_*.json')):
            with self.subTest(host=path.name), tempfile.TemporaryDirectory() as tmp:
                fixture = json.loads(path.read_text())
                args = argparse.Namespace(home=tmp, mode=None, pool=None, probe_ip=False)
                calls = []
                def probe(cmd, timeout):
                    calls.append(cmd)
                    return fixture['commands'].get(' '.join(cmd), {'returncode': 127, 'stdout': '', 'stderr': 'not found'})
                with patch('urllib.request.urlopen', side_effect=AssertionError('offline doctor used network')):
                    result = diagnose(args, probe=probe, host=fixture['host'], release=registered_pending_release())
                self.assertEqual(result.status, fixture['expect']['status'])
                self.assertEqual([pool['id'] for pool in result.data['eligible_pools'] if pool['ok']], fixture['expect']['eligible'])
                self.assertEqual(result.data['os'], fixture['host']['os'])
                self.assertFalse(result.data['real_mining_possible'])
                self.assertTrue(all(blocker['fix'] for blocker in result.data['blockers']))
                if 'permission' in path.name:
                    blocker = next(item for item in result.data['blockers'] if item['id'] == 'docker_daemon')
                    self.assertIn('log out', blocker['fix'])
                if '4090' in path.name:
                    self.assertFalse(any('tolerance' in item for item in result.warnings))  # a real 24 GB card is not warned about

    def test_docker_info_with_null_runtimes_does_not_crash(self):
        fixture = json.loads((FIXTURES / 'core_4090.json').read_text())
        commands = dict(fixture['commands'])
        commands['docker info --format {{json .}}'] = {'returncode': 1, 'stdout': '{"Runtimes":null,"ServerErrors":["permission denied"]}', 'stderr': 'permission denied'}
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(home=tmp, mode=None, pool=None, probe_ip=False)
            result = diagnose(args, probe=lambda cmd, timeout: commands.get(' '.join(cmd), {'returncode': 127, 'stdout': '', 'stderr': ''}), host=fixture['host'])
        self.assertIn('docker_daemon', [b['id'] for b in result.data['blockers']])

    def test_missing_venv_support_blocks_rehearsal_with_package_hint(self):
        fixture = json.loads((FIXTURES / 'core_4090.json').read_text())
        host = dict(fixture['host'], python_venv=False)
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(home=tmp, mode=None, pool=None, probe_ip=False)
            result = diagnose(args, probe=lambda cmd, timeout: fixture['commands'].get(' '.join(cmd), {'returncode': 127, 'stdout': '', 'stderr': ''}), host=host)
        blocker = next(b for b in result.data['blockers'] if b['id'] == 'python_venv')
        self.assertIn('python3-venv', blocker['fix'])
        self.assertFalse(result.data['rehearsal_capable'])
        self.assertIn('python3-venv', result.render_text())

    def test_python_without_tarfile_filters_blocks_rehearsal(self):
        fixture = json.loads((FIXTURES / 'core_4090.json').read_text())
        host = dict(fixture['host'], python_version='3.11.2', python_tar_filter=False)
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(home=tmp, mode=None, pool=None, probe_ip=False)
            result = diagnose(args, probe=lambda cmd, timeout: fixture['commands'].get(' '.join(cmd), {'returncode': 127, 'stdout': '', 'stderr': ''}), host=host)
        self.assertIn('python_tarfile', [b['id'] for b in result.data['blockers']])
        self.assertFalse(result.data['rehearsal_possible'])
        self.assertIn('3.11.4+', result.render_text())

    def test_host_facts_report_venv_support(self):
        with tempfile.TemporaryDirectory() as tmp:
            facts = sysprobe.facts(tmp, 0)
        self.assertIsInstance(facts['python_venv'], bool)
        self.assertIsInstance(facts['python_tar_filter'], bool)

    def test_plan_text_lists_steps(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(home=tmp, mode='localnet', pool=None, probe_ip=False, offline=True)
            with patch('reaxlib.cmd_doctor.diagnose', return_value=diagnose(args, probe=lambda cmd, timeout: {'returncode': 127, 'stdout': '', 'stderr': ''}, host=json.loads((FIXTURES / 'core_4090.json').read_text())['host'])):
                text = plan(args).render_text()
        self.assertIn('  1. doctor [agent]: reaxctl doctor', text)
        self.assertIn('reaxctl install --pool s1-fast --mode localnet', text)

    def test_unverifiable_clock_is_a_warning_not_a_blocker(self):
        fixture = json.loads((FIXTURES / 'core_4090.json').read_text())
        commands = {k: v for k, v in fixture['commands'].items() if not k.startswith(('timedatectl', 'chronyc'))}
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(home=tmp, mode=None, pool=None, probe_ip=False)
            result = diagnose(args, probe=lambda cmd, timeout: commands.get(' '.join(cmd), {'returncode': 127, 'stdout': '', 'stderr': ''}), host=fixture['host'])
        self.assertNotIn('ntp', [b['id'] for b in result.data['blockers']])
        self.assertTrue(any('Clock synchronization could not be checked' in w for w in result.warnings))

    def test_driver_floor(self):
        fixture = json.loads((FIXTURES / 'core_4090.json').read_text())
        fixture['commands']['nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader,nounits']['stdout'] = 'RTX 4090, 24564, 579.99'
        result = diagnose(argparse.Namespace(home='/nonexistent', probe_ip=False), probe=lambda cmd, timeout: fixture['commands'].get(' '.join(cmd), {'returncode': 1, 'stdout': '', 'stderr': ''}), host=fixture['host'])
        self.assertFalse(any(item['ok'] for item in result.data['eligible_pools'] if item['id'] != 's1-cpu'))  # s1-cpu needs no GPU
        self.assertIn('driver', [item['id'] for item in result.data['blockers']])

    def test_plan_launching_soon(self):
        with tempfile.TemporaryDirectory() as tmp, patch('reaxlib.cmd_doctor.descriptor.load', return_value=registered_pending_release()), patch('reaxlib.cmd_doctor.diagnose') as fake:
            fake.return_value.data = {'rehearsal_possible': True}
            result = plan(argparse.Namespace(home=tmp, mode='localnet', pool=None))
            self.assertEqual(result.data['mode'], 'localnet')
            self.assertFalse(any(item['id'] == 'coldkey' for item in result.data['steps']))
            self.assertTrue(all(item.get('blocked') == 'launching_soon' for item in result.data['mainnet_steps'][2:]))
            self.assertTrue(all({'who', 'cost', 'reversible', 'command'} <= set(item) for item in result.data['steps']))

    def test_missing_command_never_crashes(self):
        self.assertNotEqual(sysprobe.run(['/definitely/missing/reax-tool'])['returncode'], 0)

    def test_no_rehearsal_or_gpu_is_blocked(self):
        fixture = json.loads((FIXTURES / 'core_no_gpu.json').read_text())
        fixture['host']['python_version'] = '3.8.10'
        result = diagnose(argparse.Namespace(home='/nonexistent', probe_ip=False), probe=lambda cmd, timeout: {'returncode': 127, 'stdout': '', 'stderr': 'missing'}, host=fixture['host'])
        self.assertEqual(result.code(), 10)
        self.assertFalse(result.data['rehearsal_possible'])

    def test_native_windows_and_wsl_detection(self):
        with tempfile.TemporaryDirectory() as tmp, patch('reaxlib.sysprobe.sys.platform', 'win32'), patch('pathlib.Path.read_text', side_effect=OSError('no proc')):
            self.assertEqual(sysprobe.facts(tmp)['os'], 'windows-native')
        with tempfile.TemporaryDirectory() as tmp, patch('reaxlib.sysprobe.sys.platform', 'linux'), patch('pathlib.Path.read_text', return_value='Linux Microsoft WSL2'):
            self.assertEqual(sysprobe.facts(tmp)['os'], 'wsl2')

    def test_fast_pool_mining_ready_even_if_pro_disk_missing(self):
        fixture = json.loads((FIXTURES / 'core_4090.json').read_text())
        fixture['host']['disk_free_gb'] = 30
        release = copy.deepcopy(descriptor.load('/nonexistent'))
        release['status'].update(live=True, netuid=123)
        release['images']['public'] = True
        probe = lambda cmd, timeout: fixture['commands'].get(' '.join(cmd), {'returncode': 1, 'stdout': '', 'stderr': ''})
        retired = diagnose(argparse.Namespace(home='/nonexistent', probe_ip=False), probe=probe, host=fixture['host'], release=release)
        self.assertFalse(retired.data['real_mining_possible'])
        self.assertIsNone(retired.data['recommended_pool'])
        self.assertTrue(retired.data['rehearsal_capable'])
        next(p for p in release['pools'] if p['id'] == 's1-fast').pop('status', None)
        result = diagnose(argparse.Namespace(home='/nonexistent', probe_ip=False), probe=probe, host=fixture['host'], release=release)
        self.assertTrue(result.data['real_mining_possible'])
