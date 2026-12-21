#!/usr/bin/env python3
"""Static contract for Jenkinsfile-peer, for lock names in every Jenkinsfile,
and for the change range, deployment lock, disableResume() and saved-plan
guard of the controller Jenkinsfile.

Reads repository files only. Groovy strings and comments are masked before
braces are matched, so shell text inside the pipeline cannot open or close a
block. Negative cases run the same checks on synthetic copies.
"""

from importlib.machinery import SourceFileLoader
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]
PEER = ROOT / "Jenkinsfile-peer"
CONTROLLER = ROOT / "Jenkinsfile"
jobs_contract = SourceFileLoader("peer_jobs_contract", str(ROOT / "tests/ci/jenkins-agent-jobs-test.py")).load_module()

# AD-1 control-plane playbooks and the AD-16 gateway backend: operator runs from the Mac.
CONTROL_PLANE_PLAYBOOKS = {"deploy-jenkins.yml", "deploy-jenkins-agent.yml", "deploy-jenkins-pr-agent.yml", "deploy-cloudflared.yml", "deploy-tfstate-pg.yml"}
LOCK_ARGUMENT = re.compile(r"\s*(?:resource\s*:\s*)?(['\"])iac-global\1\s*[,)]")
REQUIRED_OPTIONS = [
    "skipDefaultCheckout(true)",
    "disableConcurrentBuilds()",
    "disableResume()",
    "disableRestartFromStage()",
    "buildDiscarder(logRotator(numToKeepStr: '10'))",
    "timestamps()",
    "ansiColor('xterm')",
]
TOOL_ENVIRONMENT = [
    "'PATH=/opt/jenkins-toolchain/bin:/usr/bin:/bin'",
    "'TF_CLI_CONFIG_FILE=/opt/jenkins-toolchain/terraform.rc'",
    "'TF_IN_AUTOMATION=1'",
    "'CHECKPOINT_DISABLE=1'",
    "'ANSIBLE_COLLECTIONS_PATH=/opt/jenkins-toolchain/collections'",
]
INVENTORIES = "-i inventory/groups.yml -i inventory/terraform.yml -i inventory/oci/hosts.yml"
BOM = ROOT / "ci/toolchain-bom.yml"

# Plugin ids behind each step or directive Jenkinsfile-peer calls. None marks
# Groovy syntax or a core feature. An unlisted call fails the pin check, so a
# new step must be mapped (and its plugin pinned) before it is used.
STEP_PLUGINS = {
    "if": None, "try": None, "finally": None, "for": None, "while": None, "catch": None,
    "buildDiscarder": None, "logRotator": None,
    "pipeline": ["pipeline-model-definition"], "agent": ["pipeline-model-definition"],
    "label": ["pipeline-model-definition"], "options": ["pipeline-model-definition"],
    "stages": ["pipeline-model-definition"], "steps": ["pipeline-model-definition"],
    "script": ["pipeline-model-definition"], "skipDefaultCheckout": ["pipeline-model-definition"],
    "disableRestartFromStage": ["pipeline-model-definition"],
    "stage": ["pipeline-model-definition", "pipeline-stage-step"],
    "disableConcurrentBuilds": ["workflow-job"], "disableResume": ["workflow-job"],
    "timestamps": ["timestamper"], "ansiColor": ["ansicolor"], "lock": ["lockable-resources"],
    "withEnv": ["workflow-basic-steps"], "error": ["workflow-basic-steps"],
    "echo": ["workflow-basic-steps"], "timeout": ["workflow-basic-steps"],
    "sh": ["workflow-durable-task-step", "durable-task"], "dir": ["workflow-durable-task-step"],
    "input": ["pipeline-input-step"],
    "withCredentials": ["credentials-binding"], "file": ["credentials-binding", "plain-credentials"],
    "string": ["credentials-binding", "plain-credentials"],
    "sshUserPrivateKey": ["credentials-binding", "ssh-credentials"],
}
# Needed by any Pipeline-from-SCM job regardless of the steps it calls.
BASE_PLUGINS = ["workflow-job", "workflow-cps", "workflow-scm-step", "git", "mailer"]


def mask(text):
    """Blank the contents of Groovy strings and comments, keeping offsets."""
    out, index, length = list(text), 0, len(text)

    def blank(start, end):
        for position in range(start, end):
            if out[position] != "\n":
                out[position] = " "

    while index < length:
        if text.startswith("//", index):
            end = text.find("\n", index)
            end = length if end < 0 else end
            blank(index, end)
            index = end
        elif text.startswith("/*", index):
            end = text.find("*/", index + 2)
            end = length if end < 0 else end + 2
            blank(index, end)
            index = end
        elif text.startswith("'''", index) or text.startswith('"""', index):
            quote = text[index:index + 3]
            end = text.find(quote, index + 3)
            end = length if end < 0 else end + 3
            blank(index + 3, end - 3)
            index = end
        elif text[index] in "'\"":
            quote, end = text[index], index + 1
            while end < length and text[end] != quote and text[end] != "\n":
                end += 2 if text[end] == "\\" else 1
            blank(index + 1, end)
            index = end + 1
        else:
            index += 1
    return "".join(out)


def block_after(masked, position):
    """Return (open, close) offsets of the first {...} block at or after position."""
    start = masked.find("{", position)
    if start < 0:
        return None
    depth = 0
    for index in range(start, len(masked)):
        if masked[index] == "{":
            depth += 1
        elif masked[index] == "}":
            depth -= 1
            if depth == 0:
                return start, index
    return None


def calls(text, masked, name):
    """Offsets of code-level calls of name(...)."""
    return [match.start() for match in re.finditer(r"\b" + name + r"\s*[\(\[{]", masked)]


def spans(text, masked, name):
    return [span for span in (block_after(masked, offset) for offset in calls(text, masked, name)) if span]


def inside(position, span):
    return span is not None and span[0] < position < span[1]


def lock_problems(text, label="Jenkinsfile"):
    found, masked = [], mask(text)
    for offset in calls(text, masked, "lock"):
        argument = text[offset:].split("(", 1)[1] if "(" in text[offset:offset + 10] else ""
        if not LOCK_ARGUMENT.match(argument):
            found.append(f"{label}: lock() must name the literal 'iac-global'")
    return found


def first(text, needle, start=0):
    index = text.find(needle, start)
    return index if index >= 0 else None


def peer_credentials(jobs):
    for job in jobs.values():
        if job.get("pipeline") == "Jenkinsfile-peer":
            return job.get("credentials_by_stage", {})
    return {}


def ssh_args_without_master(config):
    match = re.search(r"^ssh_args\s*=\s*(.*)$", config, re.MULTILINE)
    words = match.group(1).split() if match else []
    kept, index = [], 0
    while index < len(words):
        if words[index] == "-o" and index + 1 < len(words) and re.match(r"Control(Master|Persist)=", words[index + 1]):
            index += 2
            continue
        kept.append(words[index])
        index += 1
    return " ".join(kept)


def peer_problems(text, jobs, ansible_cfg):
    found, masked = [], mask(text)

    def need(condition, message):
        if not condition:
            found.append(message)

    # Top level: agent, options and no build-wide timeout.
    options = block_after(masked, first(masked, "options") or 0)
    option_text = text[options[0]:options[1]] if options else ""
    for option in REQUIRED_OPTIONS:
        need(option in option_text, f"missing option {option}")
    need("timeout(" not in option_text, "no top-level timeout in options")
    need(re.search(r"^    agent \{ label 'iac-deploy' \}$", text, re.MULTILINE), "top-level agent must be label 'iac-deploy'")

    # The whole flow sits in lock('iac-global'), in try/finally.
    lock_calls = [offset for offset in calls(text, masked, "lock") if LOCK_ARGUMENT.match(text[offset:].split("(", 1)[1])]
    need(lock_calls, "Jenkinsfile-peer must call lock('iac-global')")
    lock = block_after(masked, lock_calls[0]) if lock_calls else None
    try_offset = first(masked, "try {")
    finally_offset = first(masked, "} finally {")
    need(try_offset is not None and finally_offset is not None, "flow must use try/finally")
    need(inside(try_offset or -1, lock) and inside(finally_offset or -1, lock), "try/finally must be inside the lock")
    cleanup = block_after(masked, finally_offset) if finally_offset is not None else None
    with_env = calls(text, masked, "withEnv")
    need(with_env and inside(with_env[0], lock) and with_env[0] < (try_offset or 0), "tool environment must wrap the try block")
    for variable in TOOL_ENVIRONMENT:
        need(variable in text[with_env[0]:try_offset or 0] if with_env else False, f"tool environment lacks {variable}")

    credential_spans = spans(text, masked, "withCredentials")
    need(credential_spans, "credentials must be bound with withCredentials")
    first_binding = min((span[0] for span in credential_spans), default=len(text))
    for span in credential_spans:
        need(inside(span[0], lock), "withCredentials must be inside the lock")

    # Ordered steps before the first credential binding.
    order = [
        ("marker check", first(text, 'test -r "$directory"')),
        ("busy refusal", first(text, "refusing before any credential binding")),
        ("marker write", first(text, '> "$MARKERS/iac-deploy/in-progress"')),
        ("source fetch", first(text, 'git -c credential.helper= fetch --no-tags "$SOURCE_URL" refs/heads/main')),
        ("SHA checkout", first(text, 'git checkout -q --detach "$PEER_SHA"')),
        ("HEAD check", first(text, 'test "$(git rev-parse HEAD)" = "$PEER_SHA"')),
        ("push SHA format", first(text, "if (!(pushed ==~ /[0-9a-f]{40}/)) {")),
        ("push SHA match", first(text, "if (pushed != env.PEER_SHA) {")),
        ("job list check", first(text, "lightweight_checkout:[[:space:]]*false")),
        ("backend refusal", first(text, "grep -q \\'backend \"local\"\\' terraform/proxmox/versions.tf")),
    ]
    for name, offset in order:
        need(offset is not None and inside(offset, lock), f"{name} missing or outside the lock")
        need(offset is not None and offset < first_binding, f"{name} must precede every credential binding")
    offsets = [offset for _, offset in order if offset is not None]
    need(offsets == sorted(offsets) and len(offsets) == len(order), "pre-credential steps are out of order")
    need("test -x \"$directory\"" in text and "for identity in iac-deploy iac-apps" in text, "marker check must cover both identities")
    need("set -C" in text and "$BUILD_URL" in text, "own marker must be written exclusively with the build URL")
    need(re.search(r"if \(backendStatus != 1\) \{\s*error '[^']*shared backend", text), "local backend must stop with a shared-backend message")
    # Pipeline drift (D4): Jenkins gives no load-time GIT_COMMIT under skipDefaultCheckout, so
    # the Gitea push SHA (webhook_after) must equal the SHA fetched from Gitea, anonymously.
    need("'SOURCE_URL=http://192.168.1.119:3000/homelab/IaC.git'" in text, "source must be the anonymous Gitea URL")
    need("github.com" not in text, "no GitHub fetch: Gitea is the source")
    need("GIT_COMMIT" not in masked, "the pipeline must not depend on GIT_COMMIT")
    need("def pushed = env.webhook_after ?: ''" in text, "push SHA must come from webhook_after")
    need(re.search(r"if \(!\(pushed ==~ /\[0-9a-f\]\{40\}/\)\) \{\s*error", text), "a build without a push SHA must stop")
    need(re.search(r"if \(pushed != env\.PEER_SHA\) \{\s*error", text), "pipeline drift must stop the build")

    # Ordered transaction steps.
    flow = [
        ("terraform init", first(text, "terraform init -input=false -lockfile=readonly")),
        ("terraform plan", first(text, 'terraform plan -input=false -lock-timeout=5m -var-file="$TF_VARS" -out=tfplan')),
        ("terraform approval", first(masked, "input ")),
        ("terraform apply", first(text, "terraform apply -input=false -lock-timeout=5m tfplan")),
        ("inventory refresh", first(text, "./scripts/refresh-terraform-state.sh proxmox")),
        ("ansible approval", first(masked, "input ", (first(masked, "input ") or 0) + 1)),
        ("ansible deploy", first(text, f"ansible-playbook {INVENTORIES} playbooks/deploy-n8n.yml\n")),
        ("ansible verify", first(text, f"ansible-playbook {INVENTORIES} playbooks/deploy-n8n.yml --tags verify")),
    ]
    flow_offsets = [offset for _, offset in flow]
    for name, offset in flow:
        need(offset is not None and inside(offset, lock), f"{name} missing or outside the lock")
    need(None not in flow_offsets and flow_offsets == sorted(flow_offsets), "transaction steps are out of order")
    need(len(re.findall(r"-lock-timeout=", text)) == 2, "plan and apply each carry -lock-timeout")

    # Approvals: two inputs, approvers only, each bounded by a timeout inside the lock, none under credentials.
    inputs = [match.start() for match in re.finditer(r"\binput message:", masked)]
    need(len(inputs) == 2, "exactly two input steps")
    timeouts = spans(text, masked, "timeout")
    for offset in inputs:
        need(re.match(r"input message:[^\n]*\n[^\n]*submitter: 'iac-approvers'", text[offset:]), "input must allow only iac-approvers")
        need(any(inside(offset, span) and inside(span[0], lock) for span in timeouts), "input must sit in a timeout inside the lock")
        need(not any(inside(offset, span) for span in credential_spans), "credentials must not span an input")
    for span in timeouts:
        need(re.match(r"timeout\(time: 60, unit: 'MINUTES'\)", text[text.rfind("timeout(", 0, span[0]):]), "approval timeout is 60 minutes")

    # Credentials: exactly the job list's stages, nothing from HCP.
    need("hcp" not in text.lower(), "no HCP reference in Jenkinsfile-peer")
    terraform_dirs = [span for span in spans(text, masked, "dir") if text[text.rfind("dir(", 0, span[0]):].startswith("dir('terraform/proxmox')")]
    ansible_dirs = [span for span in spans(text, masked, "dir") if text[text.rfind("dir(", 0, span[0]):].startswith("dir('ansible')")]
    bound = {"terraform": set(), "ansible": set()}
    for span in credential_spans:
        identifiers = set(re.findall(r"credentialsId: '([^']+)'", text[text.rfind("withCredentials", 0, span[0]):span[1]]))
        if any(inside(span[0], area) for area in terraform_dirs):
            bound["terraform"] |= identifiers
        elif any(inside(span[0], area) for area in ansible_dirs):
            bound["ansible"] |= identifiers
        else:
            found.append("withCredentials outside a terraform/proxmox or ansible directory step")
    expected = {stage: set(items) for stage, items in peer_credentials(jobs).items()}
    need(bound == expected, f"bound credentials {bound} differ from credentials_by_stage {expected}")
    need(set(re.findall(r"credentialsId: '([^']+)'", text)) == set().union(*expected.values()) if expected else False,
         "every credentialsId must come from credentials_by_stage")

    # Ansible: vault file in TMPDIR, no SSH master.
    need('mktemp "$TMPDIR/vault-pass.XXXXXX"' in text and "trap 'rm -f \"$vault_file\"' EXIT" in text, "vault password file lives in TMPDIR and is removed")
    ssh_args = re.search(r"'ANSIBLE_SSH_ARGS=([^']*)'", text)
    need(ssh_args and ssh_args.group(1) == ssh_args_without_master(ansible_cfg), "ANSIBLE_SSH_ARGS must equal ansible.cfg ssh_args without ControlMaster/ControlPersist")
    need(ssh_args and "Control" not in ssh_args.group(1), "ANSIBLE_SSH_ARGS must not keep an SSH master")

    # Cleanup proof precedes the only marker removal.
    cleanup_text = text[cleanup[0]:cleanup[1]] if cleanup else ""
    for needle in ["rm -f terraform/proxmox/tfplan terraform/proxmox/terraform.tfstate", "-name '*.auto.tfvars' -delete",
                   "-path ./terraform/proxmox/terraform.tfstate", 'find "$TMPDIR" -mindepth 1 -delete', 'find "$TMPDIR" -mindepth 1 -print',
                   # withCredentials inside dir() writes <dir>@tmp/secretFiles: check all of them, in and beside the workspace.
                   'set -- "$WORKSPACE"', 'set -- "$@" "${WORKSPACE}@tmp"', "find \"$@\" -path '*@tmp/secretFiles/*' -print",
                   # Process proof: only the JVM and the subtree of the cleanup step's top ancestor are exempt.
                   "/proc/[0-9]*", 'cat "/proc/$1/stat"', "top=$$", 'while parent="$(ppid_of "$top")" && [ "$parent" != "$jvm" ]',
                   '[ "$pid" = "$jvm" ] && continue', '[ "$ancestor" = "$top" ] && continue',
                   # The durable-task watcher of the previous sh step exits within 3 s: re-check for 15 s.
                   "until leftovers no; do", 'if [ "$attempt" -ge 8 ]; then', "leftovers yes || failed=1", "sleep 2"]:
        need(needle in cleanup_text, f"cleanup lacks {needle}")
    need(re.search(r"def cleaned = !markerWritten \? 0 : sh\(", cleanup_text), "a run without its own marker must not clean up")
    need("JENKINS_SERVER_COOKIE" not in text, "process proof must not exempt by JENKINS_SERVER_COOKIE")
    removal = first(text, 'rm -f "$marker"')
    need(text.count('rm -f "$marker"') == 1 and inside(removal or -1, cleanup), "the marker is removed only in finally")
    guard = re.search(r"if \(cleaned == 0 && markerWritten\) \{", text)
    need(guard and cleanup and inside(guard.start(), cleanup) and guard.start() < (removal or 0), "marker removal requires proven cleanup and an own marker")
    need('[ "$(cat "$marker")" = "$BUILD_URL" ]' in cleanup_text, "only this build's marker is removed")
    need(re.search(r"if \(cleaned != 0\) \{\s*error", cleanup_text), "unproven cleanup fails the build")
    return found


def stage_body(text, masked, name):
    """(open, close) of the block of stage('name')."""
    offset = first(text, f"stage('{name}')")
    return block_after(masked, offset) if offset is not None else None


def controller_problems(text):
    """The controller pipeline applies only a plan its own Terraform Plan stage saved."""
    found, masked = [], mask(text)

    def need(condition, message):
        if not condition:
            found.append(message)

    guard_def = re.search(r"^def assertPlanFromThisBuild\(\) \{", text, re.MULTILINE)
    guard = block_after(masked, guard_def.start()) if guard_def else None
    guard_text = text[guard[0]:guard[1]] if guard else ""
    need(guard, "assertPlanFromThisBuild() must be defined")
    for cause in ["org.jenkinsci.plugins.pipeline.modeldefinition.causes.RestartDeclarativePipelineCause",
                  "org.jenkinsci.plugins.workflow.cps.replay.ReplayCause"]:
        need(f"currentBuild.getBuildCauses('{cause}')" in guard_text, f"guard must look up {cause}")
    need(re.search(r"if \(restarted \|\| replayed\) \{\s*error", guard_text), "restarted or replayed builds must be refused")
    need(re.search(r"if \(env\.TF_PLAN_BUILD != currentBuild\.number\.toString\(\)\) \{\s*error", guard_text),
         "a plan recorded by another build must be refused")
    need(re.search(r"if \(!\(env\.TF_PLAN_SHA256 ==~ /\[0-9a-f\]\{64\}/\)\) \{\s*error", guard_text),
         "a missing plan digest must be refused")

    # A controller restart must end the build rather than resume a pending approval (AD-4).
    options = first(text, "options {")
    options_span = block_after(masked, options) if options is not None else None
    need(options_span and "disableResume()" in text[options_span[0]:options_span[1]],
         "the pipeline options must set disableResume()")

    check = stage_body(text, masked, "Check Changes")
    check_text = text[check[0]:check[1]] if check else ""
    for needle in ["sh 'rm -f terraform/proxmox/tfplan'", "env.TF_PLAN_BUILD = ''", "env.TF_PLAN_SHA256 = ''"]:
        need(needle in check_text, f"Check Changes must start with {needle}")
    early = first(check_text, "return")
    for needle in ["sh 'rm -f terraform/proxmox/tfplan'", "env.TF_PLAN_BUILD = ''"]:
        need(early is not None and (first(check_text, needle) or early) < early, f"{needle} must precede any early return")

    # Change range: every change since the last success, and git errors fail the build.
    need("./scripts/jenkins/changed-files.sh \"$CHANGE_BASE\" \"$GIT_PREVIOUS_SUCCESSFUL_COMMIT\"'" in check_text,
         "Check Changes must list files since the last successful build and fail on a git error")
    need("git diff" not in check_text and "HEAD~1" not in check_text, "Check Changes must not compare with the previous commit only")
    control_plane = re.search(r"def controlPlane = \[([^\]]*)\]", check_text)
    removal, export = first(check_text, "playbooks.removeAll(controlPlane)"), first(check_text, "env.ANSIBLE_PLAYBOOKS =")
    need(control_plane and set(re.findall(r"'([^']+)'", control_plane.group(1))) == CONTROL_PLANE_PLAYBOOKS,
         "the Mac-only playbooks must be the control-plane set")
    need(removal is not None and export is not None and removal < export, "Mac-only playbooks must be removed before the deploy list is set")
    # A GString candidate never equals a String, so removeAll(controlPlane) would keep it (build #298).
    adds = re.findall(r"playbooks\.add\(([^)]*\)?)\)", check_text)
    need(adds and all(arg.endswith(".toString()") for arg in adds), "every playbooks.add() argument must be a String (.toString())")

    # Deployment lock: one lock around every stage from plan to deploy, and only when there is something to deploy.
    deploy = stage_body(text, masked, "Deploy")
    deploy_text = text[deploy[0]:deploy[1]] if deploy else ""
    head = deploy_text.split("stages {", 1)[0]
    need("options { lock('iac-global') }" in head and "beforeOptions true" in head, "the Deploy stage must take iac-global after its when")
    need(len(calls(text, masked, "lock")) == 1, "iac-global must be taken exactly once")
    for name in ["Terraform Plan", "Approval - Terraform Apply", "Terraform Apply", "Refresh Inventory",
                 "Approval - Ansible Deploy", "Ansible Deploy"]:
        need(inside(first(text, f"stage('{name}')") or -1, deploy), f"{name} must run inside the Deploy stage")
    for name in ["Approval - Terraform Apply", "Approval - Ansible Deploy"]:
        span = stage_body(text, masked, name)
        need(span and re.search(r"timeout\(time: 30, unit: 'MINUTES'\) \{\s*input message:", text[span[0]:span[1]]),
             f"{name} must be bounded while it holds the lock")

    plan = stage_body(text, masked, "Terraform Plan")
    plan_text = text[plan[0]:plan[1]] if plan else ""
    order = [first(plan_text, "sh 'rm -f tfplan'"), first(plan_text, "terraform plan -out=tfplan"),
             first(plan_text, "sha256sum tfplan"), first(plan_text, "env.TF_PLAN_SHA256 = digest"),
             first(plan_text, "env.TF_PLAN_BUILD = currentBuild.number.toString()")]
    need(None not in order and order == sorted(order), "Terraform Plan must clear, plan, then record build and digest")

    approval = stage_body(text, masked, "Approval - Terraform Apply")
    approval_text = text[approval[0]:approval[1]] if approval else ""
    call, prompt = first(approval_text, "assertPlanFromThisBuild()"), first(approval_text, "input message:")
    need(call is not None and prompt is not None and call < prompt, "the guard must run before the apply approval")

    apply = stage_body(text, masked, "Terraform Apply")
    apply_text = text[apply[0]:apply[1]] if apply else ""
    call, digest, run = (first(apply_text, "assertPlanFromThisBuild()"),
                         first(apply_text, "sha256sum --check --strict --status"),
                         first(apply_text, "terraform apply -input=false tfplan"))
    need(None not in (call, digest, run) and call < digest < run, "Terraform Apply must run the guard and the digest check before apply")
    need(text.count("terraform apply") == 1, "terraform apply must appear only in Terraform Apply")

    post = block_after(masked, first(masked, "post {") or len(text))
    always = block_after(masked, first(masked, "always {", post[0]) or len(text)) if post else None
    need(always and "sh 'rm -f terraform/proxmox/tfplan'" in text[always[0]:always[1]], "post always must remove tfplan")
    return found


def step_names(text):
    """Code-level calls in a pipeline: name(...), name {...}, name 'x' and name key: value."""
    masked = mask(text)
    names = set(re.findall(r"(?<![\w.])([A-Za-z_]\w*)\s*[({]", masked))
    names |= set(re.findall(r"(?<![\w.])([A-Za-z_]\w*)[ \t]+(?:['\"]|[A-Za-z_]\w*\s*:)", masked))
    return names


def bom_pins(text):
    """id -> {version, sha256} from jenkins.plugin_upgrade.lock, overridden by jenkins.pipeline_plugins.

    A small indentation reader, so this always-run contract needs no PyYAML.
    """
    sections = {("jenkins", "plugin_upgrade", "lock"): {}, ("jenkins", "pipeline_plugins"): {}}
    stack, current, item_indent = [], None, -1
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        item = re.match(r"^ *- id: *(\S+)\s*$", line)
        if item:
            stack = [entry for entry in stack if entry[0] < indent]
            target = sections.get(tuple(key for _, key in stack))
            current = target.setdefault(item.group(1), {}) if target is not None else None
            item_indent = indent
            continue
        key = re.match(r"^ *([A-Za-z0-9_]+):(.*)$", line)
        if not key:
            continue
        if current is not None and indent == item_indent + 2 and key.group(1) in ("version", "sha256"):
            current[key.group(1)] = key.group(2).strip().strip('"')
            continue
        if indent <= item_indent:
            current = None
        stack = [entry for entry in stack if entry[0] < indent] + [(indent, key.group(1))]
    pins = dict(sections[("jenkins", "plugin_upgrade", "lock")])
    pins.update(sections[("jenkins", "pipeline_plugins")])
    return pins


def pin_problems(text, bom_text):
    found, pins, required = [], bom_pins(bom_text), set(BASE_PLUGINS)
    for name in sorted(step_names(text)):
        if name not in STEP_PLUGINS:
            found.append(f"step {name} has no plugin mapping")
        else:
            required |= set(STEP_PLUGINS[name] or [])
    for plugin in sorted(required):
        pin = pins.get(plugin, {})
        if not pin.get("version") or not re.fullmatch(r"[0-9a-f]{64}", pin.get("sha256", "")):
            found.append(f"plugin {plugin} lacks a version and sha256 pin in ci/toolchain-bom.yml")
    return found


def jenkinsfiles():
    return sorted(
        path for path in ROOT.rglob("Jenkinsfile*")
        if path.is_file() and not any(part.startswith(".") or part in {"collections", "node_modules"} for part in path.relative_to(ROOT).parts)
    )


class LockNameTests(unittest.TestCase):
    def test_every_jenkinsfile_lock_names_iac_global(self):
        files = jenkinsfiles()
        self.assertIn(PEER, files)
        for path in files:
            with self.subTest(path=path.name):
                self.assertEqual(lock_problems(path.read_text(), path.name), [])

    def test_wrong_or_variable_lock_names_fail(self):
        for body in ["lock('other') {}", 'lock(name) {}', "lock(resource: lockName) {}", "lock(label: 'iac-global') {}", "lock('iac-global-2') {}"]:
            with self.subTest(body=body):
                self.assertTrue(lock_problems(body))

    def test_literal_lock_forms_pass(self):
        for body in ["lock('iac-global') {}", 'lock("iac-global") {}', "lock(resource: 'iac-global') {}",
                     "lock(resource: 'iac-global', inversePrecedence: true) {}", "// lock(x) in a comment\nsh 'echo lock(y)'"]:
            with self.subTest(body=body):
                self.assertEqual(lock_problems(body), [])


class PeerPipelineTests(unittest.TestCase):
    def setUp(self):
        self.text = PEER.read_text()
        self.jobs = jobs_contract.parse_jobs((ROOT / "ci/agent-jobs.yml").read_text())
        self.cfg = (ROOT / "ansible/ansible.cfg").read_text()

    def check(self, text):
        return peer_problems(text, self.jobs, self.cfg)

    def assertRefused(self, old, new, count=1):
        self.assertIn(old, self.text)
        self.assertTrue(self.check(self.text.replace(old, new, count)), f"accepted: {old!r} -> {new!r}")

    def test_repository_pipeline_passes(self):
        self.assertEqual(self.check(self.text), [])

    def test_missing_options_or_top_level_timeout_fail(self):
        for option in ["disableResume()", "disableRestartFromStage()", "skipDefaultCheckout(true)"]:
            with self.subTest(option=option):
                self.assertRefused("        " + option + "\n", "")
        self.assertRefused("        ansiColor('xterm')\n", "        ansiColor('xterm')\n        timeout(time: 60, unit: 'MINUTES')\n")

    def test_wrong_lock_name_fails(self):
        self.assertRefused("lock('iac-global')", "lock('iac-other')")

    def test_other_identity_busy_or_unreadable_refuses_before_credentials(self):
        # Moving the marker check after a binding, or dropping one identity or the readability test, fails.
        self.assertRefused("for identity in iac-deploy iac-apps", "for identity in iac-deploy")
        self.assertRefused('if ! test -r "$directory" || ! test -x "$directory"; then', 'if false; then')
        self.assertRefused("refusing before any credential binding", "refusing")

    def test_local_backend_refusal_is_required_before_init(self):
        self.assertRefused("if (backendStatus != 1) {", "if (false) {")
        self.assertRefused("grep -q \\'backend \"local\"\\' terraform/proxmox/versions.tf", "true")
        self.assertRefused("Switch it to the shared backend", "Switch it")

    def test_pipeline_drift_check_is_required(self):
        self.assertRefused("if (!(pushed ==~ /[0-9a-f]{40}/)) {", "if (false) {")
        self.assertRefused("if (pushed != env.PEER_SHA) {", "if (false) {")
        self.assertRefused("def pushed = env.webhook_after ?: ''", "def pushed = env.PEER_SHA")
        self.assertRefused('test "$(git rev-parse HEAD)" = "$PEER_SHA"', "true")
        self.assertRefused("git -c credential.helper= fetch", "git fetch")
        self.assertRefused("http://192.168.1.119:3000/homelab/IaC.git", "https://github.com/blue126/IaC.git")

    def test_git_commit_dependency_is_refused(self):
        self.assertRefused("def pushed = env.webhook_after ?: ''",
                           "if (!(env.GIT_COMMIT ==~ /[0-9a-f]{40}/)) { error 'no GIT_COMMIT' }\n                                        def pushed = env.webhook_after ?: ''")

    def test_cleanup_without_watcher_retry_fails(self):
        self.assertRefused("until leftovers no; do", "until true; do")
        self.assertRefused('if [ "$attempt" -ge 8 ]; then', 'if true; then')
        self.assertRefused("def cleaned = !markerWritten ? 0 : sh(", "def cleaned = sh(")

    def test_input_outside_timeout_or_by_anyone_fails(self):
        self.assertRefused("submitter: 'iac-approvers'", "submitter: 'authenticated'")
        self.assertRefused("timeout(time: 60, unit: 'MINUTES') {\n", "if (true) {\n")

    def test_credentials_spanning_an_input_fail(self):
        # Move the Terraform approval into the apply binding.
        approval = re.search(r"timeout\(time: 60, unit: 'MINUTES'\) \{\n\s*input message:[^\n]*\n[^\n]*\n\s*\}\n", self.text).group(0)
        moved = self.text.replace(approval, "", 1).replace(
            "sh 'terraform apply -input=false -lock-timeout=5m tfplan'",
            approval + "sh 'terraform apply -input=false -lock-timeout=5m tfplan'",
        )
        self.assertNotEqual(moved, self.text)
        self.assertTrue(self.check(moved))

    def test_hcp_or_unlisted_credential_fails(self):
        self.assertRefused("credentialsId: 'ansible-deploy-ssh'", "credentialsId: 'hcp-proxmox-deploy'")
        self.assertRefused("credentialsId: 'ansible-deploy-ssh'", "credentialsId: 'ansible-approved-scope'")
        jobs = jobs_contract.parse_jobs((ROOT / "ci/agent-jobs.yml").read_text().replace("terraform: [proxmox-deploy]", "terraform: [proxmox-deploy, extra]"))
        self.assertTrue(peer_problems(self.text, jobs, self.cfg))

    def test_terraform_without_lock_timeout_fails(self):
        self.assertRefused("terraform apply -input=false -lock-timeout=5m tfplan", "terraform apply -input=false tfplan")

    def test_ssh_master_or_missing_cleanup_proof_fails(self):
        self.assertRefused("-o ConnectTimeout=10 -o StrictHostKeyChecking=no", "-o ControlMaster=auto -o ConnectTimeout=10 -o StrictHostKeyChecking=no")
        for needle in ['find "$TMPDIR" -mindepth 1 -delete', "-path '*@tmp/secretFiles/*'", "/proc/[0-9]*", "rm -f terraform/proxmox/tfplan"]:
            with self.subTest(needle=needle):
                self.assertRefused(needle, "true", -1)

    def test_secret_files_check_of_workspace_tmp_only_fails(self):
        start = self.text.index('                                    set -- "$WORKSPACE"\n')
        end = self.text.index("                                    # Every process of this UID")
        only_workspace = (
            '                                    secret_files="${WORKSPACE}@tmp/secretFiles"\n'
            '                                    if [ -e "$secret_files" ] && [ -n "$(find "$secret_files" -mindepth 1 -print)" ]; then\n'
            '                                        failed=1\n'
            '                                    fi\n'
        )
        self.assertTrue(self.check(self.text[:start] + only_workspace + self.text[end:]))

    def test_cookie_based_process_exemption_fails(self):
        self.assertRefused('[ "$ancestor" = "$top" ] && continue',
                           'grep -qaF -- "JENKINS_SERVER_COOKIE=$JENKINS_SERVER_COOKIE" "$proc/environ" && continue')
        self.assertRefused("top=$$", "top=1")

    def test_state_copy_left_in_workspace_fails(self):
        self.assertRefused(" terraform/proxmox/terraform.tfstate ansible/.vault_pass", " ansible/.vault_pass")

    def test_marker_removed_without_proof_fails(self):
        self.assertRefused("if (cleaned == 0 && markerWritten) {", "if (markerWritten) {")
        self.assertRefused("if (cleaned != 0) {\n", "if (false) {\n")
        self.assertRefused('[ "$(cat "$marker")" = "$BUILD_URL" ]', "true")

    def test_every_pipeline_plugin_is_pinned(self):
        self.assertEqual(pin_problems(self.text, BOM.read_text()), [])
        pins = bom_pins(BOM.read_text())
        # pipeline_plugins wins over plugin_upgrade.lock for the same id.
        self.assertEqual(pins["git"]["version"], "5.10.1")
        self.assertEqual(pins["mailer"]["version"], "534.v1b_36f5864073")

    def test_missing_pin_or_unmapped_step_fails(self):
        bom = BOM.read_text()
        for plugin in ["lockable-resources", "ansicolor", "workflow-job"]:
            with self.subTest(plugin=plugin):
                entry = re.search(r"\n    - id: " + plugin + r"\n(?:      .*\n)+", bom).group(0)
                self.assertTrue(pin_problems(self.text, bom.replace(entry, "\n")))
        mailer = re.search(r"\n      - id: mailer\n(?:        .*\n)+", bom).group(0)
        self.assertTrue(pin_problems(self.text, bom.replace(mailer, "\n")))
        self.assertTrue(pin_problems(self.text.replace("echo \"Resolved", "archiveArtifacts 'x'\necho \"Resolved"), bom))

    def test_masking_ignores_braces_in_shell_text(self):
        masked = mask("a { sh '''awk '{ x }' ''' } b")
        self.assertEqual(block_after(masked, 0), (2, 26))


class ControllerPipelineTests(unittest.TestCase):
    def setUp(self):
        self.text = CONTROLLER.read_text()

    def assertRefused(self, old, new, count=1):
        self.assertIn(old, self.text)
        self.assertTrue(controller_problems(self.text.replace(old, new, count)), f"accepted: {old!r} -> {new!r}")

    def test_repository_pipeline_passes(self):
        self.assertEqual(controller_problems(self.text), [])

    def test_restart_or_replay_check_is_required(self):
        self.assertRefused("if (restarted || replayed) {", "if (false) {")
        self.assertRefused("causes.RestartDeclarativePipelineCause", "causes.Other")
        self.assertRefused("replay.ReplayCause", "replay.Other")

    def test_plan_from_another_build_or_without_digest_is_refused(self):
        self.assertRefused("if (env.TF_PLAN_BUILD != currentBuild.number.toString()) {", "if (false) {")
        self.assertRefused("if (!(env.TF_PLAN_SHA256 ==~ /[0-9a-f]{64}/)) {", "if (false) {")
        self.assertRefused("env.TF_PLAN_BUILD = currentBuild.number.toString()", "env.TF_PLAN_BUILD = env.BUILD_ID_X")

    def test_apply_without_guard_or_digest_check_is_refused(self):
        guard = "script { assertPlanFromThisBuild() }\n                        dir('terraform/proxmox') {"
        self.assertRefused(guard, "dir('terraform/proxmox') {")
        self.assertRefused("sha256sum --check --strict --status", "true")
        self.assertRefused("script { assertPlanFromThisBuild() }\n                        timeout(", "timeout(")

    def test_tfplan_cleanup_is_required(self):
        self.assertRefused("            sh 'rm -f terraform/proxmox/tfplan'\n            sh 'rm -f $ANSIBLE", "            sh 'rm -f $ANSIBLE")
        self.assertRefused("                sh 'rm -f terraform/proxmox/tfplan'\n                script {\n                    env.HAS", "                script {\n                    env.HAS")
        self.assertRefused("env.TF_PLAN_SHA256 = ''", "env.X = ''")
        self.assertRefused("sh 'rm -f tfplan'", "echo 'kept'")

    def test_previous_commit_only_or_swallowed_git_error_is_refused(self):
        self.assertRefused('./scripts/jenkins/changed-files.sh "$CHANGE_BASE" "$GIT_PREVIOUS_SUCCESSFUL_COMMIT"', "git diff --name-only HEAD~1 HEAD")
        self.assertRefused('"$GIT_PREVIOUS_SUCCESSFUL_COMMIT"\'', '"$GIT_PREVIOUS_SUCCESSFUL_COMMIT" || true\'')

    def test_control_plane_playbooks_are_never_offered(self):
        self.assertRefused("playbooks.removeAll(controlPlane)", "playbooks.size()")
        self.assertRefused("'deploy-jenkins-agent.yml', ", "")
        self.assertRefused("playbooks.add(candidate.toString())", "playbooks.add(candidate)")
        self.assertRefused("playbooks.add(pbName.toString())", "playbooks.add(\"${pbName}\")")

    def test_deploy_without_the_lock_or_an_approval_limit_is_refused(self):
        self.assertRefused("            options { lock('iac-global') }\n", "")
        self.assertRefused("                beforeOptions true\n", "")
        self.assertRefused("timeout(time: 30, unit: 'MINUTES') {", "script {")
        self.assertRefused("stage('Deploy')", "stage('Other')")

    def test_resumable_pipeline_is_refused(self):
        self.assertRefused("        disableResume()\n", "")

    def test_second_apply_path_is_refused(self):
        self.assertRefused("sh 'ansible-lint --version'", "sh 'terraform apply -auto-approve'")


if __name__ == "__main__":
    unittest.main()
