#!/bin/bash
# Run only on the authorized CT110 after deployment; never print secret values.
set -euo pipefail
[[ "$(id -u)" -eq 0 ]]
for identity in iac-deploy iac-apps iac-validate; do
    [[ "$(id -u "$identity")" -gt 0 ]]
    if id -nG "$identity" | tr ' ' '\n' | grep -Eq '^(sudo|docker)$'; then exit 1; fi
    [[ "$(stat -c %a "/var/lib/jenkins-agent/$identity")" == 700 ]]
    [[ "$(systemctl show "jenkins-agent@$identity" --value -p NoNewPrivileges)" == yes ]]
    [[ "$(systemctl show "jenkins-agent@$identity" --value -p ProtectControlGroups)" == yes ]]
    [[ "$(systemctl show "jenkins-agent@$identity" --value -p MemoryMax)" == 1610612736 ]]
    for other in iac-deploy iac-apps iac-validate; do
        [[ "$identity" != "$other" ]] || continue
        if runuser -u "$identity" -- test -r "/var/lib/jenkins-agent/$other"; then
            exit 1
        fi
    done
done
# The validation identity runs pull-request code: no marker group either.
if id -nG iac-validate | tr ' ' '\n' | grep -Eq '^jenkins-agent-markers$'; then exit 1; fi
[[ ! -e /var/run/docker.sock ]]
printf '%s\n' 'Account and remoting boundaries passed; task namespace/abort tests require actual admitted builds.'
