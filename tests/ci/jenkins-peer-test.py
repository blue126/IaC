#!/usr/bin/env python3
"""Offline fault tests. No production credentials, API, service or state access."""
from importlib.machinery import SourceFileLoader
import copy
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
preflight=load('peer-preflight')
toolchain=load('toolchain')


class SignatureTests(unittest.TestCase):
    def setUp(self):
        original_private_file=control.private_file
        self.file_patch=patch.object(control,'private_file',lambda path,owner=0:original_private_file(path,owner=os.getuid()))
        self.file_patch.start()
        self.addCleanup(self.file_patch.stop)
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
        with self.assertRaises(control.Refused):control.verify(envelope,{'current':self.public},'job-approval',101)
        envelope['payload']['scope']=['service:other']
        with self.assertRaises(control.Refused):control.verify(envelope,{'current':self.public},'job-admission',101)
    def test_world_readable_signing_key_rejected(self):
        self.key.chmod(0o644)
        with self.assertRaises(control.Refused):control.sign(self.payload,'current',self.key)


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


class PreflightAndToolchainTests(unittest.TestCase):
    def test_new_allocation_conflicts_refuse_without_writes(self):
        templates=[{'volid':'local:vztmpl/'+preflight.TARGET['template']}]
        storage={'active':1,'avail':32*1024**3,'content':'images,rootdir'}
        preflight.validate([],{'count':0,'results':[],'next':None,'previous':None},templates,storage)
        for resources,ipam,images,pool in [([{'vmid':110}],{'count':0},templates,storage),([],{'count':1},templates,storage),([],{'count':0},[],storage),([],{'count':0},templates,dict(storage,avail=1))]:
            with self.assertRaises(control.Refused):preflight.validate(resources,ipam,images,pool)

    def test_pr_agent_target_checks_its_own_vmid(self):
        target=preflight.TARGETS['jenkins-pr-agent']
        self.assertEqual((target['vmid'],target['ip'],target['name']),(121,'192.168.1.121/24','jenkins-pr-agent'))
        templates=[{'volid':'local:vztmpl/'+target['template']}]
        storage={'active':1,'avail':32*1024**3,'content':'images,rootdir'}
        empty={'count':0,'results':[],'next':None,'previous':None}
        self.assertIs(preflight.validate([{'vmid':110}],empty,templates,storage,target),target)
        with self.assertRaises(control.Refused):preflight.validate([{'vmid':121}],empty,templates,storage,target)
        self.assertEqual(preflight.TARGET['vmid'],110)

    def test_complete_toolchain_hashes(self):
        lock=json.loads((ROOT/'ci/agent-toolchain.lock.json').read_text())
        toolchain.validate_lock(lock)
        self.assertEqual(lock['provider_lock_text'],(ROOT/lock['provider_lock']).read_text())
        self.assertEqual(lock['provider_lock_sha256'],control.sha_file(ROOT/lock['provider_lock']))
        self.assertEqual(lock['collections_lock_sha256'],control.sha_file(ROOT/lock['collections_lock']))
        lock['python_packages'][0]['hashes']=[]
        with self.assertRaises(control.Refused):toolchain.validate_lock(lock)


class PreflightCliTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.base=Path(self.temp.name)
        original=control.private_file
        for module in [control,preflight]:
            item=patch.object(module,'private_file',lambda path,owner=0:original(path,owner=os.getuid()));item.start();self.addCleanup(item.stop)
        self.key=self.base/'key';self.public=self.base/'public'
        subprocess.run(['openssl','genpkey','-algorithm','ed25519','-out',str(self.key)],check=True,capture_output=True)
        subprocess.run(['openssl','pkey','-in',str(self.key),'-pubout','-out',str(self.public)],check=True,capture_output=True)

    def test_preflight_queries_bare_host_and_refuses_other_prefixes_and_partial_ipam(self):
        policy_path=self.base/'policy.json';token=self.base/'token';token.write_text('synthetic-read-only-token')
        policy={'pve_origin':'https://pve.invalid','pve_read_token':str(token),'pve_ca':None,'netbox_origin':'https://netbox.invalid','netbox_read_token':str(token),'nonce':'preflight_fixture_nonce_1234','operator':'fixture','authorization_id':'fixture','key_id':'current','signing_key':str(self.key)}
        control.atomic_json(policy_path,policy);output=self.base/'report.json';calls=[]
        empty={'count':0,'results':[],'next':None,'previous':None}
        ipam=copy.deepcopy(empty)
        def get(url,*args):
            calls.append(url)
            if '/ipam/' in url:
                self.assertTrue(url.endswith('?address=192.168.1.110'));self.assertNotIn('%2F',url)
                return ipam
            if '/cluster/resources' in url:return {'data':[]}
            if '/content?' in url:return {'data':[{'volid':'local:vztmpl/'+preflight.TARGET['template']}]}
            return {'data':{'active':1,'avail':32*1024**3,'content':'rootdir,images'}}
        with patch.object(preflight,'get',side_effect=get),patch.object(sys,'argv',['preflight','--policy',str(policy_path),'--output',str(output)]):
            preflight.main();self.assertEqual(control.verify(json.loads(output.read_text()),{'current':self.public},'peer-allocation-preflight')['target']['ip'],'192.168.1.110/24')
            for prefix in [24,32]:
                ipam=dict(empty,count=1,results=[{'address':'192.168.1.110/'+str(prefix)}])
                with self.subTest(prefix=prefix),self.assertRaises(control.Refused):preflight.main()
            for malformed in [{},{'count':0},dict(empty,count='0'),dict(empty,count=False),dict(empty,results=None),dict(empty,next='https://netbox.invalid/page2'),dict(empty,previous='https://netbox.invalid/page1')]:
                ipam=malformed
                with self.subTest(ipam=ipam),self.assertRaises(control.Refused):preflight.main()
        self.assertTrue(calls)


if __name__=='__main__':unittest.main()
