#!/usr/bin/env python3
"""Offline fault tests. No production credentials, API, service or state access."""
from importlib.machinery import SourceFileLoader
import json
import os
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
    def test_no_redirect_handler_refuses_an_upstream_redirect(self):
        result=subprocess.run([sys.executable,'-c',r"""
import threading, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import control
requests=[]
class Redirect(BaseHTTPRequestHandler):
    def do_GET(self):
        requests.append(self.path)
        self.send_response(302)
        self.send_header('Location','/redirect-target')
        self.end_headers()
    def log_message(self,*args): pass
server=ThreadingHTTPServer(('127.0.0.1',0),Redirect)
thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),control.NoRedirect())
try:opener.open('http://127.0.0.1:'+str(server.server_port)+'/initial',timeout=10)
except control.Refused:pass
else:raise AssertionError('client followed an upstream redirect')
server.shutdown();server.server_close();thread.join()
assert requests==['/initial'],requests
"""],cwd=ROOT/'scripts/jenkins',text=True,capture_output=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)


class ToolchainTests(unittest.TestCase):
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

    def test_agent_toolchain_carries_no_controller_package(self):
        # The agent never runs the controller; its kit and install must not
        # follow the controller core version.
        for name in ['toolchain.py','prepare-toolchain.py']:
            with self.subTest(name=name):
                text=(ROOT/'scripts/jenkins'/name).read_text()
                self.assertNotIn("['core']['upgrade_path']",text)
                self.assertNotIn("PREFIX/'controller'",text)

    def test_complete_toolchain_hashes(self):
        lock=json.loads((ROOT/'ci/agent-toolchain.lock.json').read_text())
        toolchain.validate_lock(lock)
        self.assertEqual(lock['provider_lock_text'],(ROOT/lock['provider_lock']).read_text())
        self.assertEqual(lock['provider_lock_sha256'],control.sha_file(ROOT/lock['provider_lock']))
        self.assertEqual(lock['collections_lock_sha256'],control.sha_file(ROOT/lock['collections_lock']))
        lock['python_packages'][0]['hashes']=[]
        with self.assertRaises(control.Refused):toolchain.validate_lock(lock)


if __name__=='__main__':unittest.main()
