# Deferred work

- source_spec: `_bmad-output/initiative-ci-only-execution/plan-t7910-engine-iac.md`
  summary: Switch the HA T7910 power flow to the deployed rewrite (`scripts/t7910-power/` on HA, branch `wt/t_ebbc878f`) after rebasing it on main, porting the engine behavior added after 2026-10-10 and verifying it with the real-HA harness.
  evidence: The live flow still runs `homeassistant/scripts/t7910_engine.py`, now tracked in the repository; the rewrite is deployed on HA but unused, and its branch predates the 2026-11 engine changes (PBS onboot grace, verify deadline, PBS VMID 249).
