#!/usr/bin/env python3
"""Offline fault tests. No production credentials, API, service or state access."""
import io
import tarfile
import time
from importlib.machinery import SourceFileLoader
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts/jenkins'))
import control

def load(name):return SourceFileLoader(name.replace('-','_'),str(ROOT/'scripts/jenkins'/name)+'.py').load_module()
maintenance=load('controller-maintenance')
watchdog=load('watchdog')
preflight=load('peer-preflight')
toolchain=load('toolchain')


class SignatureTests(unittest.TestCase):
    def setUp(self):
        original_private_file=control.private_file
        self.file_patch=patch.object(control,'private_file',lambda path,owner=0:original_private_file(path,owner=os.getuid()))
        self.file_patch.start()
        self.addCleanup(self.file_patch.stop)
        alias=patch.object(maintenance,'private_file',lambda path:original_private_file(path,owner=os.getuid()))
        alias.start();self.addCleanup(alias.stop)
        self.temp=tempfile.TemporaryDirectory()
        self.directory=Path(self.temp.name)
        self.key=self.directory/'key.pem';self.public=self.directory/'public.pem'
        subprocess.run(['openssl','genpkey','-algorithm','ed25519','-out',str(self.key)],check=True,capture_output=True)
        subprocess.run(['openssl','pkey','-in',str(self.key),'-pubout','-out',str(self.public)],check=True,capture_output=True)
        self.payload={'purpose':'job-admission','nonce':'a'*24,'issued_at':100,'expires_at':160,'scope':['root:proxmox']}
    def tearDown(self):self.temp.cleanup()
    def test_signature_and_expiry(self):
        envelope=control.sign(self.payload,'current',self.key)
        self.assertEqual(control.verify(envelope,{'current':self.public},'job-admission',101),self.payload)
        with self.assertRaises(control.Refused):control.verify(envelope,{'current':self.public},'job-admission',160)
        with self.assertRaises(control.Refused):control.verify(envelope,{},'job-admission',101)
        with self.assertRaises(control.Refused):control.verify(envelope,{'current':self.public},'controller-maintenance',101)
        envelope['payload']['scope']=['service:other']
        with self.assertRaises(control.Refused):control.verify(envelope,{'current':self.public},'job-admission',101)
    def test_gate_rejects_boolean_or_missing_real_evidence(self):
        with self.assertRaises(control.Refused):maintenance.validate_evidence({'ready':True},{'keys':{}},now=101)
        payload=dict(self.payload,purpose='controller-recovery-evidence',target='CT107/jenkins',drill_target='CT110',tuple={'core':'wrong'},authorization_id='approved')
        envelope=control.sign(payload,'current',self.key)
        policy={'keys':{'current':self.public},'tuple':{'core':'2.568.3'},'authorization_id':'approved'}
        with self.assertRaises(control.Refused):maintenance.validate_evidence(envelope,policy,now=101)

    def test_world_readable_signing_key_rejected(self):
        self.key.chmod(0o644)
        with self.assertRaises(control.Refused):control.sign(self.payload,'current',self.key)

    def valid_recovery(self):
        backup=self.directory/'backup.tar';backup.write_bytes(b'synthetic backup')
        records=self.directory/'records.json';records.write_text('{"actual_fixture":true}')
        required={'stop','archive_verify','namespace_isolation','config_parse','plugin_load','health'}
        payload=dict(self.payload,purpose='controller-recovery-evidence',target='CT107/jenkins',drill_target='CT110',
                     tuple={'core':'2.568.3'},authorization_id='authorized',backup_sha256=control.sha_file(backup),
                     evidence_files={'records.json':control.sha_file(records)},commands=[{'name':name,'exit_code':0} for name in required])
        armed=dict(self.payload,purpose='controller-watchdog-armed',backup_sha256=control.sha_file(backup),old_tuple=payload['tuple'])
        attestation=self.directory/'armed.json';attestation.write_text(json.dumps(control.sign(armed,'current',self.key)))
        policy={'keys':{'current':self.public},'tuple':payload['tuple'],'authorization_id':'authorized',
                'backup':str(backup),'evidence_dir':str(self.directory),'watchdog_attestation':str(attestation)}
        return payload,policy

    def test_gate_requires_matching_backup_files_and_armed_tuple(self):
        payload,policy=self.valid_recovery()
        envelope=control.sign(payload,'current',self.key)
        maintenance.validate_evidence(envelope,policy,101)
        with self.assertRaises(control.Refused):maintenance.validate_evidence(envelope,policy,101,zero=True)
        (self.directory/'backup.tar').write_bytes(b'tampered')
        with self.assertRaises(control.Refused):maintenance.validate_evidence(envelope,policy,101)
        (self.directory/'backup.tar').write_bytes(b'synthetic backup')
        (self.directory/'records.json').write_text('tampered')
        with self.assertRaises(control.Refused):maintenance.validate_evidence(envelope,policy,101)


class ClientLayoutTests(unittest.TestCase):
    def test_clients_reject_http_redirects_without_broker_service_file(self):
        with tempfile.TemporaryDirectory() as directory:
            layout=Path(directory)
            for name in ['control','peer-preflight']:
                shutil.copyfile(ROOT/'scripts/jenkins'/f'{name}.py',layout/f'{name}.py')
            result=subprocess.run([sys.executable,'-c',r"""
import importlib.machinery, json, pathlib, ssl, threading, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch, Mock
import control

def load(name):
    return importlib.machinery.SourceFileLoader(name.replace('-', '_'),name+'.py').load_module()
preflight=load('peer-preflight')
requests=[]
class Redirect(BaseHTTPRequestHandler):
    def do_GET(self):
        requests.append((self.path,self.headers.get('Authorization')))
        self.send_response(302)
        self.send_header('Location','/redirect-target')
        self.end_headers()
    do_POST=do_GET
    def log_message(self,*args): pass
server=ThreadingHTTPServer(('127.0.0.1',0),Redirect)
thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
original_open=urllib.request.OpenerDirector.open

def local_open(opener,request,*args,**kwargs):
    request=urllib.request.Request('http://127.0.0.1:'+str(server.server_port)+'/initial',
                                   data=request.data,headers=dict(request.header_items()))
    return original_open(opener,request,*args,**kwargs)

with patch.object(ssl,'create_default_context',return_value=Mock()), patch.object(urllib.request.OpenerDirector,'open',local_open):
    calls=[lambda:preflight.get('https://fixture.invalid/read','SYNTHETIC')]
    for call in calls:
        try:call()
        except control.Refused:pass
        else:raise AssertionError('client followed an upstream redirect')
server.shutdown();server.server_close();thread.join()
assert len(requests)==1,requests
assert all(path=='/initial' for path,_ in requests),requests
"""],cwd=layout,text=True,capture_output=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)


class ControllerAndPreflightTests(unittest.TestCase):
    def test_restore_resource_admission(self):
        with self.assertRaises(control.Refused):maintenance.check_resources(100,100000000000,100000,100,100,0)
        with self.assertRaises(control.Refused):maintenance.check_resources(1792*1024,1024,100000,100,100,0)
        with self.assertRaises(control.Refused):maintenance.check_resources(1792*1024,100000000000,1,100,100,0)
    def test_backup_links_and_cross_root_members_rejected(self):
        for name,kind in [('../etc/passwd',tarfile.REGTYPE),('home/link',tarfile.SYMTYPE),('home/device',tarfile.CHRTYPE)]:
            buffer=io.BytesIO()
            with tarfile.open(fileobj=buffer,mode='w') as archive:
                member=tarfile.TarInfo(name);member.type=kind;member.linkname='/etc/passwd';archive.addfile(member)
            buffer.seek(0)
            with tarfile.open(fileobj=buffer) as archive,self.assertRaises(control.Refused):maintenance.inspect_tar(archive)

    def test_new_allocation_conflicts_refuse_without_writes(self):
        templates=[{'volid':'local:vztmpl/'+preflight.TARGET['template']}]
        storage={'active':1,'avail':32*1024**3,'content':'images,rootdir'}
        preflight.validate([],{'count':0,'results':[],'next':None,'previous':None},templates,storage)
        for resources,ipam,images,pool in [([{'vmid':110}],{'count':0},templates,storage),([],{'count':1},templates,storage),([],{'count':0},[],storage),([],{'count':0},templates,dict(storage,avail=1))]:
            with self.assertRaises(control.Refused):preflight.validate(resources,ipam,images,pool)

    def test_unarmed_and_ordinary_network_loss_never_restore(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(watchdog,'BASE',Path(directory)),patch.object(watchdog,'request') as transport:
            service=watchdog.Watchdog({})
            service.tick();transport.assert_not_called()
            record={'phase':'armed','nonce':'m'*24,'expires_at':int(time.time())+60}
            (Path(directory)/'maintenance.json').write_text(json.dumps(record))
            service.tick();transport.assert_not_called()
            record['phase']='started';(Path(directory)/'maintenance.json').write_text(json.dumps(record))
            transport.side_effect=OSError('synthetic SSH outage')
            service.tick()
            self.assertEqual([call.args[1]['mode'] for call in transport.call_args_list],['status'])
            self.assertTrue((Path(directory)/'maintenance-diagnostic.json').exists())

    def test_kit_manifest_skips_only_rotated_npm_logs(self):
        def owned(path):
            path.lstat();return path
        with tempfile.TemporaryDirectory() as directory, patch.object(toolchain,'private_file',side_effect=owned):
            kit=Path(directory);(kit/'npm-cache/_cacache').mkdir(parents=True);(kit/'npm-cache/_logs').mkdir()
            (kit/'node.tar.xz').write_bytes(b'node');(kit/'npm-cache/_cacache/index').write_bytes(b'cache')
            files={'node.tar.xz':control.sha_file(kit/'node.tar.xz'),'npm-cache/_cacache/index':control.sha_file(kit/'npm-cache/_cacache/index'),
                   'npm-cache/_logs/2026-12-19T07_45_40_935Z-debug-0.log':'0'*64}
            toolchain.verify_kit(kit,{'files':files})
            for name in ['node.tar.xz','npm-cache/_cacache/index']:
                with self.subTest(name=name),self.assertRaises(control.Refused):
                    toolchain.verify_kit(kit,{'files':{**files,name:'0'*64}})
            for name in ['npm-cache/_logs/nested/x.log','npm-cache/_logs/payload.sh','../npm-cache/_logs/x.log']:
                with self.subTest(name=name),self.assertRaises((control.Refused,FileNotFoundError)):
                    toolchain.verify_kit(kit,{'files':{**files,name:'0'*64}})
        self.assertIn("'--logs-dir', logs",(ROOT/'scripts/jenkins/toolchain.py').read_text())

    def test_complete_toolchain_hashes(self):
        lock=json.loads((ROOT/'ci/agent-toolchain.lock.json').read_text())
        toolchain.validate_lock(lock)
        self.assertEqual(lock['provider_lock_text'],(ROOT/lock['provider_lock']).read_text())
        self.assertEqual(lock['provider_lock_sha256'],control.sha_file(ROOT/lock['provider_lock']))
        self.assertEqual(lock['collections_lock_sha256'],control.sha_file(ROOT/lock['collections_lock']))
        lock['python_packages'][0]['hashes']=[]
        with self.assertRaises(control.Refused):toolchain.validate_lock(lock)


if __name__=='__main__':unittest.main()
