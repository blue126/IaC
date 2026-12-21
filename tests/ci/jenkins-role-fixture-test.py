#!/usr/bin/env python3
"""Run extracted role safety paths locally, with synthetic material and paths only."""
import copy
import hashlib
import json
import os
from pathlib import Path
import pwd
import grp
import shutil
import subprocess
import sys
import tempfile
import unittest
import types
from importlib.machinery import SourceFileLoader
from unittest.mock import patch
import yaml
from jinja2 import Environment

ROOT=Path(__file__).resolve().parents[2]
SCRIPTS=ROOT/'scripts/jenkins'
sys.path.insert(0,str(SCRIPTS))


class RoleTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.base=Path(self.temp.name)
        self.bin=self.base/'bin';self.bin.mkdir();self.env={key:value for key,value in os.environ.items() if not key.startswith('ANSIBLE_')}
        self.env['PATH']=str(self.bin)+':'+os.environ['PATH'];self.env['ANSIBLE_LOCAL_TEMP']=str(self.base/'ansible-tmp')
        self.env['ANSIBLE_CONFIG']=str(ROOT/'tests/ci/fixtures/ansible.cfg')
        # Keep the pinned checkout collections visible after stripping deployment settings.
        self.env['ANSIBLE_COLLECTIONS_PATH']=os.pathsep.join([str(ROOT/'ansible/collections'),str(Path.home()/'.ansible/collections'),'/usr/share/ansible/collections'])
    def tasks(self,path):
        def normalize(value):
            if isinstance(value,list):return [normalize(item) for item in value]
            if isinstance(value,dict):return {key.removeprefix('ansible.builtin.'):normalize(item) for key,item in value.items()}
            return value
        return normalize(yaml.safe_load((ROOT/path).read_text()))
    def play(self,tasks,variables=None,handlers=None):
        path=self.base/'play.yml';path.write_text(yaml.safe_dump([{'name':'Synthetic role boundary fixture','hosts':'localhost','gather_facts':False,'vars':variables or {},'tasks':tasks,'handlers':handlers or []}]))
        return subprocess.run(['ansible-playbook','-i','localhost,','-c','local',str(path)],env=self.env,text=True,capture_output=True)
    def test_actual_verify_shell_and_boundary_script_reject_each_forbidden_group(self):
        identity=self.bin/'id';identity.write_text('#!/bin/bash\nif [[ "$1" == -u ]]; then [[ "$#" == 1 ]] && echo 0 || echo 1001; else [[ "${2:-iac-deploy}" == "$MALICIOUS_TARGET" ]] && echo "$MALICIOUS_TARGET $MALICIOUS_GROUP" || echo "${2:-iac-deploy}"; fi\n');identity.chmod(0o755)
        for name,body in [('stat','echo 700'),('systemctl','[[ "$*" == *MemoryMax* ]] && echo 1610612736 || echo yes'),('runuser','exit 1')]:
            path=self.bin/name;path.write_text('#!/bin/bash\n'+body+'\n');path.chmod(0o755)
        script=(ROOT/'ansible/tests/jenkins-agent/verify-boundaries.sh').read_text()
        for user in ['iac-deploy','iac-apps']:
            for group in ['sudo','docker']:
                env={**self.env,'MALICIOUS_TARGET':user,'MALICIOUS_GROUP':group}
                with self.subTest(user=user,group=group):
                    result=subprocess.run(['bash','-c',script],env=env,capture_output=True);self.assertNotEqual(result.returncode,0)
    def test_actual_verify_tasks_support_staged_and_active_without_starting_services(self):
        tasks=self.tasks('ansible/playbooks/deploy-jenkins-agent.yml')[1]['tasks']
        start=next(index for index,task in enumerate(tasks) if task['name']=='Check Jenkins agent service status')
        tasks=tasks[start:]
        library=self.base/'library';library.mkdir();self.env['ANSIBLE_LIBRARY']=str(library)
        fixture=self.base/'verify-state.json';log=self.base/'verify-queries.log'
        self.env['JENKINS_VERIFY_FIXTURE']=str(fixture);self.env['JENKINS_VERIFY_LOG']=str(log)
        shared='''import json, os
from ansible.module_utils.basic import AnsibleModule
with open(os.environ['JENKINS_VERIFY_FIXTURE']) as source: fixture=json.load(source)
'''
        (library/'systemd.py').write_text(shared+'''module=AnsibleModule(argument_spec={'name':{'type':'str','required':True}})
name=module.params['name']
with open(os.environ['JENKINS_VERIFY_LOG'],'a') as output: output.write(name+'\\n')
module.exit_json(changed=False,status=fixture['services'][name])
''')
        (library/'stat.py').write_text(shared+'''module=AnsibleModule(argument_spec={'path':{'type':'str','required':True}})
module.exit_json(changed=False,stat=fixture['files'][module.params['path']])
''')
        users=['iac-deploy','iac-apps']
        files={path:{'exists':True,'isreg':True,'pw_name':'root','gr_name':'root','mode':mode} for path,mode in [
            ('/etc/systemd/system/jenkins-agent@.service','0644'),('/opt/jenkins-agent/agent.jar','0555')]}
        files['/var/lib/jenkins-agent-markers']={'exists':True,'isdir':True,'pw_name':'root','gr_name':'jenkins-agent-markers','mode':'0750'}
        for user in users:files['/var/lib/jenkins-agent-markers/'+user]={'exists':True,'isdir':True,'pw_name':user,'gr_name':'jenkins-agent-markers','mode':'0750'}
        # nft and runuser are replaced on PATH: the table query reads the
        # fixture, and a probe connects only to the declared targets of its
        # identity; in the target-down case 192.168.1.119:3000 is unreachable.
        for name,body in [('nft','[[ "$*" == "list table inet jenkins_agent_egress" ]] && [[ "$(cat "$JENKINS_VERIFY_FIXTURE")" != *no-egress-table* ]]'),
                          ('runuser','echo "$*" >> "$JENKINS_VERIFY_LOG"; [[ "$(cat "$JENKINS_VERIFY_FIXTURE")" == *open-egress* ]] && exit 0\n'
                           '[[ "$(cat "$JENKINS_VERIFY_FIXTURE")" == *target-down* && "$*" == */192.168.1.119/3000 ]] && exit 1\n'
                           'case "$2 $*" in "iac-deploy "*/192.168.1.107/8080|"iac-deploy "*/192.168.1.50/8006|"iac-apps "*/192.168.1.107/8080|"iac-apps "*/192.168.1.119/3000|"iac-apps "*/192.168.1.105/443) exit 0;; *) exit 1;; esac')]:
            path=self.bin/name;path.write_text('#!/bin/bash\n'+body+'\n');path.chmod(0o755)
        staged={name:{'LoadState':'loaded','ActiveState':'inactive','SubState':'dead','MainPID':'0','User':user}
                for user in users for name in ['jenkins-agent@'+user]}
        active=copy.deepcopy(staged)
        for user in users:active['jenkins-agent@'+user].update(ActiveState='active',SubState='running',MainPID='1001')
        cases=[('staged',False,staged,files,True),('active',True,active,files,True)]
        unloaded=copy.deepcopy(staged)
        for status in unloaded.values():status.clear();status.update(LoadState='not-found')
        cases.append(('staged-before-daemon-reload',False,unloaded,files,True))
        cases.append(('staged-running-agent',False,active,files,False))
        cases.append(('active-stopped-agent',True,staged,files,False))
        for user in users:
            unmarked=copy.deepcopy(files);unmarked['/var/lib/jenkins-agent-markers/'+user]={'exists':False}
            cases.append(('missing-marker-'+user,True,active,unmarked,False))
        missing=copy.deepcopy(files);missing['/opt/jenkins-agent/agent.jar']={'exists':False}
        cases.append(('staged-missing-runtime',False,staged,missing,False))
        readable=copy.deepcopy(files);readable['/var/lib/jenkins-agent-markers']['mode']='0755'
        cases.append(('world-readable-markers',True,active,readable,False))
        shared=copy.deepcopy(files);shared['/var/lib/jenkins-agent-markers/iac-apps']['gr_name']='iac-apps'
        cases.append(('marker-group-not-shared',True,active,shared,False))
        cases.append(('no-egress-table',False,staged,files,False))
        cases.append(('open-egress',True,active,files,False))
        cases.append(('target-down',True,active,files,False))
        for name,activated,services,installation,success in cases:
            fixture.write_text(json.dumps({'services':services,'files':installation,'case':name}));log.write_text('')
            result=self.play(tasks,{'jenkins_agent_activate':activated})
            with self.subTest(case=name):
                self.assertEqual(result.returncode==0,success,result.stdout+result.stderr)
                # The replacement module accepts only `name`; a state/enabled
                # request would fail rather than starting any real service.
                self.assertTrue(log.read_text().splitlines())

    def test_actual_update_gate_refuses_unconfirmed_or_busy_agents_and_passes_first_install(self):
        # The deploy play's real pre_tasks, with unit, marker, account and
        # process queries answered from a synthetic fixture.
        tasks=self.tasks('ansible/playbooks/deploy-jenkins-agent.yml')[0]['pre_tasks']
        library=self.base/'library';library.mkdir();self.env['ANSIBLE_LIBRARY']=str(library)
        fixture=self.base/'gate.json';self.env['JENKINS_GATE_FIXTURE']=str(fixture)
        shared='''import json, os
from ansible.module_utils.basic import AnsibleModule
with open(os.environ['JENKINS_GATE_FIXTURE']) as source: fixture=json.load(source)
'''
        (library/'systemd.py').write_text(shared+"module=AnsibleModule(argument_spec={'name':{'type':'str','required':True}})\nmodule.exit_json(changed=False,status=fixture['units'][module.params['name']])\n")
        (library/'stat.py').write_text(shared+"module=AnsibleModule(argument_spec={'path':{'type':'str','required':True}})\nmodule.exit_json(changed=False,stat={'exists':module.params['path'] in fixture['markers']})\n")
        (library/'getent.py').write_text(shared+"module=AnsibleModule(argument_spec={'database':{'type':'str','required':True}})\nmodule.exit_json(changed=False,ansible_facts={'getent_passwd':fixture['passwd']})\n")
        pgrep=self.bin/'pgrep'
        pgrep.write_text('#!/bin/bash\nprocesses="$(python3 -c \'import json,os,sys;print(" ".join(map(str,json.load(open(os.environ["JENKINS_GATE_FIXTURE"]))["processes"].get(sys.argv[1],[]))))\' "$2")"\n[[ -n "$processes" ]] || exit 1\ntr " " "\\n" <<<"$processes"\n')
        pgrep.chmod(0o755)
        absent={'LoadState':'not-found'}
        def active(pid):return {'LoadState':'loaded','ActiveState':'active','MainPID':str(pid)}
        installed={'jenkins-agent@iac-deploy':active(11),'jenkins-agent@iac-apps':active(12)}
        accounts={'iac-deploy':['x','1001'],'iac-apps':['x','1002']}
        idle={'1001':[11],'1002':[12]}
        cases=[
            ('update-without-confirmation',installed,[],accounts,idle,{},False),
            ('confirmed-update',installed,[],accounts,idle,{'jenkins_agent_maintenance_confirmed':True},True),
            ('busy-agent-process',installed,[],accounts,{'1001':[11,99],'1002':[12]},{'jenkins_agent_maintenance_confirmed':True},False),
            ('busy-agent-marker',installed,['/var/lib/jenkins-agent-markers/iac-apps/in-progress'],accounts,idle,{'jenkins_agent_maintenance_confirmed':True},False),
            ('first-install',{'jenkins-agent@iac-deploy':absent,'jenkins-agent@iac-apps':absent},[],{},{},{},True),
        ]
        for name,units,markers,passwd,processes,variables,success in cases:
            fixture.write_text(json.dumps({'units':units,'markers':markers,'passwd':passwd,'processes':processes}))
            result=self.play(tasks,variables)
            with self.subTest(case=name):self.assertEqual(result.returncode==0,success,result.stdout+result.stderr)

    def test_actual_tls_preflight_accepts_valid_gateway_and_rejects_bad_material(self):
        ca_key=self.base/'ca.key';ca=self.base/'ca.crt'
        subprocess.run(['openssl','req','-x509','-newkey','ed25519','-nodes','-days','1','-keyout',str(ca_key),'-out',str(ca),'-subj','/CN=SyntheticCA','-addext','basicConstraints=critical,CA:TRUE'],check=True,capture_output=True)
        def certificate(name,purpose):
            key=self.base/(name+'.key');request=self.base/(name+'.csr');cert=self.base/(name+'.crt');extension=self.base/(name+'.ext')
            extension.write_text('extendedKeyUsage='+purpose+'\n'+('subjectAltName=IP:192.168.1.107\n' if purpose=='serverAuth' else ''))
            subprocess.run(['openssl','req','-new','-newkey','ed25519','-nodes','-keyout',str(key),'-out',str(request),'-subj','/CN='+name],check=True,capture_output=True)
            subprocess.run(['openssl','x509','-req','-in',str(request),'-CA',str(ca),'-CAkey',str(ca_key),'-CAcreateserial','-days','1','-out',str(cert),'-extfile',str(extension)],check=True,capture_output=True)
            return {'ca':ca.read_text(),'certificate':cert.read_text(),'key':key.read_text()}
        # A client-only certificate stands in for wrong gateway material.
        value=certificate('synthetic-client','clientAuth')
        server_value=certificate('controller','serverAuth')
        # Same rendering the controller-side roles use for validate-materials.py.
        script=(SCRIPTS/'validate-materials.py').read_text().replace('from control import Refused','class Refused(ValueError): pass')
        policies=[{'certificate':'/fixture/server.crt','private_key':'/fixture/server.key','server_ca':'/fixture/ca.pem','ca':'/fixture/ca.pem'}]
        bindings=[{'path':path,'value':content} for path,content in [('/fixture/server.crt',server_value['certificate']),('/fixture/server.key',server_value['key']),('/fixture/ca.pem',server_value['ca'])]]
        data={'kind':'gateway','policies':policies,'bindings':bindings}
        self.assertEqual(subprocess.run(['python3','-c',script],input=json.dumps(data),text=True,capture_output=True).returncode,0)
        for count in [0,2]:
            with self.subTest(policies=count):
                self.assertNotEqual(subprocess.run(['python3','-c',script],input=json.dumps({**data,'policies':policies*count}),text=True,capture_output=True).returncode,0)
        # Other controller service bindings (signing and digest keys) stay allowed.
        extra=copy.deepcopy(data);extra['bindings'].append({'path':'/etc/jenkins-control/signing.key','value':'synthetic'})
        self.assertEqual(subprocess.run(['python3','-c',script],input=json.dumps(extra),text=True,capture_output=True).returncode,0)
        stray=copy.deepcopy(data);stray['bindings'].append({'path':'/etc/jenkins-plan-gateway/retired.pem','value':server_value['ca']})
        self.assertNotEqual(subprocess.run(['python3','-c',script],input=json.dumps(stray),text=True,capture_output=True).returncode,0)
        data['bindings'][0]['value']=value['certificate'];data['bindings'][1]['value']=value['key']
        self.assertNotEqual(subprocess.run(['python3','-c',script],input=json.dumps(data),text=True,capture_output=True).returncode,0)

    def test_gateway_role_uses_server_trust_independently_of_client_peer_ca(self):
        key=self.base/'server.key';cert=self.base/'server.crt';client_key=self.base/'client-ca.key';client_ca=self.base/'client-ca.crt'
        for private,public,name in [(key,cert,'server'),(client_key,client_ca,'client')]:
            subprocess.run(['openssl','req','-x509','-newkey','ed25519','-nodes','-days','1','-subj','/CN='+name,'-addext','subjectAltName=IP:192.168.1.107','-keyout',str(private),'-out',str(public)],check=True,capture_output=True)
        bindings=[{'path':path,'value':value} for path,value in [('/fixture/server.crt',cert.read_text()),('/fixture/server.key',key.read_text()),('/fixture/server-ca.pem',cert.read_text()),('/fixture/client-ca.pem',client_ca.read_text())]]
        variables={'role_path':str(ROOT/'ansible/roles/jenkins-plan-gateway'),'jenkins_admission_policy':{'certificate':'/fixture/server.crt','private_key':'/fixture/server.key','server_ca':'/fixture/server-ca.pem','peer_ca':'/fixture/client-ca.pem'},'jenkins_plan_gateway_secret_files':bindings}
        task=next(x for x in self.tasks('ansible/roles/jenkins-plan-gateway/tasks/main.yml') if x['name']=='Validate gateway and admission TLS before writing bindings')
        result=self.play([task],variables);self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        stray=copy.deepcopy(variables);stray['jenkins_plan_gateway_secret_files'].append({'path':'/etc/jenkins-plan-gateway/retired.pem','value':cert.read_text()})
        result=self.play([task],stray);self.assertNotEqual(result.returncode,0)
        variables['jenkins_admission_policy']['server_ca']='relative.pem';variables['jenkins_plan_gateway_secret_files'].append({'path':'relative.pem','value':cert.read_text()})
        result=self.play([task],variables);self.assertNotEqual(result.returncode,0)

    def test_watchdog_validate_branch_checks_key_pair_and_each_binding_path(self):
        task=next(item for item in self.tasks('ansible/roles/jenkins-watchdog/tasks/main.yml') if item['name']=='Validate recovery identity and binding names before writing secrets')
        environment=Environment();environment.globals['lookup']=lambda kind,path:Path(path).read_text()
        script=environment.from_string(task['command']['argv'][2]).render(role_path=str(ROOT/'ansible/roles/jenkins-watchdog'))
        keys=[]
        for number in range(2):
            key=self.base/('ssh-'+str(number))
            subprocess.run(['ssh-keygen','-q','-t','ed25519','-N','','-f',str(key)],check=True,capture_output=True)
            keys.append(key)
        good={'kind':'watchdog','public':keys[0].with_suffix('.pub').read_text().strip(),'private':keys[0].read_text(),'peer_bindings':[{'filename':'peer.pem'}],'controller_bindings':[{'filename':'controller.pem'}]}
        cases=[good,{**good,'private':keys[1].read_text()}]
        for field in ['peer_bindings','controller_bindings']:cases.append({**good,field:[{'filename':'../escape'}]})
        for index,data in enumerate(cases):
            result=subprocess.run(['python3','-c',script],input=json.dumps(data),text=True,capture_output=True)
            with self.subTest(index=index):self.assertEqual(result.returncode==0,index==0,result.stderr)

    def test_activation_and_existing_runtime_reconciliation_use_real_role_conditions(self):
        source=self.tasks('ansible/roles/jenkins-agent/tasks/main.yml')
        include=copy.deepcopy(next(x for x in source if x['name']=='Apply the complete peer runtime configuration'))
        start=copy.deepcopy(next(x for x in source if x['name']=='Enable and start Jenkins agent services'))
        handler=copy.deepcopy(self.tasks('ansible/roles/jenkins-agent/handlers/main.yml')[0])
        log=self.base/'systemd.log';runtime=self.base/'runtime.yml'
        include['include_tasks']=str(runtime)
        library=self.base/'library';library.mkdir();self.env['ANSIBLE_LIBRARY']=str(library)
        (library/'systemd.py').write_text("from ansible.module_utils.basic import AnsibleModule\nm=AnsibleModule(argument_spec={'name':{'type':'str'},'state':{'type':'str'},'enabled':{'type':'bool'},'daemon_reload':{'type':'bool'}})\nwith open("+repr(str(log))+",'a') as f:f.write(m.params['name']+' '+m.params['state']+'\\n')\nm.exit_json(changed=True)\n")
        names=['iac-deploy','iac-apps']
        started=['jenkins-agent@'+name+' started' for name in names];restarted=['jenkins-agent@'+name+' restarted' for name in names]
        for activated,changed,expected in [(False,True,[]),(False,False,[]),(True,False,started),(True,True,started+restarted)]:
            log.write_text('')
            runtime.write_text(yaml.safe_dump([{'name':'Synthetic runtime change','debug':{'msg':'fixture'},'changed_when':changed,'notify':'Restart Jenkins agents'}]))
            result=self.play([include,start],{'jenkins_agent_activate':activated,'jenkins_agent_instances':[{'name':name} for name in names]},[handler])
            with self.subTest(activated=activated,changed=changed):
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                # A staged run never starts or restarts a remoting service.
                self.assertEqual(log.read_text().splitlines(),expected,result.stdout)

    def test_profile_assertions_keep_ct110_at_two_identities(self):
        # The real role assertions, run against synthetic inventories: CT110
        # (peer) never takes a third identity, and the group fixes the profile.
        source=self.tasks('ansible/roles/jenkins-agent/tasks/main.yml')
        tasks=[copy.deepcopy(next(x for x in source if x['name']==name)) for name in
               ['Validate the agent profile against the inventory group','Validate Jenkins agent configuration']]
        peer=['iac-deploy','iac-apps'];pr=['iac-validate','iac-review','iac-docbot']
        defaults=yaml.safe_load((ROOT/'ansible/roles/jenkins-agent/defaults/main.yml').read_text())
        def variables(profile,names,public=None):
            return {**{key:defaults[key] for key in ['jenkins_agent_base_dir','jenkins_agent_config_dir','jenkins_agent_jar_path']},
                    'ci_toolchain_bom':{'jenkins':{'agent_jar':{'sha256':'0'*64}}},'jenkins_agent_controller_url':'http://192.168.1.107:8080',
                    'jenkins_agent_profile':profile,'jenkins_agent_instances':[{'name':name} for name in names],
                    'jenkins_agent_egress_targets':{name:[] for name in names},
                    'jenkins_agent_public_egress':public if public is not None else {name:('any443' if profile=='peer' or name!='iac-review' else ['160.79.104.0/23']) for name in names}}
        cases=[('jenkins_agent','peer',peer,None,True),('jenkins_pr_agent','pr',pr,None,True),
               ('jenkins_agent','peer',peer+['iac-validate'],None,False),('jenkins_agent','peer',['iac-deploy'],None,False),
               ('jenkins_agent','pr',pr,None,False),('jenkins_pr_agent','peer',peer,None,False),
               ('jenkins_pr_agent','pr',pr+['iac-apps'],None,False),('jenkins_pr_agent','pr',['iac-validate','iac-review'],None,False),
               ('jenkins_agent','peer',peer,{'iac-deploy':'any443','iac-apps':['1.1.1.0/24']},False),
               ('jenkins_pr_agent','pr',pr,{name:'any443' for name in pr},False)]
        self.assertEqual(defaults['jenkins_agent_profile'],'peer')
        for group,profile,names,public,ok in cases:
            inventory=self.base/'inventory.yml'
            inventory.write_text(yaml.safe_dump({'all':{'children':{group:{'hosts':{'localhost':{'ansible_connection':'local'}}}}}}))
            path=self.base/'play.yml'
            path.write_text(yaml.safe_dump([{'name':'Synthetic profile fixture','hosts':'localhost','gather_facts':False,
                                             'vars':variables(profile,names,public),'tasks':tasks}]))
            result=subprocess.run(['ansible-playbook','-i',str(inventory),str(path)],env=self.env,text=True,capture_output=True)
            with self.subTest(group=group,profile=profile,names=names,public=public):
                self.assertEqual(result.returncode==0,ok,result.stdout+result.stderr)

    def test_converged_controller_rerun_skips_consumed_gate_but_changed_bytes_refuse(self):
        # Copy the real role tasks/templates, replacing only filesystem roots,
        # synthetic plugin metadata and the package query in this fixture.
        role=self.base/'project/ansible/roles/jenkins';(role/'tasks').mkdir(parents=True);(self.base/'templates').mkdir()
        for filename in ['jenkins.yaml.j2','jenkins.service.override.conf.j2']:shutil.copyfile(ROOT/'ansible/roles/jenkins/templates'/filename,self.base/'templates'/filename)
        tasks=self.tasks('ansible/roles/jenkins/tasks/config.yml')
        user=pwd.getpwuid(os.getuid()).pw_name;group=grp.getgrgid(os.getgid()).gr_name
        for task in tasks:
            if task.get('name')=='Validate desired controller mode and exclusive identities before convergence':
                task['assert']['that']=[value.replace("'/var/lib/jenkins'",repr(str(self.base/'home'))).replace("'/etc/systemd/system/jenkins.service.d'",repr(str(self.base/'service'))) for value in task['assert']['that']]
            if 'loop' in task and isinstance(task['loop'],list):
                for item in task['loop']:
                    if isinstance(item,dict):
                        if 'owner' in item:item['owner']=user
                        if 'group' in item:item['group']=group
            if task.get('name')=='Require fresh gate when deployed recovery helper bytes differ':task['when']=task['when'].replace("!= 'root'",'!= '+repr(user))
            if task.get('name')=='Inspect deployed recovery helper bytes without writing':task['stat']['path']=str(self.base/'helpers')+'/{{ item }}'
            if task.get('name')=='Read installed core before deciding no-op convergence':task['command']['argv']=['/bin/echo','2.568.3']
        (role/'tasks/config.yml').write_text(yaml.safe_dump(tasks))
        shutil.copyfile(ROOT/'ansible/roles/jenkins/tasks/config-write.yml',role/'tasks/config-write.yml')
        home=self.base/'home';(home/'casc').mkdir(parents=True,mode=0o750);(home/'plugins').mkdir()
        service=self.base/'service';service.mkdir(mode=0o755)
        plugin=home/'plugins/fixture.jpi';plugin.write_bytes(b'synthetic plugin')
        bom={'jenkins':{'core':{'package_version':'2.568.3'},'controller_executors_bootstrap':2,'managed_plugins':[{'id':'fixture','version':'1','sha256':hashlib.sha256(plugin.read_bytes()).hexdigest()}]}}
        helpers=self.base/'helpers';helpers.mkdir();sources=role.parents[2]/'scripts/jenkins';sources.mkdir(parents=True)
        for name in ['control.py','controller-maintenance.py']:
            shutil.copyfile(ROOT/'scripts/jenkins'/name,helpers/name);(helpers/name).chmod(0o500);shutil.copyfile(ROOT/'scripts/jenkins'/name,sources/name)
        ci=role.parents[2]/'ci';ci.mkdir();(ci/'toolchain-bom.yml').write_text(yaml.safe_dump(bom))
        variables={'role_path':str(role),'jenkins_home':str(home),'jenkins_casc_dir':str(home/'casc'),'jenkins_casc_config_path':str(home/'casc/jenkins.yaml'),'jenkins_systemd_override_dir':str(service),'jenkins_controller_mode':'bootstrap','jenkins_casc_nodes':[{'name':name,'description':'fixture','remote_fs':'/var/lib/jenkins-agent/'+name,'executors':1,'labels':name} for name in ['iac-deploy','iac-apps']],'ci_toolchain_bom':bom,'jenkins_controller_change_authorized':False,'jenkins_controller_watchdog_ready':False,'jenkins_controller_restore_tested_backup_ready':False,'jenkins_controller_change_authorization_id':'','jenkins_controller_watchdog_bundle_sha256':'','jenkins_controller_restore_test_evidence_id':''}
        setup=[]
        for source,destination,mode in [('jenkins.yaml.j2',home/'casc/jenkins.yaml','0640'),('jenkins.service.override.conf.j2',service/'10-casc.conf','0644')]:setup.append({'name':'Render synthetic existing configuration','template':{'src':source,'dest':str(destination),'mode':mode}})
        result=self.play(setup,variables);self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        convergence=[{'name':'Run real convergence decision','include_tasks':str(role/'tasks/config.yml')}]
        for _ in range(2):
            result=self.play(convergence,variables);self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn('Apply controller configuration only with a fresh one-use gate',result.stdout)
        for target,operation in [(home/'casc/jenkins.yaml','bytes'),(plugin,'bytes'),(home/'casc/jenkins.yaml','mode'),(home/'casc','mode'),(helpers/'controller-maintenance.py','bytes'),(helpers/'control.py','mode')]:
            original=target.read_bytes() if target.is_file() else None;mode=target.stat().st_mode&0o777
            if operation=='bytes':target.chmod(mode|0o200);target.write_bytes(original+b'# changed bytes\n');target.chmod(mode)
            else:target.chmod(0o777)
            result=self.play(convergence,variables)
            with self.subTest(target=str(target),operation=operation):
                self.assertNotEqual(result.returncode,0,result.stdout)
                self.assertIn('Planned Jenkins controller changes require explicit authorization',result.stdout+result.stderr)
            if original is not None:target.chmod(mode|0o200);target.write_bytes(original)
            target.chmod(mode)


if __name__=='__main__':unittest.main()
