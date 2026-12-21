#!/usr/bin/env python3
"""Build a backend-free root of the PR validation LXC for mock-provider tests only.

Copies jenkins-pr-agent.tf, cluster-firewall.tf, the variable blocks they read
from terraform/proxmox/variables.tf and the proxmox-lxc module into a temporary
root. Never copies versions.tf (local backend and state guard), provider.tf,
tfvars or state.
"""
from pathlib import Path
import re
import shutil
import tempfile

here = Path(__file__).resolve().parent
root = here.parents[1]
proxmox = root / 'terraform/proxmox'
VARIABLES = ['sshkeys', 'jenkins_pr_agent_enabled', 'cluster_firewall_enabled', 'gitea_address',
             'pr_agent_admin_sources', 'jenkins_pr_agent_private_networks']

fixture = Path(tempfile.mkdtemp(prefix='pve-terraform-'))
(fixture / 'tests').mkdir()
for name in ['jenkins-pr-agent.tf', 'cluster-firewall.tf']:
    text = (proxmox / name).read_text()
    if name == 'jenkins-pr-agent.tf':
        if text.count('source = "../modules/proxmox-lxc"') != 1:
            raise SystemExit('jenkins-pr-agent.tf must call ../modules/proxmox-lxc exactly once')
        text = text.replace('source = "../modules/proxmox-lxc"', 'source = "./modules/proxmox-lxc"')
    (fixture / name).write_text(text)
blocks = {match.group(1): match.group(0) for match in
          re.finditer(r'(?ms)^variable "([^"]+)" \{\n.*?^\}\n', (proxmox / 'variables.tf').read_text())}
missing = [name for name in VARIABLES if name not in blocks]
if missing:
    raise SystemExit(f'variables.tf lacks {missing}')
(fixture / 'variables.tf').write_text('\n'.join(blocks[name] for name in VARIABLES))
shutil.copytree(root / 'terraform/modules/proxmox-lxc', fixture / 'modules/proxmox-lxc',
                ignore=shutil.ignore_patterns('tests', '.terraform*'))
for test in sorted(here.glob('*.tftest.hcl')):
    shutil.copy2(test, fixture / 'tests' / test.name)
(fixture / 'versions.tf').write_text('''terraform {
  required_version = ">= 1.14.0"
  required_providers {
    proxmox = { source = "bpg/proxmox", version = "0.118.1" }
    ansible = { source = "ansible/ansible", version = "~> 1.3.0" }
  }
}
''')
print(fixture)
