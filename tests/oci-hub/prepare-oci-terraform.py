#!/usr/bin/env python3
"""Build a backend-free copy of terraform/oci for mock-provider tests only.

Copies the root's .tf files except versions.tf (HCP backend) and provider.tf
(OCI credentials); never copies tfvars, state or credentials.
"""
from pathlib import Path
import shutil
import tempfile

here = Path(__file__).resolve().parent
root = here.parents[1]
fixture = Path(tempfile.mkdtemp(prefix='oci-terraform-'))
(fixture / 'tests').mkdir()
for source in sorted((root / 'terraform/oci').glob('*.tf')):
    if source.name not in ('versions.tf', 'provider.tf'):
        shutil.copy2(source, fixture / source.name)
# Every OCI test file; startup.tftest.hcl belongs to terraform/remotecc.
for test in sorted(here.glob('*.tftest.hcl')):
    if test.name != 'startup.tftest.hcl':
        shutil.copy2(test, fixture / 'tests' / test.name)
shutil.copytree(here / 'restored-hub', fixture / 'restored-hub')
(fixture / 'versions.tf').write_text('''terraform {
  # Run-level state_key in the tests needs a newer Terraform; 1.14 is CI's tested pin.
  required_version = ">= 1.14.0"
  required_providers {
    oci = { source = "oracle/oci", version = "8.3.0" }
  }
}
''')
# compute.tf reads var.ssh_public_key with file(); the tests point it here.
(fixture / 'synthetic-ssh-key.pub').write_text(
    'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAISyntheticTestKeyOnlyNotARealKey000000 synthetic\n')
print(fixture)
