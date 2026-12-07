#!/usr/bin/env python3
"""The OCI Hub static configuration file and the role checks that load it.

The file is checked as committed. The role checks run the actual oci-hub and oci-hub-pve
task bodies on localhost against a synthetic copy (RFC 5737 addresses only)."""
import copy
import importlib.util
import ipaddress
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(os.environ.get('IAC_TEST_ROOT', Path(__file__).resolve().parents[2]))
STATIC_PATH = ROOT / 'ansible/vars/oci-hub-static-config.json'
ROLE_FILE = '{{ role_path }}/../../vars/oci-hub-static-config.json'
spec = importlib.util.spec_from_file_location('boundary', ROOT / 'scripts/oci-hub/boundary.py')
boundary = importlib.util.module_from_spec(spec)
spec.loader.exec_module(boundary)

KEYS = {'endpoint', 'workspace_defaults', 'pve', 'hub', 'hapi'}
PVE_KEYS = {
    'pve_address', 'hook_directory', 'uplink', 'aggregate', 'protected',
    'development_destinations', 'dns_servers', 'management_sources',
}
# terraform/oci owns the Hub ingress sources (AD-2); they never enter this file.
FOREIGN_KEYS = {'workspace_sources', 'device_sources', 'device_ingress_mode'}
INTERPOLATION = ('{{', '{%', '{#')
LOAD_TASK = 'Load the static network configuration'
PVE_TASK = 'Require the static keys of the PVE policy to equal the static configuration'
HUB_TASK = 'Require the static keys of the Hub policy to equal the static configuration'
WRITE_MODULES = {
    'ansible.builtin.file', 'ansible.builtin.copy', 'ansible.builtin.template', 'ansible.builtin.get_url',
    'ansible.builtin.systemd_service', 'ansible.posix.sysctl', 'ansible.builtin.command', 'ansible.builtin.shell',
    'ansible.builtin.raw', 'ansible.builtin.lineinfile', 'ansible.builtin.blockinfile',
}


def strings(value, at=''):
    """Every key and string in the document with its key path."""
    if isinstance(value, dict):
        for key, item in value.items():
            here = f'{at}.{key}' if at else key
            yield here, key
            yield from strings(item, here)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from strings(item, f'{at}[{index}]')
    elif isinstance(value, str):
        yield at, value


class StaticFile(unittest.TestCase):
    def setUp(self):
        self.text = STATIC_PATH.read_text(encoding='utf-8')
        self.config = json.loads(self.text)

    def test_it_is_a_json_object_with_exactly_the_static_keys(self):
        self.assertIsInstance(self.config, dict)
        self.assertEqual(set(self.config), KEYS)
        self.assertEqual(set(self.config['pve']), PVE_KEYS)
        self.assertEqual(set(self.config['hub']), {'uplink', 'interfaces'})
        self.assertEqual(set(self.config['hapi']), {'control_address'})
        self.assertIsInstance(self.config['workspace_defaults'], dict)
        self.assertTrue(self.config['workspace_defaults'])

    def test_it_holds_no_interpolation(self):
        for mark in INTERPOLATION:
            self.assertNotIn(mark, self.text)
        for at, value in strings(self.config):
            self.assertFalse(any(mark in value for mark in INTERPOLATION), at)

    def test_the_endpoint_is_a_bare_ipv4_address(self):
        endpoint = self.config['endpoint']
        self.assertIsInstance(endpoint, str)
        self.assertEqual(str(ipaddress.IPv4Address(endpoint)), endpoint)

    def test_it_holds_no_hub_ingress_source(self):
        keys = {path.rsplit('.', 1)[-1] for path, _ in strings(self.config)}
        self.assertFalse(keys & FOREIGN_KEYS)

    def test_its_values_have_the_boundary_policy_shapes(self):
        config, pve, hub = self.config, self.config['pve'], self.config['hub']
        for at, value in (('pve.pve_address', pve['pve_address']), ('hapi.control_address', config['hapi']['control_address']),
                          *((f'pve.dns_servers[{i}]', v) for i, v in enumerate(pve['dns_servers']))):
            self.assertEqual(str(ipaddress.IPv4Address(value)), value, at)
        self.assertTrue(pve['hook_directory'].startswith('/'))
        # The per-employee parts are synthetic; boundary.py judges the static ones.
        subnet = next(ipaddress.IPv4Network(pve['aggregate']).subnets(new_prefix=30))
        gateway, address = (str(host) for host in subnet.hosts())
        pve_policy = {
            'profile': 'oci-hub', 'kind': 'pve', 'generation': 1, 'endpoint': config['endpoint'],
            **{key: pve[key] for key in ('uplink', 'aggregate', 'protected', 'development_destinations', 'dns_servers')},
            'workspaces': [{'vmid': 511, 'vnet': 'oh511', 'subnet': str(subnet), 'address': address,
                            'gateway': gateway, 'mac': '02:00:00:00:01:ff', 'disabled': True}],
            'management_access': [{'source': source, 'vmid': 511} for source in pve['management_sources']],
        }
        hub_policy = {
            'profile': 'oci-hub', 'kind': 'hub', 'generation': 1, 'uplink': hub['uplink'], 'interfaces': hub['interfaces'],
            'device_sources': ['0.0.0.0/0'], 'device_ingress_mode': 'dynamic', 'workspace_sources': ['198.51.100.2/32'],
            'pairs': [],
        }
        for policy in (pve_policy, hub_policy):
            boundary.render(policy)


SYNTHETIC = {
    'endpoint': '203.0.113.10',
    'workspace_defaults': {'cores': 2},
    'pve': {'pve_address': '192.0.2.52', 'hook_directory': '/var/lib/employee-snippets/snippets', 'uplink': 'vmbr0',
            'aggregate': '10.236.0.0/16', 'protected': ['203.0.113.10/32'], 'development_destinations': ['0.0.0.0/0'],
            'dns_servers': ['192.0.2.53'], 'management_sources': ['192.0.2.9/32']},
    'hub': {'uplink': 'eth0', 'interfaces': {'wg-users': '10.235.0.1/24', 'wg-workspaces': '10.234.0.1/24'}},
    'hapi': {'control_address': '192.0.2.140'},
}
PVE_BOUNDARY = {
    'profile': 'oci-hub', 'kind': 'pve', 'generation': 4, 'endpoint': '203.0.113.10', 'uplink': 'vmbr0',
    'aggregate': '10.236.0.0/16', 'protected': ['203.0.113.10/32'], 'development_destinations': ['0.0.0.0/0'],
    'dns_servers': ['192.0.2.53'], 'workspaces': [], 'management_access': [],
}
HUB_BOUNDARY = {
    'profile': 'oci-hub', 'kind': 'hub', 'generation': 9, 'uplink': 'eth0',
    'interfaces': {'wg-users': '10.235.0.1/24', 'wg-workspaces': '10.234.0.1/24'},
    'device_sources': ['0.0.0.0/0'], 'device_ingress_mode': 'dynamic', 'workspace_sources': ['198.51.100.2/32'], 'pairs': [],
}
PLAYBOOK = shutil.which('ansible-playbook', path=str(Path(sys.executable).parent)) or shutil.which('ansible-playbook')


def role_tasks(role):
    return yaml.safe_load((ROOT / 'ansible/roles' / role / 'tasks/main.yml').read_text(encoding='utf-8'))


class RoleOrder(unittest.TestCase):
    def test_each_role_loads_the_file_and_compares_before_any_write(self):
        for role, check in (('oci-hub-pve', PVE_TASK), ('oci-hub', HUB_TASK)):
            with self.subTest(role=role):
                tasks = role_tasks(role)
                names = [task.get('name') for task in tasks]
                load, compare = names.index(LOAD_TASK), names.index(check)
                self.assertEqual(compare, load + 1)
                self.assertFalse([name for task, name in zip(tasks[:compare], names[:compare]) if WRITE_MODULES & set(task)])
                include = tasks[load]['ansible.builtin.include_vars']
                self.assertEqual(include, {'file': ROLE_FILE, 'name': 'oci_hub_static_config'})
                role_path = ROOT / 'ansible/roles' / role
                self.assertEqual((role_path / ROLE_FILE.split('}}/', 1)[1]).resolve(), STATIC_PATH.resolve())


@unittest.skipUnless(PLAYBOOK, 'ansible-playbook is unavailable; run with the checkout .venv')
class RoleCheck(unittest.TestCase):
    """The actual role task bodies, with only the file path redirected to a synthetic copy."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='static-config-')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.static = self.base / 'oci-hub-static-config.json'
        self.static.write_text(json.dumps(SYNTHETIC))
        (self.base / 'inventory.yml').write_text(yaml.safe_dump({'all': {'hosts': {'target': {'ansible_connection': 'local'}}}}))
        ansible_home = self.base / 'ansible-home'
        self.env = dict(os.environ, ANSIBLE_CONFIG=str(ROOT / 'tests/ci/fixtures/ansible.cfg'), ANSIBLE_HOME=str(ansible_home),
                        ANSIBLE_LOCAL_TEMP=str(ansible_home / 'tmp'), ANSIBLE_REMOTE_TEMP=str(ansible_home / 'remote-tmp'))
        for name in ('ANSIBLE_INVENTORY', 'ANSIBLE_VAULT_PASSWORD_FILE', 'ANSIBLE_VAULT_IDENTITY_LIST'):
            self.env.pop(name, None)

    def play(self, role, check, policy):
        tasks = [copy.deepcopy(task) for task in role_tasks(role) if task.get('name') in (LOAD_TASK, check)]
        tasks[0]['ansible.builtin.include_vars']['file'] = str(self.static)
        play = {'name': 'Exercise the static configuration check', 'hosts': 'target', 'gather_facts': False, 'tasks': tasks}
        if policy is not None:
            play['vars'] = {'oci_hub_boundary': policy}
        (self.base / 'play.yml').write_text(yaml.safe_dump([play], sort_keys=False))
        process = subprocess.run([PLAYBOOK, '-i', str(self.base / 'inventory.yml'), str(self.base / 'play.yml')],
                                 env=self.env, capture_output=True, text=True)
        return process.returncode, process.stdout + process.stderr

    def test_the_pve_role_passes_an_equal_policy(self):
        code, output = self.play('oci-hub-pve', PVE_TASK, PVE_BOUNDARY)
        self.assertEqual(code, 0, output)

    def test_the_pve_role_names_every_drifted_key(self):
        policy = copy.deepcopy(PVE_BOUNDARY)
        policy['uplink'] = 'vmbr1'
        policy['endpoint'] = '203.0.113.11'
        del policy['dns_servers']
        code, output = self.play('oci-hub-pve', PVE_TASK, policy)
        self.assertNotEqual(code, 0, output)
        for key in ('uplink', 'endpoint', 'dns_servers'):
            self.assertIn(f'oci_hub_boundary.{key} differs from ansible/vars/oci-hub-static-config.json', output)
        for key in ('aggregate', 'protected', 'development_destinations'):
            self.assertNotIn(f'oci_hub_boundary.{key} differs', output)

    def test_the_hub_role_passes_an_equal_policy_and_skips_without_one(self):
        for policy in (HUB_BOUNDARY, None):
            with self.subTest(policy=policy is not None):
                code, output = self.play('oci-hub', HUB_TASK, policy)
                self.assertEqual(code, 0, output)

    def test_the_hub_role_names_a_drifted_key(self):
        policy = copy.deepcopy(HUB_BOUNDARY)
        policy['interfaces']['wg-users'] = '10.235.0.1/25'
        code, output = self.play('oci-hub', HUB_TASK, policy)
        self.assertNotEqual(code, 0, output)
        self.assertIn('oci_hub_boundary.interfaces differs from ansible/vars/oci-hub-static-config.json', output)
        self.assertNotIn('oci_hub_boundary.uplink differs', output)


if __name__ == '__main__':
    unittest.main()
