#!/usr/bin/env python3
"""Run extracted role safety paths locally, with synthetic material and paths only."""
import copy
import functools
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
import yaml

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
    def play(self,tasks,variables=None,handlers=None,check=False):
        path=self.base/'play.yml';path.write_text(yaml.safe_dump([{'name':'Synthetic role boundary fixture','hosts':'localhost','gather_facts':False,'vars':variables or {},'tasks':tasks,'handlers':handlers or []}]))
        return subprocess.run(['ansible-playbook','-i','localhost,','-c','local',str(path)]+(['--check'] if check else []),env=self.env,text=True,capture_output=True)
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

    def controller_fixture(self):
        # Copy the real role tasks/templates, replacing only filesystem roots,
        # owners, the package query, plugin download and service restart.
        role=self.base/'project/ansible/roles/jenkins';(role/'tasks').mkdir(parents=True);shutil.copytree(ROOT/'ansible/roles/jenkins/templates',role/'templates');shutil.copytree(ROOT/'ansible/roles/jenkins/templates',self.base/'templates')
        user=pwd.getpwuid(os.getuid()).pw_name;group=grp.getgrgid(os.getgid()).gr_name
        home=self.base/'home';service=self.base/'service'
        roots=[("'/var/lib/jenkins'",repr(str(home))),("'/etc/systemd/system/jenkins.service.d'",repr(str(service)))]
        for name in ['config.yml','config-write.yml']:
            tasks=self.tasks('ansible/roles/jenkins/tasks/'+name)
            for task in tasks:
                if 'assert' in task:task['assert']['that']=[functools.reduce(lambda value,pair:value.replace(*pair),roots,value) for value in task['assert']['that']]
                if 'loop' in task and isinstance(task['loop'],list):
                    for item in task['loop']:
                        if isinstance(item,dict):item.update({key:{'owner':user,'group':group}[key] for key in ['owner','group'] if key in item})
                for module in ['file','template']:
                    if module in task:task[module].update({key:{'owner':user,'group':group}[key] for key in ['owner','group'] if key in task[module]})
                if 'command' in task and task['command'].get('argv',[None])[0]=='dpkg-query':task['command']['argv']=['/bin/echo','2.568.3']
                if 'community.general.jenkins_plugin' in task:task.pop('community.general.jenkins_plugin');task.pop('notify',None);task['debug']={'msg':'synthetic plugin already present'}
            (role/'tasks'/name).write_text(yaml.safe_dump(tasks))
        (home/'casc').mkdir(parents=True,mode=0o750);(home/'plugins').mkdir();service.mkdir(mode=0o755)
        plugin=home/'plugins/fixture.jpi';plugin.write_bytes(b'synthetic plugin')
        bom={'jenkins':{'core':{'package_version':'2.568.3'},'controller_executors_bootstrap':2,'managed_plugins':[{'id':'fixture','version':'1','sha256':hashlib.sha256(plugin.read_bytes()).hexdigest()}]}}
        ci=role.parents[2]/'ci';ci.mkdir();(ci/'toolchain-bom.yml').write_text(yaml.safe_dump(bom))
        variables={'role_path':str(role),'jenkins_home':str(home),'jenkins_casc_dir':str(home/'casc'),'jenkins_casc_config_path':str(home/'casc/jenkins.yaml'),'jenkins_systemd_override_dir':str(service),'jenkins_controller_mode':'bootstrap','jenkins_casc_nodes':[{'name':name,'description':'fixture','remote_fs':'/var/lib/jenkins-agent/'+name,'executors':1,'labels':name} for name in ['iac-deploy','iac-apps']],'ci_toolchain_bom':bom}
        # The gate inputs come from the role defaults, as for a caller that omits them.
        defaults=yaml.safe_load((ROOT/'ansible/roles/jenkins/defaults/main.yml').read_text())
        variables.update({key:defaults[key] for key in ['jenkins_controller_change_authorized','jenkins_controller_change_authorization_id','jenkins_controller_backup_id']})
        setup=[{'name':'Render synthetic existing configuration','template':{'src':str(role/'templates'/source),'dest':str(destination),'mode':mode}} for source,destination,mode in [('jenkins.yaml.j2',home/'casc/jenkins.yaml','0640'),('jenkins.service.override.conf.j2',service/'10-casc.conf','0644')]]
        result=self.play(setup,variables);self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        return role,home,service,plugin,variables

    def converge(self,role,variables,check=False):
        return self.play([{'name':'Run real convergence decision','include_tasks':str(role/'tasks/config.yml')}],variables,
                         handlers=[{'name':'Restart Jenkins','debug':{'msg':'synthetic restart'}}],check=check)

    def task_status(self,result,name):
        # Default callback: the first host status line after the task banner.
        after=result.stdout.split('TASK ['+name+']',1)
        if len(after)<2:return None
        return next((line.split(':',1)[0] for line in after[1].splitlines() if line.split(':',1)[0] in {'ok','changed','skipping','failed','fatal','included'}),None)

    def test_controller_write_path_needs_ad9_authorization_and_backup_id(self):
        role,home,service,plugin,variables=self.controller_fixture()
        include='Apply controller configuration only with AD-9 authorization'
        # Unchanged controller: the write branch is skipped and needs no gate.
        result=self.converge(role,variables);self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(self.task_status(result,include),'skipping',result.stdout)
        self.assertIsNone(self.task_status(result,'Validate AD-9 authorization for a controller configuration change'),result.stdout)
        # Check mode still reads the installed core, so the BOM compare does not fail on an empty result.
        result=self.converge(role,variables,check=True);self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(self.task_status(result,include),'skipping',result.stdout)
        authorized={'jenkins_controller_change_authorized':True,'jenkins_controller_change_authorization_id':'AD9-2026-12-21','jenkins_controller_backup_id':'jenkins-backup-20261221'}
        refusals=[{},{'jenkins_controller_change_authorized':True},{**authorized,'jenkins_controller_change_authorized':False}]
        for key in ['jenkins_controller_change_authorization_id','jenkins_controller_backup_id']:refusals+=[{**authorized,key:''},{**authorized,key:'   '},{**authorized,key:['list']}]
        drifts=[(home/'casc/jenkins.yaml','bytes'),(home/'casc/jenkins.yaml','mode'),(service/'10-casc.conf','bytes'),(plugin,'bytes'),(home/'casc','mode')]
        for target,operation in drifts:
            original=target.read_bytes() if target.is_file() else None;mode=target.stat().st_mode&0o777
            if operation=='bytes':target.chmod(mode|0o200);target.write_bytes(original+b'# changed bytes\n');target.chmod(mode)
            else:target.chmod(0o777)
            drifted=(target.read_bytes() if target.is_file() else None,target.stat().st_mode&0o777)
            for refusal in refusals:
                result=self.converge(role,{**variables,**refusal})
                with self.subTest(target=str(target),operation=operation,refusal=refusal):
                    self.assertNotEqual(result.returncode,0,result.stdout)
                    self.assertIn('requires an AD-9 change authorization',result.stdout+result.stderr)
                    self.assertIn('the id of a verified backup taken for this change',' '.join((result.stdout+result.stderr).split()))
                    self.assertEqual((target.read_bytes() if target.is_file() else None,target.stat().st_mode&0o777),drifted)
            if original is not None:target.chmod(mode|0o200);target.write_bytes(original)
            target.chmod(mode)
        # All three present: the write path runs and rewrites the drifted CasC file.
        casc=home/'casc/jenkins.yaml';expected=casc.read_bytes();casc.write_bytes(expected+b'# changed bytes\n')
        result=self.converge(role,{**variables,**authorized});self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(casc.read_bytes(),expected)

if __name__=='__main__':unittest.main()
