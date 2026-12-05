# Deferred work

- source_spec: `_bmad-output/initiative-ci-only-execution/plan-t7910-engine-iac.md`
  summary: Switch the HA T7910 power flow to the deployed rewrite (`scripts/t7910-power/` on HA, branch `wt/t_ebbc878f`) after rebasing it on main, porting the engine behavior added after 2026-10-10 and verifying it with the real-HA harness.
  evidence: The live flow still runs `homeassistant/scripts/t7910_engine.py`, now tracked in the repository; the rewrite is deployed on HA but unused, and its branch predates the 2026-11 engine changes (PBS onboot grace, verify deadline, PBS VMID 249).

- source_spec: `_bmad-output/initiative-ci-only-execution/plan-t7910-engine-iac.md`
  summary: Quote-escape every helper state that `shell_command.t7910_advance` in `homeassistant/packages/t7910-power.yaml` interpolates (today only `t7910_failure` strips single quotes), so a stray quote cannot shift or break the engine's argv.
  evidence: PR #323 Claude review flagged it as shell injection; HA renders templated shell_commands with shlex.split and execs them without a shell, so there is no command execution, but an unbalanced quote makes shlex fail or re-splits arguments. Pre-existing in the verbatim import; the plan forbids behavior changes.
- source_spec: `_bmad-output/initiative-ci-only-execution/plan-t7910-engine-iac.md`
  summary: Make `do_power_off()` in `homeassistant/scripts/t7910_engine.py` stop treating a socket state of `unavailable`/`unknown` as off, so a transient integration outage cannot end the cycle with the host still powered and a "socket off" status.
  evidence: PR #323 Claude review (non-blocking); the code path finishes the cycle without requesting switch_turn_off. Pre-existing engine behavior, kept verbatim by this PR.
