pipeline {
    agent any

    environment {
        // Ansible Vault password file path
        ANSIBLE_VAULT_PASSWORD_FILE = "${WORKSPACE}/ansible/.vault_pass"
    }

    options {
        // Keep last 10 builds
        buildDiscarder(logRotator(numToKeepStr: '10'))
        // Backstop only: each approval has its own 30-minute limit, and waiting
        // for the deployment lock must not use that time up.
        timeout(time: 180, unit: 'MINUTES')
        // Don't run concurrent builds
        disableConcurrentBuilds()
        // Enable ANSI color output
        ansiColor('xterm')
    }

    parameters {
        string(name: 'CHANGE_BASE', defaultValue: '', trim: true,
               description: 'Leave empty. To skip changes that cannot be deployed from here, start a build with the full SHA of the last commit to skip.')
    }

    stages {
        stage('Check Changes') {
            steps {
                // A saved plan never outlives its build: drop any tfplan an
                // earlier build left in this workspace, and clear the plan
                // record so only this build's Terraform Plan stage can set it.
                sh 'rm -f terraform/proxmox/tfplan'
                script {
                    env.HAS_TF_PLAN_CHANGES = 'false'
                    env.TF_PLAN_BUILD = ''
                    env.TF_PLAN_SHA256 = ''

                    // Everything since the last successful build, so a push of
                    // several commits and an earlier declined, timed-out or
                    // failed build are all covered. A git error fails the build.
                    def changes = sh(
                        script: './scripts/jenkins/changed-files.sh "$CHANGE_BASE" "$GIT_PREVIOUS_SUCCESSFUL_COMMIT"',
                        returnStdout: true
                    ).trim()

                    echo "Changed files:\n${changes}"

                    // Retired ESXi code is retained for history/state inspection only.
                    def changedFiles = changes.split('\n').findAll {
                        it.trim() && !it.startsWith('terraform/esxi/') && !it.startsWith('terraform/modules/esxi-vm/')
                    }

                    // Deletions stay in changedFiles: a commit that only removes
                    // terraform/<env>/<service>.tf is exactly the commit that has
                    // to reach terraform plan/apply. Every playbook match below
                    // checks that the playbook still exists.

                    // --- Determine if build is needed at all ---
                    def buildPaths = ['terraform/', 'ansible/', 'scripts/', 'Jenkinsfile']
                    env.SHOULD_BUILD = 'false'
                    for (path in buildPaths) {
                        if (changedFiles.any { it.startsWith(path) }) {
                            env.SHOULD_BUILD = 'true'
                            break
                        }
                    }

                    if (env.SHOULD_BUILD == 'false') {
                        currentBuild.description = 'Skipped: docs/non-IaC changes only'
                        echo 'No infrastructure changes detected. Skipping remaining stages.'
                        return
                    }

                    // --- Classify changes ---
                    env.NEEDS_TF_PROXMOX = changedFiles.any {
                        it.startsWith('terraform/proxmox/') || it.startsWith('terraform/modules/')
                    }.toString()
                    env.NEEDS_TF = env.NEEDS_TF_PROXMOX
                    env.NEEDS_ANSIBLE_LINT = changedFiles.any { it.startsWith('ansible/') }.toString()

                    // Broad-impact paths: only syntax-check, no auto-deploy
                    def broadImpactPrefixes = [
                        'ansible/roles/common/',
                        'ansible/roles/docker/',
                        'ansible/inventory/group_vars/',
                        'terraform/modules/',
                    ]

                    def playbooks = [] as Set
                    def unmatchedFiles = []

                    for (file in changedFiles) {
                        // Skip non-IaC files and broad-impact paths
                        if (!buildPaths.any { file.startsWith(it) }) continue
                        if (broadImpactPrefixes.any { file.startsWith(it) }) continue
                        // Skip files that don't need playbook matching
                        if (file == 'Jenkinsfile') continue
                        if (file.startsWith('scripts/')) continue
                        if (file.startsWith('ansible/inventory/group_vars/')) continue
                        if (file.startsWith('ansible/requirements.yml')) continue
                        if (file.startsWith('ansible/ansible.cfg')) continue

                        def matched = false

                        // 1. Terraform service file: <service>.tf -> deploy-<service>.yml
                        def tfMatcher = (file =~ /^terraform\/proxmox\/([^\/]+)\.tf$/)
                        def tfServiceName = tfMatcher ? tfMatcher[0][1] : null
                        tfMatcher = null  // Discard Matcher before CPS checkpoint
                        if (tfServiceName) {
                            // Skip non-service tf files
                            if (!['versions', 'provider', 'variables', 'main', 'provisioning', 'pve-cluster'].contains(tfServiceName)) {
                                def candidate = "deploy-${tfServiceName}.yml"
                                if (fileExists("ansible/playbooks/${candidate}")) {
                                    playbooks.add(candidate)
                                    matched = true
                                }
                            } else {
                                matched = true  // Infrastructure file, no playbook needed
                            }
                        }

                        // 2. Ansible role: roles/<role>/** -> deploy-<role>.yml
                        if (!matched) {
                            def roleMatcher = (file =~ /^ansible\/roles\/([^\/]+)\//)
                            def roleName = roleMatcher ? roleMatcher[0][1] : null
                            roleMatcher = null  // Discard Matcher before CPS checkpoint
                            if (roleName) {
                                def candidate = "deploy-${roleName}.yml"
                                if (fileExists("ansible/playbooks/${candidate}")) {
                                    playbooks.add(candidate)
                                    matched = true
                                }
                            }
                        }

                        // 3. Playbook file itself: deploy-*.yml
                        if (!matched) {
                            def pbMatcher = (file =~ /^ansible\/playbooks\/(deploy-[^\/]+\.yml)$/)
                            def pbName = pbMatcher ? pbMatcher[0][1] : null
                            pbMatcher = null  // Discard Matcher before CPS checkpoint
                            if (pbName && fileExists("ansible/playbooks/${pbName}")) {
                                playbooks.add(pbName)
                                matched = true
                            }
                        }

                        // 4. Host vars: host_vars/<host>.yml -> deploy-<host>.yml
                        if (!matched) {
                            def hvMatcher = (file =~ /^ansible\/inventory\/host_vars\/([^\/\.]+)/)
                            def hostName = hvMatcher ? hvMatcher[0][1] : null
                            hvMatcher = null  // Discard Matcher before CPS checkpoint
                            if (hostName) {
                                def candidate = "deploy-${hostName}.yml"
                                if (fileExists("ansible/playbooks/${candidate}")) {
                                    playbooks.add(candidate)
                                    matched = true
                                }
                            }
                        }

                        if (!matched) {
                            unmatchedFiles.add(file)
                        }
                    }

                    // These run only from the Mac (AD-1 control-plane, AD-16), so
                    // never offer them for approval here: an approval nobody may
                    // give would come back in every later build.
                    def controlPlane = ['deploy-jenkins.yml', 'deploy-jenkins-agent.yml', 'deploy-cloudflared.yml', 'deploy-tfstate-pg.yml']
                    def manualPlaybooks = playbooks.findAll { controlPlane.contains(it) }.toList()
                    playbooks.removeAll(controlPlane)

                    // Set environment variables for downstream stages
                    // Note: Force unique() because CPS serialization may break Set behavior
                    env.ANSIBLE_PLAYBOOKS = playbooks.toList().unique().join(',')

                    // --- Summary ---
                    echo "=== Build Scope ==="
                    echo "Needs Terraform: ${env.NEEDS_TF}"
                    echo "Needs Ansible Lint: ${env.NEEDS_ANSIBLE_LINT}"

                    if (playbooks) {
                        echo "Playbooks to deploy: ${playbooks.join(', ')}"
                    } else {
                        echo "No specific playbooks to deploy."
                    }
                    if (manualPlaybooks) {
                        echo "WARNING: Run from the Mac, not from Jenkins: ${manualPlaybooks.join(', ')}"
                    }
                    if (unmatchedFiles) {
                        echo "WARNING: The following changed files could not be matched to a playbook:"
                        unmatchedFiles.each { echo "  - ${it}" }
                        echo "Please review and deploy manually if needed."
                    }

                    // Build description for quick visibility in build history
                    def desc = []
                    if (env.NEEDS_TF == 'true') desc.add('TF')
                    if (playbooks) desc.add(playbooks.join(', '))
                    if (manualPlaybooks) desc.add("⚠ from Mac: ${manualPlaybooks.join(', ')}")
                    if (unmatchedFiles) desc.add("⚠ ${unmatchedFiles.size()} unmatched")
                    if (!desc) desc.add('validate only')
                    currentBuild.description = desc.join(' | ')
                }
            }
        }

        stage('Setup') {
            when { environment name: 'SHOULD_BUILD', value: 'true' }
            steps {
                // Write Ansible Vault password to file
                withCredentials([string(credentialsId: 'ansible-vault-password', variable: 'VAULT_PASS')]) {
                    sh '''
                        echo "$VAULT_PASS" > $ANSIBLE_VAULT_PASSWORD_FILE
                        chmod 600 $ANSIBLE_VAULT_PASSWORD_FILE
                    '''
                }
                // Initialize Terraform providers
                // - For TF changes: only init the affected directory
                // - For Ansible deploy: initialize the active Proxmox inventory only
                script {
                    def initProxmox = (env.NEEDS_TF_PROXMOX == 'true' || env.ANSIBLE_PLAYBOOKS?.trim())
                    if (initProxmox) {
                        // No -reconfigure: with it, init offers to migrate the inventory
                        // copy terraform.tfstate in this directory and fails without input.
                        // The workspace was reconfigured to the local backend once by hand.
                        dir('terraform/proxmox') { sh 'terraform init -input=false' }
                    }
                    if (!initProxmox) {
                        echo 'Skipping Terraform init: no TF changes and no playbooks to deploy.'
                    }
                }
                // Generate Terraform secrets from Ansible Vault
                sh './scripts/get-secrets.sh'
                // Install Ansible Galaxy collections if not present
                dir('ansible') {
                    sh '''
                        if [ ! -d "collections/ansible_collections/community/docker" ] || \
                           [ ! -d "collections/ansible_collections/cloud/terraform" ]; then
                            echo "Installing Ansible Galaxy collections..."
                            ansible-galaxy collection install -r requirements.yml -p collections
                        else
                            echo "Ansible collections already installed, skipping..."
                        fi
                    '''
                }
            }
        }

        stage('Validate') {
            when { environment name: 'SHOULD_BUILD', value: 'true' }
            parallel {
                stage('Terraform Validate') {
                    when { environment name: 'NEEDS_TF_PROXMOX', value: 'true' }
                    steps {
                        dir('terraform/proxmox') {
                            sh 'terraform validate'
                            sh 'terraform fmt -check -recursive || echo "Warning: Some files need formatting"'
                        }
                    }
                }
                stage('Ansible Lint') {
                    when { environment name: 'NEEDS_ANSIBLE_LINT', value: 'true' }
                    steps {
                        dir('ansible') {
                            sh 'ansible-lint --version'
                            sh 'ansible-playbook playbooks/*.yml --syntax-check'
                        }
                    }
                }
            }
        }

        // Plan to deploy is one transaction under the lock every deploying job
        // shares (AD-4). Builds with nothing to deploy never wait for it.
        stage('Deploy') {
            when {
                beforeOptions true
                environment name: 'SHOULD_BUILD', value: 'true'
                anyOf {
                    environment name: 'NEEDS_TF_PROXMOX', value: 'true'
                    expression { env.ANSIBLE_PLAYBOOKS?.trim() }
                }
            }
            options { lock('iac-global') }
            stages {
                stage('Terraform Plan') {
                    when {
                        environment name: 'SHOULD_BUILD', value: 'true'
                        environment name: 'NEEDS_TF_PROXMOX', value: 'true'
                    }
                    steps {
                        dir('terraform/proxmox') {
                            script {
                                sh 'rm -f tfplan'
                                def exitCode = sh(
                                    script: 'terraform plan -out=tfplan -input=false -detailed-exitcode',
                                    returnStatus: true
                                )
                                if (exitCode == 1) {
                                    error 'Terraform plan failed'
                                }
                                env.HAS_TF_PLAN_CHANGES = (exitCode == 2) ? 'true' : 'false'
                                if (env.HAS_TF_PLAN_CHANGES == 'false') {
                                    echo 'No infrastructure changes detected in Terraform plan.'
                                } else {
                                    // Record which build wrote the plan and its digest;
                                    // Terraform Apply refuses any other plan file.
                                    def digest = sh(returnStdout: true, script: 'sha256sum tfplan | cut -d " " -f 1').trim()
                                    if (!(digest ==~ /[0-9a-f]{64}/)) {
                                        error 'Could not compute the sha256 of tfplan.'
                                    }
                                    env.TF_PLAN_SHA256 = digest
                                    env.TF_PLAN_BUILD = currentBuild.number.toString()
                                    echo "Saved plan for build ${env.TF_PLAN_BUILD}: sha256 ${digest}"
                                }
                            }
                        }
                    }
                }

                stage('Approval - Terraform Apply') {
                    when {
                        environment name: 'SHOULD_BUILD', value: 'true'
                        environment name: 'HAS_TF_PLAN_CHANGES', value: 'true'
                    }
                    steps {
                        script { assertPlanFromThisBuild() }
                        timeout(time: 30, unit: 'MINUTES') {
                            input message: 'Review the Terraform plan above. Proceed with apply?',
                                  ok: 'Apply'
                        }
                    }
                }

                stage('Terraform Apply') {
                    when {
                        environment name: 'SHOULD_BUILD', value: 'true'
                        environment name: 'HAS_TF_PLAN_CHANGES', value: 'true'
                    }
                    steps {
                        script { assertPlanFromThisBuild() }
                        dir('terraform/proxmox') {
                            // Apply only the file the Plan stage of this build wrote.
                            sh '''
                                set -eu
                                printf '%s  tfplan\\n' "$TF_PLAN_SHA256" | sha256sum --check --strict --status || {
                                    echo "tfplan does not match the plan this build recorded; refusing to apply." >&2
                                    exit 1
                                }
                                terraform apply -input=false tfplan
                            '''
                            // Keep one copy per state serial beside the state.
                            sh '''
                                set -eu
                                state=/var/lib/jenkins/terraform-state/iac-proxmox-lab/terraform.tfstate
                                serial=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["serial"])' "$state")
                                case "$serial" in ''|*[!0-9]*) echo "Cannot read the state serial" >&2; exit 1 ;; esac
                                install -d -m 0700 "$(dirname "$state")/backups"
                                install -m 0600 "$state" "$(dirname "$state")/backups/terraform.tfstate.serial-$serial"
                            '''
                        }
                    }
                }

                stage('Refresh Inventory') {
                    when {
                        environment name: 'SHOULD_BUILD', value: 'true'
                        anyOf {
                            environment name: 'NEEDS_TF', value: 'true'
                            expression { env.ANSIBLE_PLAYBOOKS?.trim() }
                        }
                    }
                    steps {
                        script {
                            // Only refresh workspaces that were initialized
                            def workspaces = []
                            if (env.NEEDS_TF_PROXMOX == 'true' || env.ANSIBLE_PLAYBOOKS?.trim()) {
                                workspaces.add('proxmox')
                            }
                            if (workspaces) {
                                sh "./scripts/refresh-terraform-state.sh ${workspaces.join(' ')}"
                            } else {
                                echo 'No workspaces to refresh.'
                            }
                        }
                    }
                }

                stage('Approval - Ansible Deploy') {
                    when {
                        environment name: 'SHOULD_BUILD', value: 'true'
                        expression { env.ANSIBLE_PLAYBOOKS?.trim() }
                    }
                    steps {
                        script {
                            def playbookList = env.ANSIBLE_PLAYBOOKS.split(',').collect { "  - ${it}" }.join('\n')
                            timeout(time: 30, unit: 'MINUTES') {
                                input message: "The following playbooks will be executed:\n${playbookList}\n\nProceed with Ansible deployment?",
                                      ok: 'Deploy'
                            }
                        }
                    }
                }

                stage('Ansible Deploy') {
                    when {
                        environment name: 'SHOULD_BUILD', value: 'true'
                        expression { env.ANSIBLE_PLAYBOOKS?.trim() }
                    }
                    steps {
                        dir('ansible') {
                            script {
                                def playbooks = env.ANSIBLE_PLAYBOOKS.split(',')
                                for (pb in playbooks) {
                                    echo "Deploying: ${pb}"
                                    sh "ansible-playbook playbooks/${pb}"
                                }
                            }
                        }
                    }
                }

                stage('Sync to Notion') {
                    when {
                        environment name: 'SHOULD_BUILD', value: 'true'
                        expression { env.ANSIBLE_PLAYBOOKS?.trim() }
                    }
                    steps {
                        catchError(buildResult: 'SUCCESS', stageResult: 'FAILURE') {
                            withCredentials([
                                string(credentialsId: 'notion-token', variable: 'NOTION_TOKEN'),
                                string(credentialsId: 'notion-database-id', variable: 'NOTION_DATABASE_ID')
                            ]) {
                                sh 'NOTION_DRY_RUN=false python3 scripts/sync-to-notion.py'
                            }
                        }
                    }
                }
            }
        }
    }

    post {
        always {
            // Cleanup sensitive files and the saved plan, whatever the result
            sh 'rm -f terraform/proxmox/tfplan'
            sh 'rm -f $ANSIBLE_VAULT_PASSWORD_FILE'
            sh 'rm -f terraform/proxmox/secrets.auto.tfvars'
            sh 'rm -f terraform/oci/secrets.auto.tfvars'
        }
        success {
            echo 'Pipeline completed successfully!'
        }
        failure {
            echo 'Pipeline failed. Check the logs for details.'
        }
    }
}

// Refuses unless this run is an ordinary build whose own Terraform Plan stage
// saved the plan. A Restart from Stage skips Check Changes and Terraform Plan
// and inherits the earlier build's environment (HAS_TF_PLAN_CHANGES included)
// while the workspace holds whatever an earlier build left; a Replay runs an
// edited script. Neither may apply: start a new build instead.
def assertPlanFromThisBuild() {
    def restarted = currentBuild.getBuildCauses('org.jenkinsci.plugins.pipeline.modeldefinition.causes.RestartDeclarativePipelineCause')
    def replayed = currentBuild.getBuildCauses('org.jenkinsci.plugins.workflow.cps.replay.ReplayCause')
    if (restarted || replayed) {
        error 'Terraform apply is refused in a restarted or replayed build. Start a new build so Terraform Plan runs again.'
    }
    if (env.TF_PLAN_BUILD != currentBuild.number.toString()) {
        error "The saved plan was not written by this build (recorded build: '${env.TF_PLAN_BUILD}', this build: ${currentBuild.number}); refusing to apply."
    }
    if (!(env.TF_PLAN_SHA256 ==~ /[0-9a-f]{64}/)) {
        error 'No plan digest was recorded in this build; refusing to apply.'
    }
}
