#!/usr/bin/env python3
"""Execute repaired trust boundaries using only synthetic files and services."""
import concurrent.futures
import copy
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import tarfile
import threading
import time
import types
import unittest
from importlib.machinery import SourceFileLoader
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts/jenkins'))
import control

def load(name):return SourceFileLoader('repair_'+name.replace('-','_'),str(ROOT/'scripts/jenkins'/name)+'.py').load_module()
admission=load('controller-admission')
maintenance=load('controller-maintenance');watchdog=load('watchdog');materials=load('validate-materials')


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.base=Path(self.temp.name)
        self.key=self.base/'key';self.public=self.base/'public'
        subprocess.run(['openssl','genpkey','-algorithm','ed25519','-out',str(self.key)],check=True,capture_output=True)
        subprocess.run(['openssl','pkey','-in',str(self.key),'-pubout','-out',str(self.public)],check=True,capture_output=True)
        original=control.private_file
        self.install(control,'private_file',lambda path,owner=0:original(path,owner=os.getuid()))
        for module in [admission,maintenance]:self.install(module,'private_file',lambda path,owner=0:original(path,owner=os.getuid()))
        self.install(watchdog,'REMOTING_READY',self.base/'watchdog-remoting-ready')
        self.keys={'current':str(self.public)}
    def install(self,obj,name,value):
        item=patch.object(obj,name,value);item.start();self.addCleanup(item.stop);return item
    def sign(self,purpose,**values):
        now=int(time.time());return control.sign({'purpose':purpose,'nonce':'synthetic_nonce_123456789','issued_at':now,'expires_at':now+120,**values},'current',self.key)


class ControlTests(Fixture):
    def test_bounded_job_report_rejects_fifo_links_owner_size_and_types(self):
        path=self.base/'report'
        os.mkfifo(path)
        started=time.monotonic()
        with self.assertRaises(control.Refused):control.read_job_report(path,os.getuid())
        self.assertLess(time.monotonic()-started,.5);path.unlink()
        target=self.base/'target';target.write_text('{}');path.symlink_to(target)
        with self.assertRaises(control.Refused):control.read_job_report(path,os.getuid())
        path.unlink();path.write_text('x'*65537)
        with self.assertRaises(control.Refused):control.read_job_report(path,os.getuid())
        path.write_text('{"phase":')
        self.assertIsNone(control.read_job_report(path,os.getuid()))
        path.write_text('[]')
        with self.assertRaises(control.Refused):control.read_job_report(path,os.getuid())
        path.write_text('{"phase":"starting"}')
        with self.assertRaises(control.Refused):control.read_job_report(path,os.getuid()+1)
        self.assertEqual(control.read_job_report(path,os.getuid()),{'phase':'starting'})


class AdmissionTests(Fixture):
    def service(self):
        service=admission.Admission.__new__(admission.Admission);service.base=self.base
        profile={'name':'deploy','user':'iac-deploy','scope':['root:proxmox'],'enabled':True,'secrets':{}}
        service.policy={'profiles':{'fixture':profile},'keys':self.keys,'key_id':'current','signing_key':str(self.key)}
        service.versions=lambda profile:{}
        metadata={'source_binding':{'kind':'fixture'},'sha':'a'*40,'approvals':{'TF-'+'a'*64:'operator','ANSIBLE-'+'b'*64:'operator'}}
        service.metadata=lambda *args,**kwargs:copy.deepcopy(metadata)
        payload={'job':'fixture','build':1,'nonce':'a'*48,'sha':'a'*40,'source_binding':metadata['source_binding'],
                 'profile_sha256':control.digest(control.canonical(profile)),'credential_versions':{}}
        control.atomic_json(self.base/('a'*48+'.json'),{'admission':{'payload':payload},'approvals':{},'deadline':int(time.time())+600,'terminal':False})
        return service
    def test_execution_timeout_is_consistent_and_refuses_non_integer_or_over_budget(self):
        profile={'name':'deploy','user':'iac-deploy','enabled':True,'uid':os.getuid(),'scope':[],'secrets':{}}
        policy={'registry':str(self.base/'registry'),'signing_key':str(self.key),'input_digest_key':str(self.key),'jenkins_api_credentials':str(self.key),'keys':self.keys,'profiles':{'fixture':profile}}
        for timeout in [0,3601,True,'60',None]:
            profile['timeout']=timeout
            with self.subTest(timeout=timeout):
                with self.assertRaises(control.Refused):admission.Admission(policy)
        profile['timeout']=3600;admission.Admission(policy)

    def test_total_request_read_deadline_closes_stalled_reader_and_releases_slot(self):
        import ssl
        key=self.base/'tls.key';cert=self.base/'tls.crt'
        subprocess.run(['openssl','req','-x509','-newkey','ed25519','-nodes','-days','1','-subj','/CN=fixture','-keyout',str(key),'-out',str(cert)],check=True,capture_output=True)
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(cert,key)
        completed=threading.Event()
        class Reader(admission.BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                try:self.rfile.read(int(self.headers['Content-Length']))
                except OSError:pass
                finally:completed.set()
        server=admission.AdmissionServer(('127.0.0.1',0),Reader,context)
        server.control=types.SimpleNamespace(collect_expired=lambda **kwargs:None)
        thread=threading.Thread(target=server.serve_forever);thread.start()
        client_context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT);client_context.check_hostname=False;client_context.verify_mode=ssl.CERT_NONE
        try:
            with client_context.wrap_socket(socket.create_connection(server.server_address),server_hostname='fixture') as connection:
                connection.sendall(b'POST / HTTP/1.0\r\nContent-Length: 100\r\n\r\n')
                start=time.monotonic()
                for _ in range(10):
                    if completed.wait(.5):break
                    try:connection.sendall(b'x')
                    except OSError:break
                self.assertTrue(completed.wait(.5));self.assertLess(time.monotonic()-start,6)
                self.assertEqual(connection.recv(1),b'')
            self.assertTrue(server.slots.acquire(timeout=1));server.slots.release()
        finally:server.shutdown();thread.join();server.server_close()

    def test_parallel_approvals_preserve_both_stages_and_are_idempotent(self):
        service=self.service()
        def approve(stage):return service.request('approval',{'nonce':'a'*48,'stage':stage,'digest':('a' if stage=='terraform' else 'b')*64},True)
        with concurrent.futures.ThreadPoolExecutor(2) as workers:results=list(workers.map(approve,['terraform','ansible']))
        record=json.loads((self.base/('a'*48+'.json')).read_text())
        self.assertEqual(set(record['approvals']),{'terraform','ansible'})
        self.assertEqual(approve('terraform')['payload'],results[0]['payload'])
    def test_active_archive_survives_gc_then_terminal_or_expired_is_reclaimed(self):
        service=self.service();nonce='a'*48
        for suffix in ['.tar','-source.tar']:(self.base/(nonce+suffix)).write_text('synthetic')
        service.collect_expired()
        for suffix in ['.tar','-source.tar']:self.assertTrue((self.base/(nonce+suffix)).exists())
        service.request('complete',{'nonce':nonce},True)
        for suffix in ['.tar','-source.tar']:self.assertFalse((self.base/(nonce+suffix)).exists())
        record=json.loads((self.base/(nonce+'.json')).read_text());self.assertEqual(set(record),{'terminal','deadline','nonce'})
        nonce='b'*48
        control.atomic_json(self.base/(nonce+'.json'),{'terminal':False,'deadline':int(time.time())-1,'preparing':True})
        (self.base/(nonce+'.tar')).touch();service.collect_expired();self.assertFalse((self.base/(nonce+'.tar')).exists())
    def test_failed_sign_removes_exact_run_files(self):
        service=self.service();service.base=self.base/'registry';service.base.mkdir()
        profile=service.policy['profiles']['fixture'];profile.update(uid=os.getuid(),application_inputs={})
        service.metadata=lambda *args,**kwargs:{'source_binding':{'kind':'fixture'},'sha':'a'*40}
        service.resolve_source=lambda metadata,profile:(self.base,'a'*40)
        service.changed_paths=lambda *args:[]
        keep=service.base/'unrelated';keep.write_text('preserve')
        def archive(argv,**kwargs):
            if '--output' in argv:
                import tarfile
                with tarfile.open(argv[argv.index('--output')+1],'w'):pass
            return types.SimpleNamespace(returncode=0)
        with patch.object(admission.subprocess,'run',side_effect=archive),patch.object(admission,'sign',side_effect=control.Refused('synthetic signing failure')):
            with self.assertRaises(control.Refused):service.admit('fixture',1)
        self.assertEqual(sorted(path.name for path in service.base.iterdir()),['registry.lock','unrelated']);self.assertEqual(keep.read_text(),'preserve')
    def test_binding_rechecks_the_exact_bytes_after_version_resolution(self):
        service=self.service();profile=service.policy['profiles']['fixture']
        secret=self.base/'synthetic-credential';secret.write_bytes(b'synthetic-v1')
        digest_key=self.base/'synthetic-digest-key';digest_key.write_bytes(b'synthetic-hmac-only')
        service.policy.update(input_digest_key=str(digest_key),input_digest_key_id='fixture')
        profile['secrets']={'terraform':{'token':{'version':'v1','path':str(secret)}}}
        service.versions=admission.Admission.versions.__get__(service)
        path=self.base/('a'*48+'.json');record=json.loads(path.read_text())
        record['admission']['payload'].update(credential_versions=service.versions(profile),
                                             profile_sha256=control.digest(control.canonical(profile)))
        control.atomic_json(path,record)
        bound=service.request('secrets',{'nonce':'a'*48,'stage':'terraform'},True)
        self.assertEqual(admission.base64.b64decode(bound['token']['value']),b'synthetic-v1')
        original_existing=service.existing
        def rotate_after_resolution(nonce):
            result=original_existing(nonce)
            secret.write_bytes(b'synthetic-v2')
            return result
        with patch.object(service,'existing',side_effect=rotate_after_resolution):
            with self.assertRaisesRegex(control.Refused,'credential bytes changed'):
                service.request('secrets',{'nonce':'a'*48,'stage':'terraform'},True)

    def test_notion_binding_requires_enabled_scope_and_current_ansible_approval(self):
        service=self.service();profile=service.policy['profiles']['fixture'];profile['notion']={'enabled':True}
        path=self.base/('a'*48+'.json');record=json.loads(path.read_text())
        record['admission']['payload'].update(scope=['integration:notion'],profile_sha256=control.digest(control.canonical(profile)))
        control.atomic_json(path,record)
        with self.assertRaises(control.Refused):service.request('secrets',{'nonce':'a'*48,'stage':'notion'},True)
        record['approvals']['ansible']={'expires_at':int(time.time())-1};control.atomic_json(path,record)
        with self.assertRaises(control.Refused):service.request('secrets',{'nonce':'a'*48,'stage':'notion'},True)
        record['approvals']['ansible']['expires_at']=int(time.time())+100;control.atomic_json(path,record)
        self.assertEqual(service.request('secrets',{'nonce':'a'*48,'stage':'notion'},True),{})
        record['admission']['payload']['scope']=[];control.atomic_json(path,record)
        with self.assertRaises(control.Refused):service.request('secrets',{'nonce':'a'*48,'stage':'notion'},True)
    def test_slow_source_preparation_does_not_block_another_run_lease(self):
        service=self.service();entered=threading.Event();release=threading.Event()
        def prepare(*args):
            entered.set();release.wait(5);raise control.Refused('synthetic source preparation stopped')
        service.resolve_source=prepare
        with concurrent.futures.ThreadPoolExecutor(3) as workers:
            preparing=workers.submit(service.request,'admit',{'job':'fixture','build':2})
            try:
                self.assertTrue(entered.wait(1))
                renewal=workers.submit(service.request,'lease',{'nonce':'a'*48},True)
                lease=renewal.result(timeout=1)
                self.assertEqual(control.verify(lease,service.policy['keys'],'job-lease')['nonce'],'a'*48)
                current=workers.submit(service.existing,'a'*48).result(timeout=1)
                self.assertEqual(current[1]['sha'],'a'*40)
            finally:release.set()
            with self.assertRaises(control.Refused):preparing.result(timeout=1)
        self.assertEqual(sum(not json.loads(path.read_text()).get('terminal') for path in self.base.glob('*.json')),1)
    def test_source_preparation_reserves_quota_before_releasing_the_global_lock(self):
        service=self.service();release=threading.Event();entered=threading.Condition();count=0
        def prepare(*args):
            nonlocal count
            with entered:count+=1;entered.notify_all()
            release.wait(5);raise control.Refused('synthetic source preparation stopped')
        service.resolve_source=prepare
        with concurrent.futures.ThreadPoolExecutor(10) as workers:
            requests=[workers.submit(service.request,'admit',{'job':'fixture','build':index+2}) for index in range(10)]
            try:
                with entered:self.assertTrue(entered.wait_for(lambda:count==7,timeout=2))
                # The existing run plus seven preparations exhaust the same
                # eight-run budget while their slow source work is in progress.
                self.assertEqual(sum(not json.loads(path.read_text()).get('terminal') for path in self.base.glob('*.json')),8)
                with self.assertRaisesRegex(control.Refused,'retention or disk budget'):service.request('admit',{'job':'fixture','build':99})
            finally:release.set()
            for request in requests:
                with self.assertRaises(control.Refused):request.result(timeout=1)
        self.assertEqual(count,7)
    def test_accept_loop_gc_never_waits_for_a_registry_lock_or_slow_collection(self):
        service=self.service()
        server=admission.AdmissionServer(('127.0.0.1',0),admission.Handler,None);server.control=service
        try:
            with service.registry_lock():
                server.last_gc=time.monotonic()-61
                started=time.monotonic();server.service_actions()
                self.assertLess(time.monotonic()-started,.2)
                server.gc_future.result(timeout=1)  # Nonblocking GC skips the held lock.
            entered=threading.Event();release=threading.Event()
            def collect(blocking=True):entered.set();release.wait(5)
            with patch.object(service,'collect_expired',side_effect=collect):
                try:
                    server.last_gc=time.monotonic()-61;started=time.monotonic();server.service_actions()
                    self.assertLess(time.monotonic()-started,.2);self.assertTrue(entered.wait(1))
                    first=server.gc_future;server.last_gc=time.monotonic()-61;server.service_actions()
                    self.assertIs(server.gc_future,first)  # Exactly one bounded GC worker.
                finally:release.set();server.gc_future.result(timeout=1)
        finally:server.server_close()
    def test_tls_stall_does_not_block_another_accepted_connection(self):
        tls=types.SimpleNamespace(wrap_socket=lambda request,**kwargs:request)
        class SlowSocket:
            def settimeout(self,value):self.timeout=value
            def do_handshake(self):time.sleep(.2);raise ssl.SSLError('synthetic timeout')
            def close(self):pass
        import ssl
        server=admission.AdmissionServer(('127.0.0.1',0),admission.Handler,tls)
        seen=threading.Event()
        def handler(request,address):seen.set()
        # Run the actual bounded handshake worker for a stalled connection while
        # another worker progresses independently.
        with patch.object(server,'audit'),patch.object(admission.ThreadingHTTPServer,'process_request_thread',side_effect=handler):
            first=SlowSocket();server.slots.acquire()
            thread=threading.Thread(target=server.process_request_thread,args=(first,('127.0.0.1',1)));thread.start()
            second=SlowSocket();second.do_handshake=lambda:None;server.slots.acquire()
            server.process_request_thread(second,('127.0.0.1',2));self.assertTrue(seen.is_set());thread.join()
        self.assertEqual(first.timeout,3);server.server_close()
    def test_stream_failure_emits_one_http_status_and_safe_audit(self):
        service=self.service();nonce='a'*48;(self.base/(nonce+'.tar')).write_bytes(b'fixture')
        handler=admission.Handler.__new__(admission.Handler);handler.connection=types.SimpleNamespace(settimeout=lambda value:None,getpeercert=lambda:{'subject':[(('commonName','iac-peer-root'),)]},request_read_timer=types.SimpleNamespace(cancel=lambda:None))
        handler.client_address=('192.168.1.110',1);raw=control.canonical({'nonce':nonce,'token':'DO_NOT_LOG'})
        handler.headers={'Content-Length':str(len(raw))};handler.rfile=io.BytesIO(raw);handler.wfile=io.BytesIO();handler.path='/bundle'
        audits=[];handler.server=types.SimpleNamespace(control=service,audit=lambda *args:audits.append(args))
        with patch.object(handler,'send_response') as response,patch.object(handler,'send_header'),patch.object(handler,'end_headers'),patch.object(handler,'send_error') as error,patch.object(admission.shutil,'copyfileobj',side_effect=OSError('DO_NOT_LOG')):
            handler.do_POST()
        response.assert_called_once_with(200);error.assert_not_called();self.assertTrue(handler.close_connection)
        self.assertNotIn('DO_NOT_LOG',str(audits))


class RetiredProfileTests(Fixture):
    """The retired read-only plan profile and unknown jobs are refused, never KeyError."""
    def policy(self,**profiles):
        return {'registry':str(self.base/'registry'),'signing_key':str(self.key),'input_digest_key':str(self.key),'jenkins_api_credentials':str(self.key),
                'keys':self.keys,'key_id':'current','profiles':profiles}
    def deploy(self,**values):
        return {'name':'deploy','user':'iac-deploy','enabled':True,'uid':os.getuid(),'scope':[],'secrets':{},**values}
    def test_admission_refuses_unknown_job_and_plan_profile_before_metadata(self):
        service=admission.Admission(self.policy(fixture=self.deploy(name='plan',enabled=False),deploy=self.deploy()))
        with patch.object(service,'metadata',side_effect=AssertionError('metadata must not be read')):
            for job in ['Retired-Plan-Job','fixture']:
                with self.subTest(job=job),self.assertRaises(control.Refused):service.admit(job,1)
            service.policy['profiles']['fixture']['enabled']=True
            with self.assertRaises(control.Refused):service.admit('fixture',1)
    def test_admission_startup_skips_disabled_retired_profile_but_refuses_enabled_or_third_identity(self):
        admission.Admission(self.policy(plan=self.deploy(name='plan',user='iac-retired',enabled=False),deploy=self.deploy()))
        for profile in [self.deploy(name='plan'),self.deploy(user='iac-retired')]:
            with self.subTest(profile=profile),self.assertRaises(control.Refused):admission.Admission(self.policy(fixture=profile))
    def test_admission_approval_refuses_plan_profile(self):
        service=admission.Admission.__new__(admission.Admission);service.base=self.base
        profile=self.deploy(name='plan')
        service.policy={'profiles':{'fixture':profile},'keys':self.keys,'key_id':'current','signing_key':str(self.key)}
        service.versions=lambda profile:{}
        metadata={'source_binding':{'kind':'fixture'},'sha':'a'*40,'approvals':{'TF-'+'a'*64:'operator'}}
        service.metadata=lambda *args,**kwargs:copy.deepcopy(metadata)
        payload={'job':'fixture','build':1,'nonce':'a'*48,'sha':'a'*40,'source_binding':metadata['source_binding'],
                 'profile_sha256':control.digest(control.canonical(profile)),'credential_versions':{}}
        control.atomic_json(self.base/('a'*48+'.json'),{'admission':{'payload':payload},'approvals':{},'deadline':int(time.time())+600,'terminal':False})
        with self.assertRaisesRegex(control.Refused,'unknown execution profile'):
            service.request('approval',{'nonce':'a'*48,'stage':'terraform','digest':'a'*64},True)
class WatchdogTests(Fixture):
    def test_agent_update_fences_until_strictly_new_connections(self):
        self.install(watchdog,'BASE',self.base);(self.base/'agent-update-pending').touch()
        names=['iac-deploy','iac-apps'];calls=[];connections=[1,1,2]
        def request(policy,payload,stream=None):
            value=connections.pop(0);return {name:{'offline':False,'connect_time':value} for name in names}
        def command(argv):
            calls.append(argv)
            if argv[:2]==['systemctl','restart']:self.assertTrue((self.base/'maintenance.json').exists())
            return ''
        with patch.object(watchdog,'request',side_effect=request),patch.object(watchdog,'command',side_effect=command),patch.object(watchdog.time,'sleep'):
            watchdog.update_agents({})
        self.assertFalse((self.base/'agent-update-pending').exists());self.assertFalse((self.base/'maintenance.json').exists());self.assertEqual(connections,[])
        self.assertEqual(sum(argv[:2]==['systemctl','stop'] for argv in calls),2)
        self.assertLess(calls.index(['systemctl','daemon-reload']),calls.index(['systemctl','restart','jenkins-job-runner.service']))
    def test_agent_update_failure_stops_all_and_keeps_pending_quarantine(self):
        self.install(watchdog,'BASE',self.base);(self.base/'agent-update-pending').touch()
        names=['iac-deploy','iac-apps']
        def command(argv):
            if argv[:2]==['systemctl','restart']:raise control.Refused('synthetic restart failure')
            return ''
        with patch.object(watchdog,'request',return_value={name:{'offline':False,'connect_time':1} for name in names}),patch.object(watchdog,'command',side_effect=command),patch.object(watchdog.subprocess,'run') as stopped:
            with self.assertRaises(control.Refused):watchdog.update_agents({})
        self.assertEqual(stopped.call_count,2);self.assertTrue((self.base/'quarantine.json').exists());self.assertTrue((self.base/'agent-update-pending').exists())
        with patch.object(watchdog,'request') as request:watchdog.update_agents({});request.assert_not_called()


class ConfigurationTests(Fixture):
    def test_tuple_ignores_runtime_xml_and_covers_casc_jobs_nodes_and_overrides(self):
        home=self.base/'home';home.mkdir();service=self.base/'service';service.mkdir()
        for name in ['config.xml','scriptApproval.xml','com.fixture.xml','io.fixture.xml','queue.xml','nodeMonitors.xml','jobs/example/config.xml','nodes/peer/config.xml','casc/jenkins.yaml']:
            path=home/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('initial')
        (service/'10-casc.conf').write_text('initial')
        with patch.object(maintenance,'SERVICE_CONFIG',service),patch.object(maintenance,'command',return_value='2.568.3'),patch.object(maintenance.subprocess,'run',return_value=types.SimpleNamespace(stderr='java 25\n')):
            initial=maintenance.tuple_for(home)
            (home/'queue.xml').write_text('queue runtime changed');(home/'nodeMonitors.xml').write_text('monitor changed')
            (service/'editor.swp').write_text('not a systemd override');(home/'casc/cache.json').write_text('not JCasC YAML')
            self.assertEqual(maintenance.tuple_for(home),initial)
            for path in [home/'config.xml',home/'scriptApproval.xml',home/'com.fixture.xml',home/'io.fixture.xml',home/'jobs/example/config.xml',home/'nodes/peer/config.xml',home/'casc/jenkins.yaml',service/'10-casc.conf']:
                path.write_text('new configuration')
                self.assertNotEqual(maintenance.tuple_for(home)['config'],initial['config'])
                path.write_text('initial')
    def test_materials_reject_multiple_keys_and_unsafe_binding_names(self):
        private=self.base/'ssh';subprocess.run(['ssh-keygen','-q','-t','ed25519','-N','','-f',str(private)],check=True)
        public=private.with_suffix('.pub').read_text().strip();secret=private.read_text()
        materials.ssh_material(public,secret)
        for value in [public+'\n'+public,public+'\n',public+'\r',public+' '+public]:
            with self.assertRaises((control.Refused,subprocess.SubprocessError)):materials.ssh_material(value,secret)
        for value in ['../escape','nested/file','',None]:
            with self.assertRaises(control.Refused):materials.basename(value)
        with self.assertRaises(control.Refused):materials.validate({'kind':'agent','clients':[{'name':'other'}],'roots':[]})


class EvidenceTests(Fixture):
    def recovery(self):
        backup=self.base/'backup.tar';backup.write_bytes(b'fixture')
        jobs={};files={};inputs={};self.receipts={}
        for index,job in enumerate(sorted(maintenance.EXPECTED_JOBS)):
            name='job-'+str(index)+'.json'
            if job=='Webhook-Router':
                receipt=self.sign('router-run-evidence',job=job,build=1,source_sha='a'*40,script_sha256='b'*64,no_workspace=True,no_shell_or_secret_binding=True,result='SUCCESS')
                inputs[job]={'build':1,'source_sha':'a'*40,'script_sha256':'b'*64}
            else:
                node='iac-deploy' if job=='IaC-Homelab-Pipeline' else 'iac-apps'
                receipt=self.sign('job-run-evidence',job=job,build=1,source_sha='a'*40,node=node,uid=1001,scope=['root:fixture'],credential_versions={},runner_sha256='c'*64,profile_sha256='d'*64,isolation_verified=True,exit_code=0,cleanup={name:True for name in maintenance.CLEANUP_FIELDS})
                inputs[job]={'build':1,'source_sha':'a'*40,'uid':1001,'scope':['root:fixture'],'credential_versions':{},'profile_sha256':'d'*64}
            control.atomic_json(self.base/name,receipt);files[name]=control.sha_file(self.base/name);self.receipts[job]=(name,receipt)
            jobs[job]={field:name for field in ['scheduling_evidence','cleanup_evidence','credential_scope_evidence']}
        required={'stop','archive_verify','namespace_isolation','config_parse','plugin_load','health','gitea_unchanged','agent_reconnect','second_ansible_run','normal_plan','normal_deploy','oom_budget','failed_maintenance_restore'}
        evidence=self.sign('controller-recovery-evidence',target='CT107/jenkins',drill_target='CT110',tuple={'core':'fixture'},authorization_id='fixture',backup_sha256=control.sha_file(backup),evidence_files=files,commands=[{'name':name,'exit_code':0} for name in required],jobs=jobs)
        armed=self.sign('controller-watchdog-armed',backup_sha256=control.sha_file(backup),old_tuple={'core':'fixture'})
        control.atomic_json(self.base/'armed.json',armed)
        policy={'keys':self.keys,'tuple':{'core':'fixture'},'authorization_id':'fixture','backup':str(backup),'evidence_dir':str(self.base),'watchdog_attestation':str(self.base/'armed.json'),'migration_inputs':inputs,'router_script_sha256':'b'*64,'runner_sha256':'c'*64}
        return evidence,policy
    def test_router_failure_empty_cleanup_and_migration_version_changes_refuse(self):
        envelope,policy=self.recovery();maintenance.validate_evidence(envelope,policy,zero=True)
        for job,modify in [('Webhook-Router',{'result':'FAILURE'}),('IaC-Homelab-Pipeline',{'cleanup':{}}),('IaC-Homelab-Pipeline',{'cleanup':{name:1 for name in maintenance.CLEANUP_FIELDS}}),('n8n-rental',{'build':True}),('n8n-rental',{'uid':1002}),('n8n-rental',{'profile_sha256':'e'*64}),('n8n-rental',{'scope':[]})]:
            name,receipt=self.receipts[job];updated=self.sign(receipt['payload']['purpose'],**{key:value for key,value in receipt['payload'].items() if key not in {'purpose','issued_at','expires_at'}},**{})
            updated['payload'].update(modify);updated=control.sign(updated['payload'],'current',self.key)
            control.atomic_json(self.base/name,updated)
            payload=copy.deepcopy(envelope['payload']);payload['evidence_files'][name]=control.sha_file(self.base/name)
            with self.subTest(modify=modify),self.assertRaises(control.Refused):maintenance.validate_evidence(control.sign(payload,'current',self.key),policy,zero=True)
            control.atomic_json(self.base/name,receipt)


if __name__=='__main__':unittest.main()
