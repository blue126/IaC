#!/usr/bin/env python3
"""Execute the Spoke nginx drop-in tasks against a synthetic systemctl.

The desktop server listens on the WireGuard overlay address, so nginx must start
after wg-quick@wg-workspace; otherwise nginx -t fails after every boot.
"""
import configparser
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import yaml

ROOT=Path(__file__).resolve().parents[2]
# vpn.yml runs on every path that configures the Spoke: oci-hub-mosh (provision, device changes) and main.yml.
TASKS=ROOT/'ansible/roles/oci-hub-spoke/tasks/vpn.yml'
DROPIN_TASKS=('Create nginx unit drop-in directory','Order nginx after the VM-owned Spoke interface')
UNIT='wg-quick@wg-workspace.service'
SYSTEMCTL=r'''#!/usr/bin/env python3
import json,os,pathlib,sys
path=pathlib.Path(os.environ['SPOKE_FIXTURE'])/'calls.json'
calls=json.loads(path.read_text());calls.append(sys.argv[1:]);path.write_text(json.dumps(calls))
'''


def main():
    tasks=yaml.safe_load(TASKS.read_text())
    names=[t.get('name') for t in tasks]
    for name in DROPIN_TASKS:assert name in names,'missing task: '+name
    # The daemon-reload handler must flush inside vpn.yml, before any later nginx reload.
    flush=next(i for i,t in enumerate(tasks) if t.get('ansible.builtin.meta')=='flush_handlers')
    assert max(names.index(n) for n in DROPIN_TASKS)<flush
    with tempfile.TemporaryDirectory(prefix='oci-hub-spoke-boot-order-') as directory:
        base=Path(directory);role=base/'roles/fixture-spoke'
        for name in ('tasks','handlers'):(role/name).mkdir(parents=True)
        shutil.copy2(ROOT/'ansible/roles/oci-hub-spoke/handlers/main.yml',role/'handlers/main.yml')
        selected=[t for t in tasks if t.get('name') in DROPIN_TASKS]
        # Redirect only the destination into this fixture and drop root ownership; execute original logic.
        for task in selected:
            for value in task.values():
                if isinstance(value,dict):
                    for field in ('path','dest'):
                        if field in value:value[field]=value[field].replace('/etc/systemd/system',str(base/'system'))
                    for field in ('owner','group'):value.pop(field,None)
        (role/'tasks/main.yml').write_text(yaml.safe_dump(selected,sort_keys=False))
        (base/'bin').mkdir();stub=base/'bin/systemctl';stub.write_text(SYSTEMCTL);stub.chmod(0o755)
        (base/'calls.json').write_text('[]')
        play=[{'name':'Exercise the Spoke nginx drop-in','hosts':'localhost','gather_facts':False,'environment':{'PATH':str(base/'bin')+':'+os.environ['PATH'],'SPOKE_FIXTURE':str(base)},'roles':['fixture-spoke']}]
        (base/'play.yml').write_text(yaml.safe_dump(play))
        env=os.environ.copy();env.update(ANSIBLE_CONFIG=str(ROOT/'tests/ci/fixtures/ansible.cfg'),ANSIBLE_ROLES_PATH=str(base/'roles'))

        def apply():
            result=subprocess.run(['ansible-playbook','-i','localhost,','-c','local',str(base/'play.yml')],env=env,capture_output=True,text=True)
            if result.returncode:raise RuntimeError(result.stdout+result.stderr)
            return json.loads((base/'calls.json').read_text())

        first=apply()
        assert [c for c in first if 'daemon-reload' in c],'new drop-in was not loaded: '+repr(first)
        dropin=base/'system/nginx.service.d/oci-hub-overlay.conf'
        parser=configparser.ConfigParser(strict=False);parser.read_string(dropin.read_text())
        assert UNIT in parser['Unit']['After'].split(),'nginx is not ordered after the Spoke interface'
        assert UNIT in parser['Unit']['Wants'].split(),'nginx does not pull in the Spoke interface'
        assert oct(dropin.stat().st_mode&0o777)=='0o644'
        second=apply()
        assert second==first,'unchanged drop-in reloaded systemd again: '+repr(second[len(first):])
        print('PASS: nginx drop-in orders and pulls in '+UNIT+'; daemon-reload only when it changes')
        print('Synthetic systemctl records calls only; real boot ordering is not exercised here')


if __name__=='__main__':main()
