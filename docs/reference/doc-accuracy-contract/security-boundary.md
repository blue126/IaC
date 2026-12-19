# Credential Boundary and Accepted Risk

## Decision

- **Status:** Accepted risk
- **Accepted by:** Project owner
- **Date:** 2026-09-05; scope reduced on 2026-12-20
- **Scope:** Homelab credentials kept by hand in the owner's private Notion workspace.

The owner intentionally uses Notion as a private credential GUI and accepts the SaaS/account risk of keeping plaintext credentials in a third-party cloud service. The synchronizer `scripts/sync-to-notion.py` and the Jenkins post-deployment `Sync to Notion` stage, which the original decision also covered, were removed on 2026-12-20: no repository code or pipeline writes to Notion any more. Reintroducing an automated path requires a new decision.

The credentials stay in Notion until the OpenBao secret service is in production and they are moved there. Removing them is **not** a prerequisite for OINK, the repository consistency gate or AI doc-gardening. This decision does not claim the practice is generally safe, recommend it for shared projects or authorize expanding it.

## Residual Risk

Residual risk is credential disclosure through Notion account/workspace compromise or provider storage, page-history or export behavior. MFA state, Notion member access and cloud exports/backups are not verified by this contract and must not be claimed as controls.

## Hard Isolation Boundary

Acceptance ends at the owner's private Notion workspace. The following components must not read, consume or receive its content or any data derived from it:

- `tools/check-doc-claims.py` and its fixtures/report;
- `tools/doc-gardening/`, AI prompts, manifests, model outputs and run records;
- documentation GitHub Actions, their CI artifacts and Draft PR content;
- OINK/Hugo, GitHub Pages, rendered Markdown and `llms.txt`.

Those components must not read `.env`, Ansible Vault values or password files, Terraform `*.tfvars`/state secrets, Notion database content, passwords, API/integration tokens, private keys, credential-bearing connection strings, or masked/truncated/hash-for-display derivatives.

The detector may read only the repository paths declared by the six claims in [claim-registry.md](claim-registry.md). Doc-gardening may consume only its explicit single-document manifest and allowlisted, non-sensitive repository evidence. OINK remains a presentation plane and receives neither Notion data nor model/production credentials.

## Required Automation Evidence

The documentation automation remains acceptable only while deterministic tests demonstrate that:

1. the Phase 1 detector and report run without `.env`, Vault password files, Terraform state/secret files, network access or Notion credentials;
2. doc-gardening manifests, recorded outputs and validators reject secret sentinels without echoing them;
3. documentation CI uses read-only repository permission and contains no Notion, model or production secret path;
4. generated reports/manifests contain only the fields and evidence allowed by their versioned contracts;
5. no documentation workflow uses a Notion sync script or token.

A failure at this isolation boundary is a hard failure. It must not become `unknown`, be hidden by masking, retry with broader credentials, or be published. This hard failure applies to documentation automation; it does not retroactively revoke the separately accepted manual use of Notion.

## Review Triggers

Reassess this accepted risk before any of the following:

- the repository, homelab operations or Notion database become shared with additional people;
- any code or pipeline in this repository is to read from or write to Notion;
- the Notion database or credential fields gain broader access;
- Notion data is proposed as an AI/runtime oracle or enters an artifact, prompt, report, PR, OINK page or `llms.txt`;
- a Notion account, integration-token or credential disclosure incident occurs;
- the project moves beyond a personal homelab threat model.
