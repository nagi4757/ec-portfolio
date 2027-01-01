# Access Terraform root

This root owns the **inline policies** of the two IAM Identity Center permission
sets that run the Demo root: `ECPortfolioTerraformPlan` and
`ECPortfolioTerraformApply`. Its purpose is that those policies are changed
through reviewed code, never by hand in the console.

```
ECPortfolioAccessAdmin            manual, one-time console bootstrap
        |  runs
        v
infra/terraform/access            owns two inline policies, nothing else
        |  grants
        v
ECPortfolioTerraformPlan / ECPortfolioTerraformApply
        |  run
        v
infra/terraform/demo
```

Two rules keep the boundary: the Demo root never manages the permissions it runs
with, and this root never manages the permission set it runs as.

## Scope

| Managed here | Not managed here (stays in the Identity Center console) |
| --- | --- |
| `aws_ssoadmin_permission_set_inline_policy.plan` | The permission sets themselves: name, session duration, relay state, description, tags |
| `aws_ssoadmin_permission_set_inline_policy.apply` | AWS managed and customer managed policy attachments, permissions boundary |
| | Account assignments |
| | `ECPortfolioAccessAdmin` and every other permission set |

The permission sets are read with `data "aws_ssoadmin_permission_set"` by name.
A renamed or replaced permission set stops the plan instead of receiving a
policy meant for another one.

The inline policy resource owns the whole document. Whatever this root renders
replaces the live policy on apply, which is why adoption is gated on the
rendered document being semantically identical to the exported one.

## Who runs it

Only the `ECPortfolioAccessAdmin` permission set, through a local profile named
`ec-portfolio-access-admin`. `identity.tf` checks the caller before any Identity
Center read, so running this root as Plan, Apply or Bootstrap fails immediately.

Plan and Apply are never granted Identity Center, identity store or
Organizations actions; `policy_guardrails.tf` reports any such grant.

## Backend

The existing state bucket, with its own key and namespace:

| Setting | Value | Why |
| --- | --- | --- |
| `key` | `access/terraform.tfstate` | Separate from `demo/` and `bootstrap/` |
| `workspace_key_prefix` | `access/env:` | The S3 backend lists `<workspace_key_prefix>/` on every run. Keeping that prefix under `access/` lets the access-admin `s3:ListBucket` grant stay inside the access namespace |
| `use_lockfile` | `true` | Lock object `access/terraform.tfstate.tflock` |

Only the default workspace is used. Any other workspace would live under
`access/env:/`, where the access-admin has no object permission.

```sh
sed "s/ACCOUNT_ID/<account id>/" backend.hcl.example > backend.hcl   # backend.hcl is ignored by Git
```

## One-time manual bootstrap

Done once by an Identity Center administrator in the console. After it, Plan and
Apply policy changes need no console work.

1. **Collect values.**
   - IAM Identity Center > Settings: the instance ID (`ssoins-...`).
   - Organizations: whether this account is the management account. It is,
     which is why the policy carries `ManagementAccountInlinePolicyProvisioning`
     (see the note under the policy).
   - Permission sets: the IDs (`ps-...`) of `ECPortfolioTerraformPlan` and
     `ECPortfolioTerraformApply`.
   - IAM > Roles, search `AWSReservedSSO_ECPortfolioTerraform`: the Plan and
     Apply role names, needed by the discovery, and their ARNs (path included),
     needed by the policy.
   - The state bucket: `ec-portfolio-terraform-state-<account id>-ap-northeast-1`.
2. **Create the permission set.** Create permission set > Custom permission set.
   Inline policy: the document below with the seven placeholders replaced. No AWS
   managed policy, no customer managed policy, no permissions boundary. Name
   `ECPortfolioAccessAdmin`, session duration 1 hour, no relay state.
3. **Assign it.** AWS accounts > the Demo account > Assign users or groups: your
   own user only, permission set `ECPortfolioAccessAdmin`. Wait for provisioning
   to succeed.
4. **Add the local profile** (outside the repository):
   ```ini
   [profile ec-portfolio-access-admin]
   sso_session = ec-portfolio
   sso_account_id = <account id>
   sso_role_name = ECPortfolioAccessAdmin
   region = ap-northeast-1
   ```
5. **Verify (read-only).**
   ```sh
   aws sts get-caller-identity --profile ec-portfolio-access-admin            # AWSReservedSSO_ECPortfolioAccessAdmin_*
   aws sso-admin list-instances --profile ec-portfolio-access-admin           # succeeds
   aws s3api list-objects-v2 --bucket <state bucket> --prefix 'access/env:/' --max-keys 1 \
     --profile ec-portfolio-access-admin                                      # succeeds (empty)
   aws s3api list-objects-v2 --bucket <state bucket> --prefix 'demo/' --max-keys 1 \
     --profile ec-portfolio-access-admin                                      # must be AccessDenied
   ```
6. **Declare the freeze.** From the first discovery until the import has
   converged, nobody edits the Plan or Apply inline policy in the console.

### `ECPortfolioAccessAdmin` inline policy

Maintained by hand; this root does not manage it. Change it only by repeating
step 2.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "SsoInstanceDiscovery",
      "Effect": "Allow",
      "Action": "sso:ListInstances",
      "Resource": "*"
    },
    {
      "Sid": "SsoPermissionSetLookup",
      "Effect": "Allow",
      "Action": ["sso:ListPermissionSets", "sso:DescribePermissionSet"],
      "Resource": [
        "arn:aws:sso:::instance/<INSTANCE_ID>",
        "arn:aws:sso:::permissionSet/<INSTANCE_ID>/*"
      ]
    },
    {
      "Sid": "SsoProvisioningStatusRead",
      "Effect": "Allow",
      "Action": [
        "sso:DescribePermissionSetProvisioningStatus",
        "sso:ListPermissionSetsProvisionedToAccount"
      ],
      "Resource": [
        "arn:aws:sso:::instance/<INSTANCE_ID>",
        "arn:aws:sso:::account/<ACCOUNT_ID>"
      ]
    },
    {
      "Sid": "SsoTargetPermissionSetRead",
      "Effect": "Allow",
      "Action": [
        "sso:GetInlinePolicyForPermissionSet",
        "sso:ListManagedPoliciesInPermissionSet",
        "sso:ListCustomerManagedPolicyReferencesInPermissionSet",
        "sso:GetPermissionsBoundaryForPermissionSet",
        "sso:ListTagsForResource",
        "sso:ListAccountsForProvisionedPermissionSet",
        "sso:ListAccountAssignments"
      ],
      "Resource": [
        "arn:aws:sso:::instance/<INSTANCE_ID>",
        "arn:aws:sso:::permissionSet/<INSTANCE_ID>/<PLAN_PS_ID>",
        "arn:aws:sso:::permissionSet/<INSTANCE_ID>/<APPLY_PS_ID>",
        "arn:aws:sso:::account/<ACCOUNT_ID>"
      ]
    },
    {
      "Sid": "SsoTargetInlinePolicyWrite",
      "Effect": "Allow",
      "Action": [
        "sso:PutInlinePolicyToPermissionSet",
        "sso:ProvisionPermissionSet"
      ],
      "Resource": [
        "arn:aws:sso:::instance/<INSTANCE_ID>",
        "arn:aws:sso:::permissionSet/<INSTANCE_ID>/<PLAN_PS_ID>",
        "arn:aws:sso:::permissionSet/<INSTANCE_ID>/<APPLY_PS_ID>",
        "arn:aws:sso:::account/<ACCOUNT_ID>"
      ]
    },
    {
      "Sid": "ProvisionedRoleDriftRead",
      "Effect": "Allow",
      "Action": [
        "iam:GetRole",
        "iam:ListRolePolicies",
        "iam:GetRolePolicy",
        "iam:ListAttachedRolePolicies"
      ],
      "Resource": [
        "arn:aws:iam::<ACCOUNT_ID>:role/aws-reserved/sso.amazonaws.com/*AWSReservedSSO_ECPortfolioTerraformPlan_*",
        "arn:aws:iam::<ACCOUNT_ID>:role/aws-reserved/sso.amazonaws.com/*AWSReservedSSO_ECPortfolioTerraformApply_*"
      ]
    },
    {
      "Sid": "ManagementAccountInlinePolicyProvisioning",
      "Effect": "Allow",
      "Action": "iam:PutRolePolicy",
      "Resource": [
        "<PLAN_RESERVED_ROLE_ARN>",
        "<APPLY_RESERVED_ROLE_ARN>"
      ]
    },
    {
      "Sid": "CustomerManagedPolicyRead",
      "Effect": "Allow",
      "Action": [
        "iam:GetPolicy",
        "iam:GetPolicyVersion",
        "iam:ListPolicyVersions"
      ],
      "Resource": [
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformPlanFrontendRead",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformPlanGithubIamRead",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformPlanPhase5F1Read",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformPlanPhase5F2aRead",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformPlanRuntimeInputRead",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformPlanMeasurementStack",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioDbPortForwarding",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioEc2SessionAccess",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioPhase5BFrontendDeploy",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioPhase5CRuntimeDeploy",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioPhase5EFrontendCICDApply",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioPreMigrationSnapshot",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformApplyEcrRead",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformApplyOriginTls",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformApplyPhase5F1",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformApplyPhase5F2a",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformApplySpotFoundation",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformApplyEcsApplication",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioOriginEipAssociation",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformApplyMeasurementStack",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformPlanRuntimeOrchestration",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformApplyRuntimeOrchestration",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformApplyColdStandby",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioColdStandbyOperator",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformApplyCustomDomain",
        "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformApplyCognito"
      ]
    },
    {
      "Sid": "OriginTlsPolicyVersionWrite",
      "Effect": "Allow",
      "Action": "iam:CreatePolicyVersion",
      "Resource": "arn:aws:iam::<ACCOUNT_ID>:policy/ECPortfolioTerraformApplyOriginTls"
    },
    {
      "Sid": "AccessStateBucketList",
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::<STATE_BUCKET>",
      "Condition": {
        "StringEquals": {
          "s3:prefix": [
            "access/env:/",
            "access/terraform.tfstate",
            "access/terraform.tfstate.tflock"
          ]
        }
      }
    },
    {
      "Sid": "AccessStateObjects",
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject"],
      "Resource": "arn:aws:s3:::<STATE_BUCKET>/access/terraform.tfstate"
    },
    {
      "Sid": "AccessStateLock",
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
      "Resource": "arn:aws:s3:::<STATE_BUCKET>/access/terraform.tfstate.tflock"
    }
  ]
}
```

Deliberately absent: `sso:CreatePermissionSet`, `sso:DeletePermissionSet`,
`sso:UpdatePermissionSet`, `sso:TagResource`, `sso:UntagResource`,
`sso:DeleteInlinePolicyFromPermissionSet`, account assignment and policy
attachment actions, every `sso-directory`, `identitystore` and `organizations`
action, IAM role lifecycle actions (`iam:CreateRole`, `iam:DeleteRole`,
`iam:UpdateRole`, `iam:DeleteRolePolicy`, `iam:AttachRolePolicy`,
`iam:DetachRolePolicy`, trust policy and permissions boundary changes), IAM
policy mutation other than `OriginTlsPolicyVersionWrite`
(`iam:CreatePolicy`, `iam:CreatePolicyVersion` on any other policy,
`iam:SetDefaultPolicyVersion`, `iam:DeletePolicyVersion`, `iam:DeletePolicy`,
`iam:TagPolicy`, `iam:UntagPolicy`), and any access to workload resources or to
the Demo state.

`CustomerManagedPolicyRead`: the Plan and Apply permission sets also carry
customer managed policies (6 and 14). They are read-only here so that their
content can be baselined and reviewed; the list is exactly the policies the two
permission sets reference, as the discovery records them. A new reference means
a new ARN in this statement, never a wildcard. The eleventh Apply policy,
`ECPortfolioTerraformApplySpotFoundation`, was listed here before it was
attached (see [Phase 6C-3 Spot foundation permissions](#phase-6c-3-spot-foundation-permissions)).
The twelfth, `ECPortfolioTerraformApplyEcsApplication`, follows the same rule:
the console update of this statement waits until the discovery shows the
attachment (see [Phase 6C-4 ECS application permissions](#phase-6c-4-ecs-application-permissions)).
The thirteenth, `ECPortfolioOriginEipAssociation`, follows the same rule (see
[Phase 6C-5 D3 origin EIP association](#phase-6c-5-d3-origin-eip-association)).
So do the sixth Plan policy, `ECPortfolioTerraformPlanMeasurementStack`, and the
fourteenth Apply policy, `ECPortfolioTerraformApplyMeasurementStack` (see
[Phase 6C-5c measurement stack permissions](#phase-6c-5c-measurement-stack-permissions)),
and the cold standby policies: the seventh Plan policy and the fifteenth to
seventeenth Apply policies (see
[Phase 6C-5c cold standby runtime permissions](#phase-6c-5c-cold-standby-runtime-permissions)).
The eighteenth Apply policy, the rehearsal policy, was removed after the
rehearsal (see [Removing the rehearsal policy](#removing-the-rehearsal-policy)).

`OriginTlsPolicyVersionWrite`: rotating the `X-Origin-Verify` token ends with
CloudFront sending the new token (step `OR4` in the runtime README). That needs
`cloudfront:UpdateDistribution` on the Demo API distribution, and the Apply
permission set has no such permission. The attempt stopped on that
AccessDenied without changing anything, while the origin already accepted both
tokens. The Apply inline policy has no room left and all ten of its customer
managed policy slots are taken, so the permission is added as a new version of
`ECPortfolioTerraformApplyOriginTls`. No Apply customer managed policy grants a
CloudFront action. That one already owns the Terraform changes on the API
origin side, and `X-Origin-Verify` is the origin protection between CloudFront
and that origin. The new version adds exactly one statement and leaves the
existing ones unchanged:

```json
{
  "Sid": "UpdateExactDemoApiDistribution",
  "Effect": "Allow",
  "Action": "cloudfront:UpdateDistribution",
  "Resource": "arn:aws:cloudfront::<ACCOUNT_ID>:distribution/<API_DISTRIBUTION_ID>"
}
```

- AccessAdmin creates that version with
  `iam:CreatePolicyVersion --set-as-default`, on this one policy ARN only.
- `iam:CreatePolicyVersion` alone can create a version and make it the default,
  so `iam:SetDefaultPolicyVersion` is not granted.
- The policy holds three versions. The new one makes four, and a roll-forward
  rollback would make five, the quota. `iam:DeletePolicyVersion` is therefore
  not granted yet; a later change that needs a sixth version needs it first.
- A rollback is a roll-forward: a new version carrying the previous document,
  created with `--set-as-default`. Pointing the default back at an existing
  version would need `iam:SetDefaultPolicyVersion`, which stays out until a
  change actually requires it.
- AccessAdmin can already rewrite the Apply inline policy, so this adds no new
  way to raise Apply's permissions. It is still limited to one ARN.

This statement cannot be verified read-only. The first `CreatePolicyVersion`
is its verification, followed by `iam:GetPolicy`, `iam:GetPolicyVersion` and
`iam:ListPolicyVersions` on the policy, and by a discovery to confirm that
nothing else changed.

It replaces `PreMigrationSnapshotPolicyVersionWrite`, which allowed the same
action on `ECPortfolioPreMigrationSnapshot` only for the DB phase (Phase B) of
the rotation. That policy's version 2 added `rds:ModifyDBInstance` on the exact
Demo DB instance ARN (`ModifyExactDemoDbInstance`), and that version stays in
effect. With the recovery complete, AccessAdmin keeps no write to that policy.

`s3:prefix` values: `access/env:/` is the prefix the S3 backend actually lists
with. The two state keys are the rest of the access namespace. Whether a
prefix-conditioned `s3:ListBucket` also makes S3 answer 404 rather than 403 for
the not-yet-existing state object is not documented; gate G5 verifies it.

`ManagementAccountInlinePolicyProvisioning`: this account is the Organizations
management account. There, Identity Center performs the IAM operations of a
provisioning with the credentials of the caller instead of its service-linked
role, whose provisioning statement excludes the management account. Rewriting
the inline policy of an existing reserved role needs `iam:PutRolePolicy`; the
reads it needs come from `ProvisionedRoleDriftRead`. It is granted on the two
exact role ARNs only. Creating, deleting or re-shaping roles, attachments,
trust or boundaries is outside what this root does. A provisioning that fails
with `not authorized to perform: iam:<action>` is a STOP: the action is
reviewed, never added by reflex.

### Changing the `ECPortfolioAccessAdmin` policy

The document above is the source of truth; the console only ever receives a
rendering of it from merged `main`.

1. Merge the change to this document first.
2. Render the document from merged `main` with the placeholders filled, and
   compare the SHA-256 of the rendering with the one recorded in the change
   before pasting it. A rendering taken from an unmerged branch is not used.
3. In the console, replace the inline policy of `ECPortfolioAccessAdmin` with
   the rendering, and let Identity Center provision it.
4. Verify read-only, as `ec-portfolio-access-admin`: the step 5 checks of the
   bootstrap, the reserved role reads (`iam:GetRole`, `iam:ListRolePolicies`,
   `iam:GetRolePolicy`, `iam:ListAttachedRolePolicies`), `iam:GetPolicy` and
   `iam:ListPolicyVersions` on each of the 26 customer managed policies, and
   an AccessDenied from `iam:GetPolicy` on an AWS managed policy outside the
   list (for example `arn:aws:iam::aws:policy/ReadOnlyAccess`).
5. Run the discovery again; its baseline must equal the previous one.

## Discovery and baseline

```sh
AWS_PROFILE=ec-portfolio-access-admin \
PLAN_ROLE_NAME=<Plan reserved role name> \
APPLY_ROLE_NAME=<Apply reserved role name> \
OUT_DIR="$HOME/.ec-portfolio-access-baseline/$(date +%Y%m%dT%H%M%S)" \
scripts/discover-permission-sets.sh
```

Read-only; it stops at the first failure and never retries. It refuses to run
as anyone but `ECPortfolioAccessAdmin` and refuses an `OUT_DIR` inside a Git
work tree, because the export carries account and principal IDs. It writes:

- `<permission set>.inline-policy.json`: the inline policy exactly as Identity
  Center returns it.
- `baseline.txt`: raw and canonical SHA-256 of each policy, statement count,
  size, metadata, attachments, boundary, provisioned accounts, assignments and
  the reserved role comparison.

It stops if a provisioned role does not carry the current inline policy: an
earlier change was never provisioned, and adopting that state would hide it.

Two baselines are compared with:

```sh
diff <(grep -v '^discovered_at=' "$OLD/baseline.txt") <(grep -v '^discovered_at=' "$NEW/baseline.txt")
```

## Adoption gates

Every gate must pass before the next one starts. Plan files and baselines stay
outside the repository.

| Gate | Action | Pass condition |
| --- | --- | --- |
| G0 | One-time bootstrap | All four step 5 checks behave as listed |
| G1 | Discovery | Completes without STOP |
| G2 | Baseline | Digests recorded; the freeze starts |
| G3 | Reproduce | `policy_plan.tf` and `policy_apply.tf` rebuild each exported statement with `aws_iam_policy_document`, Sid for Sid |
| G4 | Static checks | `terraform fmt -check`, `terraform init -backend-config=backend.hcl`, `terraform validate` |
| G5 | First run on the empty key | `init` lists `access/env:/` and the first `plan` reads a missing `access/terraform.tfstate` as empty state |
| G6 | First plan | Saved plan; `scripts/policy-gate.sh verify-import-plan` passes; summary `Plan: 2 to import, 0 to add, 0 to change, 0 to destroy.` |
| G7 | Freeze re-check | A new discovery's baseline equals G2 |
| G8 | Import | Separate approval; `terraform apply <saved plan>` reports `2 imported, 0 added, 0 changed, 0 destroyed` |
| G9 | Convergence | `terraform plan -input=false -detailed-exitcode` exits 0 with `No changes.`; a new discovery's baseline equals G2 |
| G10 | Cleanup | A follow-up change removes `imports.tf`; the plan still exits 0 |

G6 in commands:

```sh
terraform plan -input=false -out="$PRIVATE_DIR/access-import.tfplan"
terraform show -json "$PRIVATE_DIR/access-import.tfplan" > "$PRIVATE_DIR/access-import.plan.json"
scripts/policy-gate.sh verify-import-plan "$PRIVATE_DIR/access-import.plan.json" \
  "aws_ssoadmin_permission_set_inline_policy.plan=$BASELINE_DIR/ECPortfolioTerraformPlan.inline-policy.json" \
  "aws_ssoadmin_permission_set_inline_policy.apply=$BASELINE_DIR/ECPortfolioTerraformApply.inline-policy.json"
```

`verify-import-plan` fails unless the plan imports exactly those two addresses,
changes no managed resource, and each rendered policy is semantically identical
to its export.

### STOP conditions

Stop and report the exact API and error; do not widen a permission, switch
profile or retry:

- any AccessDenied, including the G5 backend calls
  (`Unable to list objects ... with prefix "access/env:/"`,
  `Unable to access object "access/terraform.tfstate"`);
- a discovery STOP: no inline policy, provisioning drift, provisioning outside
  this account, wrong caller;
- a plan with any create, update, replace or delete, or a policy mismatch;
- a baseline that changed between G2 and G7 or G9.

## Rollback and break-glass

- **Before G8:** nothing to undo; the apply never ran.
- **Hand ownership back to the console** without touching AWS:
  ```hcl
  removed {
    from = aws_ssoadmin_permission_set_inline_policy.plan
    lifecycle {
      destroy = false
    }
  }
  ```
  (and the same for `.apply`), reviewed through a normal plan.
- **A bad policy change (after adoption):** revert the change and apply; the
  provider writes and provisions the previous document.
- **Provisioning failed after a write:** Identity Center then holds the new
  policy while the role still has the old one, and a plan shows no difference.
  Run `aws sso-admin provision-permission-set --target-type ALL_PROVISIONED_ACCOUNTS`
  as the access-admin and re-run the discovery to confirm the reserved role
  matches.
- **Break-glass:** an Identity Center administrator can always restore a policy
  in the console from the baseline export or from the rendered document of the
  last applied commit. The next plan of this root then shows the difference to
  reconcile.

## Guardrails

`policy_guardrails.tf` holds two kinds of guardrail.

- **Check blocks: warnings.** An inline policy that exceeds the Identity Center
  size limit (10,240 non-whitespace characters), allows a whole service or `*`,
  combines Allow with NotAction, or grants an Identity Center, identity store or
  Organizations action is reported as a warning. These do not stop a plan or an
  apply. They stay warnings while existing policies are adopted and become
  blocking preconditions after cleanup.
- **The Phase 6C-5 D3 Apply inline EIP guardrail: fail-closed.** It is a
  `lifecycle.precondition` on `aws_ssoadmin_permission_set_inline_policy.apply`
  (`permission_sets.tf`), with its condition in `policy_guardrails.tf`. It fails
  when an Allow statement of the Apply inline policy grants
  `ec2:AssociateAddress` or `ec2:DisassociateAddress`: by name in any case,
  through a `*` or `?` wildcard, through Allow with NotAction, or through an
  action name with characters outside an IAM action name. A violation stops the
  plan and the apply, so the document is never written to the permission set.
  It covers the Apply inline policy only; the customer managed policy
  `ECPortfolioOriginEipAssociation` grants `ec2:AssociateAddress` by design and
  is outside this root (see
  [Phase 6C-5 D3 origin EIP association](#phase-6c-5-d3-origin-eip-association)).
- **The Phase 6C-5c cold standby guardrails: fail-closed.** One more
  `lifecycle.precondition` on each inline policy resource, with its condition in
  `policy_guardrails.tf`. Neither inline policy may grant a Step Functions,
  DynamoDB or EventBridge action, an EventBridge Scheduler action outside the
  exact list it already has, or any of the actions the cold standby customer
  managed policies own: starting or stopping an instance or a database,
  changing a network interface attribute (owned by the rehearsal policy until
  it was removed), managing a Systems Manager document,
  or putting or deleting an Auto Scaling scheduled action. A `*`, a service
  wildcard, a pattern that matches one of those actions, an action name with
  characters outside an IAM action name and Allow with NotAction all count as a
  grant. Those grants exist only in the reviewed customer managed policies (see
  [Phase 6C-5c cold standby runtime permissions](#phase-6c-5c-cold-standby-runtime-permissions)).

## Changing a policy after adoption

A Demo change that adds AWS resources changes the access policies in the same
development phase, in its own change applied first: Apply gets the mutations it
needs, and Plan gets the reads that the post-apply convergence plan will make.
An AccessDenied in a Demo plan is fixed here, never in the console.

## Phase 6C-3 Spot foundation permissions

Phase 6C-3 adds the ECS on EC2 Spot foundation to the Demo root: 24 resources
(ECS cluster and capacity provider, Spot launch template, Auto Scaling group and
lifecycle hook, host IAM role, instance profile and inline policies, runtime
artifacts bucket and bundle object). With the Auto Scaling group at desired 0,
the apply launches no instance.

| Permission set | Change | Where |
| --- | --- | --- |
| `ECPortfolioTerraformPlan` | 6 read-only statements for the post-apply convergence plan | `policy_plan_spot_foundation.tf`, applied by this root |
| `ECPortfolioTerraformApply` | new customer managed policy `ECPortfolioTerraformApplySpotFoundation`, attached as its eleventh | created and attached by an administrator from the document below; this root manages neither |

The Apply inline policy and its ten existing customer managed policies are not
changed. The applied IAM quota "Managed policies per role" was confirmed in the
Service Quotas console to be at least 11 before this change; the
`OriginTlsPolicyVersionWrite` note above predates that check.

Both documents were derived from the API calls AWS provider 6.62 makes for these
resources on create, read, update and delete, mapped to IAM actions through the
AWS service reference and the API references. None comes from resource names
alone. A provider upgrade, or new arguments on these resources (warm pool, load
balancers, object lock, `force_destroy`, a lifecycle hook role), needs the same
check again; a missing permission then fails closed with an AccessDenied.

### `ECPortfolioTerraformApplySpotFoundation`

Maintained by hand; this root does not manage it. The document below is the
reviewed source.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "CreateDemoEcsCluster",
      "Effect": "Allow",
      "Action": [
        "ecs:CreateCluster"
      ],
      "Resource": "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:cluster/ec-portfolio-demo",
      "Condition": {
        "StringEquals": {
          "aws:RequestTag/Name": "ec-portfolio-demo",
          "aws:RequestTag/Project": "ec-portfolio",
          "aws:RequestTag/Environment": "demo"
        }
      }
    },
    {
      "Sid": "ManageExactDemoEcsCluster",
      "Effect": "Allow",
      "Action": [
        "ecs:DescribeClusters",
        "ecs:UpdateCluster",
        "ecs:PutClusterCapacityProviders",
        "ecs:DeleteCluster",
        "ecs:TagResource",
        "ecs:UntagResource"
      ],
      "Resource": "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:cluster/ec-portfolio-demo"
    },
    {
      "Sid": "ManageExactEcsSpotCapacityProvider",
      "Effect": "Allow",
      "Action": [
        "ecs:CreateCapacityProvider",
        "ecs:DescribeCapacityProviders",
        "ecs:UpdateCapacityProvider",
        "ecs:DeleteCapacityProvider",
        "ecs:TagResource",
        "ecs:UntagResource"
      ],
      "Resource": "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:capacity-provider/ec-portfolio-demo-ecs-spot"
    },
    {
      "Sid": "DescribeAutoScaling",
      "Effect": "Allow",
      "Action": [
        "autoscaling:DescribeAutoScalingGroups",
        "autoscaling:DescribeLifecycleHooks",
        "autoscaling:DescribeScalingActivities"
      ],
      "Resource": "*"
    },
    {
      "Sid": "ManageExactEcsSpotAutoScalingGroup",
      "Effect": "Allow",
      "Action": [
        "autoscaling:CreateAutoScalingGroup",
        "autoscaling:UpdateAutoScalingGroup",
        "autoscaling:DeleteAutoScalingGroup",
        "autoscaling:PutLifecycleHook",
        "autoscaling:DeleteLifecycleHook",
        "autoscaling:CreateOrUpdateTags",
        "autoscaling:DeleteTags"
      ],
      "Resource": "arn:aws:autoscaling:ap-northeast-1:<ACCOUNT_ID>:autoScalingGroup:*:autoScalingGroupName/ec-portfolio-demo-ecs-spot"
    },
    {
      "Sid": "CreateEcsSpotLaunchTemplate",
      "Effect": "Allow",
      "Action": [
        "ec2:CreateLaunchTemplate"
      ],
      "Resource": "arn:aws:ec2:ap-northeast-1:<ACCOUNT_ID>:launch-template/*",
      "Condition": {
        "StringEquals": {
          "aws:RequestTag/Name": "ec-portfolio-demo-ecs-spot",
          "aws:RequestTag/Project": "ec-portfolio",
          "aws:RequestTag/Environment": "demo"
        }
      }
    },
    {
      "Sid": "ManageEcsSpotLaunchTemplate",
      "Effect": "Allow",
      "Action": [
        "ec2:CreateLaunchTemplateVersion",
        "ec2:ModifyLaunchTemplate",
        "ec2:DeleteLaunchTemplate"
      ],
      "Resource": "arn:aws:ec2:ap-northeast-1:<ACCOUNT_ID>:launch-template/*",
      "Condition": {
        "StringEquals": {
          "aws:ResourceTag/Name": "ec-portfolio-demo-ecs-spot",
          "aws:ResourceTag/Project": "ec-portfolio"
        }
      }
    },
    {
      "Sid": "ManageExactEcsSpotRole",
      "Effect": "Allow",
      "Action": [
        "iam:CreateRole",
        "iam:GetRole",
        "iam:UpdateRoleDescription",
        "iam:UpdateAssumeRolePolicy",
        "iam:DeleteRole",
        "iam:TagRole",
        "iam:UntagRole",
        "iam:ListRolePolicies",
        "iam:ListAttachedRolePolicies",
        "iam:ListInstanceProfilesForRole",
        "iam:PutRolePolicy",
        "iam:GetRolePolicy",
        "iam:DeleteRolePolicy"
      ],
      "Resource": "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-ecs-spot"
    },
    {
      "Sid": "ManageExactEcsSpotInstanceProfile",
      "Effect": "Allow",
      "Action": [
        "iam:CreateInstanceProfile",
        "iam:GetInstanceProfile",
        "iam:AddRoleToInstanceProfile",
        "iam:RemoveRoleFromInstanceProfile",
        "iam:DeleteInstanceProfile",
        "iam:TagInstanceProfile",
        "iam:UntagInstanceProfile"
      ],
      "Resource": "arn:aws:iam::<ACCOUNT_ID>:instance-profile/ec-portfolio-demo-ecs-spot"
    },
    {
      "Sid": "PassEcsSpotRoleToEc2",
      "Effect": "Allow",
      "Action": [
        "iam:PassRole"
      ],
      "Resource": "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-ecs-spot",
      "Condition": {
        "StringEquals": {
          "iam:PassedToService": "ec2.amazonaws.com"
        }
      }
    },
    {
      "Sid": "ManageRuntimeArtifactsBucket",
      "Effect": "Allow",
      "Action": [
        "s3:CreateBucket",
        "s3:TagResource",
        "s3:DeleteBucket",
        "s3:PutBucketTagging",
        "s3:PutBucketPolicy",
        "s3:DeleteBucketPolicy",
        "s3:PutBucketVersioning",
        "s3:PutEncryptionConfiguration",
        "s3:PutLifecycleConfiguration",
        "s3:PutBucketPublicAccessBlock",
        "s3:PutBucketOwnershipControls",
        "s3:ListBucketVersions",
        "s3:GetAccelerateConfiguration",
        "s3:GetBucketAcl",
        "s3:GetBucketCORS",
        "s3:GetBucketLogging",
        "s3:GetBucketObjectLockConfiguration",
        "s3:GetBucketOwnershipControls",
        "s3:GetBucketPolicy",
        "s3:GetBucketPublicAccessBlock",
        "s3:GetBucketRequestPayment",
        "s3:GetBucketTagging",
        "s3:GetBucketVersioning",
        "s3:GetBucketWebsite",
        "s3:GetEncryptionConfiguration",
        "s3:GetLifecycleConfiguration",
        "s3:GetReplicationConfiguration",
        "s3:ListBucket"
      ],
      "Resource": "arn:aws:s3:::ec-portfolio-demo-runtime-artifacts-*"
    },
    {
      "Sid": "ManageSpotRuntimeBundleObject",
      "Effect": "Allow",
      "Action": [
        "s3:PutObject",
        "s3:PutObjectTagging",
        "s3:GetObject",
        "s3:GetObjectTagging",
        "s3:DeleteObject",
        "s3:DeleteObjectVersion"
      ],
      "Resource": "arn:aws:s3:::ec-portfolio-demo-runtime-artifacts-*/runtime/spot-runtime.tar.gz"
    }
  ]
}
```

`scripts/policy-gate.sh canonical` of this block as written (placeholder
included): `5b6249a24c950a17829a9d7fd7328a8679157a9908b3ef5763945bcbe16d880a`.
12 statements, 80 actions, 4,366 of the 6,144 non-whitespace characters a
managed policy allows.

- **Exact ARNs.** The cluster, the capacity provider, the role and the instance
  profile. `ecs:CreateCluster` additionally requires the `Name`, `Project` and
  `Environment` request tags.
- **`Resource "*"`.** Only `DescribeAutoScaling`: the service reference lists
  no resource type for `autoscaling:DescribeAutoScalingGroups`,
  `DescribeLifecycleHooks` and `DescribeScalingActivities`.
- **Patterns.** Only where AWS or Terraform assigns part of the name:
  - the Auto Scaling group ID (the group name is fixed);
  - the launch template ID (create is request-tag conditioned, changes are
    resource-tag conditioned);
  - the bucket suffix that `bucket_prefix` appends.
- **`iam:PassRole`.** Only the host role, and only to `ec2.amazonaws.com`.
  `iam:PassedToService` names the final service that assumes the role, which
  covers the launch template, the Auto Scaling launch check and the instance
  profile.
- **Reused, not repeated.** The existing inline statement `Ec2DemoApply`
  already allows the following in the Demo region; narrowing it means moving
  the needed actions here:
  - `ec2:Describe*`;
  - `ec2:CreateTags` and `ec2:DeleteTags`;
  - `ec2:RunInstances`. Auto Scaling checks the caller's `ec2:RunInstances` and
    `iam:PassRole` with a RunInstances dry run on `CreateAutoScalingGroup` and
    `UpdateAutoScalingGroup`.
- **Bucket tags.** `s3:TagResource` is granted because `CreateBucket` with tags
  requires it (the provider always sends them). Tag reads and tag updates try
  `s3:ListTagsForResource` and `s3:UntagResource` first. When those are denied,
  the provider falls back to `s3:GetBucketTagging` and `s3:PutBucketTagging`,
  the same path the existing buckets take.
- **Deliberately absent:**
  - `iam:CreateServiceLinkedRole`;
  - `ec2:RunInstances` or `ec2:TerminateInstances` of its own;
  - security group changes;
  - `s3:PutBucketAcl` (`CreateBucket` with the `private` ACL needs only
    `s3:CreateBucket`) and `s3:PutObjectAcl`;
  - object lock and governance bypass;
  - every action on existing Demo resources (the On-Demand host, RDS,
    CloudFront, Route 53, SSM parameters).

### Plan reads (`policy_plan_spot_foundation.tf`)

Only what the refresh of the new resources reads and the existing statements do
not already allow:
- ECS describe on the exact cluster and capacity provider;
- the two Auto Scaling describes;
- the policy lists of the host role;
- the bucket configuration reads;
- `s3:GetObject` and `s3:GetObjectTagging` on the one bundle key.

No write, tagging or permissions management action. The rendered Plan inline
policy grows from 31 to 37 statements and from 5,915 to 7,384 of the 10,240
non-whitespace characters. Every existing statement renders unchanged.

### Service-linked roles

Neither `AWSServiceRoleForAutoScaling` nor `AWSServiceRoleForECS` exists yet.
Auto Scaling creates its role on the first `CreateAutoScalingGroup`, and ECS
creates its role on the first cluster. Each uses the caller's
`iam:CreateServiceLinkedRole`, which Apply is not given. An administrator
creates them once, before the first Spot apply. For each pair
(`AWSServiceRoleForAutoScaling`, `autoscaling.amazonaws.com`) and
(`AWSServiceRoleForECS`, `ecs.amazonaws.com`):

1. `aws iam get-role --role-name <role>`.
   - It exists: check that `Path` is `/aws-service-role/<service>/` and that
     the trust principal is `<service>`, then skip it.
   - `NoSuchEntity`: continue to step 2.
   - Any other error: STOP; an error is never read as "absent".
2. `aws iam create-service-linked-role --aws-service-name <service>`, once.
   A repeated call is not assumed to succeed. After an error or an unclear
   outcome, go back to step 1 instead of calling it again.
3. `get-role` again with the step 1 checks. A `NoSuchEntity` right after a
   successful create is re-checked read-only, not created again.

ECS deletes `AWSServiceRoleForECS` when the last cluster in every Region is
deleted, so a later recreate starts again at step 1.

### Order after merge

Each step is approved separately; any AccessDenied or unexpected plan is a STOP.

1. Service-linked roles, as above.
2. An administrator renders the JSON above from merged `main`, checks its
   canonical SHA-256 against the one recorded here, fills `<ACCOUNT_ID>` and
   creates the policy. AccessAdmin has no `iam:CreatePolicy`.
3. The administrator attaches it to `ECPortfolioTerraformApply` as a customer
   managed policy reference in the Identity Center console and provisions. The
   Apply reserved role then carries 11 customer managed policies.
4. Discovery: Apply lists the 11 references and nothing else changed.
5. `ECPortfolioAccessAdmin` update from merged `main`, as in
   [Changing the `ECPortfolioAccessAdmin` policy](#changing-the-ecportfolioaccessadmin-policy),
   now with 16 customer managed policies.
6. This root: a plan that changes only
   `aws_ssoadmin_permission_set_inline_policy.plan` (6 statements added), then
   apply, convergence and a discovery.
7. The Demo root: the Phase 6C-3 plan and apply.

## Phase 6C-4 ECS application permissions

Phase 6C-4 adds the ECS application layer to the Demo root: 7 resources
(`aws_cloudwatch_log_group.ecs_api`, `aws_iam_role.ecs_task_execution` and its
three inline policies `aws_iam_role_policy.ecs_task_execution_ecr_pull`,
`aws_iam_role_policy.ecs_task_execution_runtime_secrets` and
`aws_iam_role_policy.ecs_task_execution_logs`, `aws_ecs_task_definition.api`
and `aws_ecs_service.api`). The service uses the DAEMON scheduling strategy
with launch type EC2, no load balancer, no task role and
`enable_execute_command = false`. Created while the Auto Scaling group is at
desired 0, it starts no task and no instance.

The names below are fixed by this change. The Demo root must use exactly these,
or its plan and apply fail with an AccessDenied.

| Resource | Name |
| --- | --- |
| Log group | `/ec-portfolio/demo/ecs/api` |
| Task execution role | `ec-portfolio-demo-ecs-task-execution` |
| Task definition family | `ec-portfolio-demo-api` |
| Service | `ec-portfolio-demo-api` in cluster `ec-portfolio-demo` |

| Permission set | Change | Where |
| --- | --- | --- |
| `ECPortfolioTerraformPlan` | 5 read-only statements for the post-apply convergence plan | `policy_plan_ecs_application.tf`, applied by this root |
| `ECPortfolioTerraformApply` | new customer managed policy `ECPortfolioTerraformApplyEcsApplication`, attached as its twelfth | created and attached by an administrator from the document below; this root manages neither |
| `ECPortfolioAccessAdmin` | `CustomerManagedPolicyRead` lists the new policy (16 → 17 ARNs) | the document above; no new write |

The Apply inline policy and its eleven existing customer managed policies are
not changed. The IAM quota "Managed policies per role" was confirmed in the
Service Quotas console on 2026-09-29 at an applied account-level value of 20,
so a twelfth policy fits.

Both documents were derived from the API calls AWS provider 6.62 makes for
these resources on create, read, update and delete, mapped to IAM actions
through the AWS service reference (v1.4) and the API references. None comes
from resource names alone. A provider upgrade, or new arguments on these
resources (`wait_for_steady_state`, load balancers, service connect, a task
role, `kms_key_id`, `deletion_protection_enabled`, `skip_destroy`), needs the
same check again; a missing permission then fails closed with an AccessDenied.

### `ECPortfolioTerraformApplyEcsApplication`

Maintained by hand; this root does not manage it. The document below is the
reviewed source.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ManageExactEcsApiLogGroup",
      "Effect": "Allow",
      "Action": [
        "logs:CreateLogGroup",
        "logs:PutRetentionPolicy",
        "logs:DeleteLogGroup",
        "logs:ListTagsForResource",
        "logs:TagResource",
        "logs:UntagResource"
      ],
      "Resource": [
        "arn:aws:logs:ap-northeast-1:<ACCOUNT_ID>:log-group:/ec-portfolio/demo/ecs/api",
        "arn:aws:logs:ap-northeast-1:<ACCOUNT_ID>:log-group:/ec-portfolio/demo/ecs/api:*"
      ]
    },
    {
      "Sid": "DescribeLogGroups",
      "Effect": "Allow",
      "Action": [
        "logs:DescribeLogGroups"
      ],
      "Resource": "*"
    },
    {
      "Sid": "ManageExactEcsTaskExecutionRole",
      "Effect": "Allow",
      "Action": [
        "iam:CreateRole",
        "iam:GetRole",
        "iam:UpdateRoleDescription",
        "iam:UpdateAssumeRolePolicy",
        "iam:DeleteRole",
        "iam:TagRole",
        "iam:UntagRole",
        "iam:ListRolePolicies",
        "iam:ListAttachedRolePolicies",
        "iam:ListInstanceProfilesForRole",
        "iam:PutRolePolicy",
        "iam:GetRolePolicy",
        "iam:DeleteRolePolicy"
      ],
      "Resource": "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-ecs-task-execution"
    },
    {
      "Sid": "PassEcsTaskExecutionRoleToEcsTasks",
      "Effect": "Allow",
      "Action": [
        "iam:PassRole"
      ],
      "Resource": "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-ecs-task-execution",
      "Condition": {
        "StringEquals": {
          "iam:PassedToService": "ecs-tasks.amazonaws.com"
        }
      }
    },
    {
      "Sid": "ManageDemoApiTaskDefinitionFamily",
      "Effect": "Allow",
      "Action": [
        "ecs:RegisterTaskDefinition",
        "ecs:TagResource",
        "ecs:UntagResource"
      ],
      "Resource": "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:task-definition/ec-portfolio-demo-api:*"
    },
    {
      "Sid": "DescribeTaskDefinitions",
      "Effect": "Allow",
      "Action": [
        "ecs:DescribeTaskDefinition"
      ],
      "Resource": "*"
    },
    {
      "Sid": "DeregisterTaskDefinitions",
      "Effect": "Allow",
      "Action": [
        "ecs:DeregisterTaskDefinition"
      ],
      "Resource": "*"
    },
    {
      "Sid": "ManageExactDemoApiService",
      "Effect": "Allow",
      "Action": [
        "ecs:CreateService",
        "ecs:DescribeServices",
        "ecs:UpdateService",
        "ecs:DeleteService",
        "ecs:TagResource",
        "ecs:UntagResource"
      ],
      "Resource": "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:service/ec-portfolio-demo/ec-portfolio-demo-api"
    }
  ]
}
```

`scripts/policy-gate.sh canonical` of this block as written (placeholder
included): `b2089da66621d1693e6a4ea7b53d4fb2181e98f1ab15abc5811ee432edc056ce`.
8 statements, 30 actions, 1,929 of the 6,144 non-whitespace characters a
managed policy allows. By the service reference access levels: write 12,
tagging 6, permissions management 3, read 4, list 5.

- **Exact ARNs.** The log group, the role and the service. The log group is
  named in both of its forms, `log-group:NAME` and `log-group:NAME:*`, because
  log group actions can be evaluated against either; the second form reaches
  only that group's own log streams.
- **Pattern.** Only the task definition: `task-definition/ec-portfolio-demo-api:*`.
  Every registration creates a new revision whose number AWS assigns; the
  family is fixed.
- **`Resource "*"`.** Only the three actions the service reference lists with
  no resource type:
  - `logs:DescribeLogGroups` (list) and `ecs:DescribeTaskDefinition` (read);
  - `ecs:DeregisterTaskDefinition` (write), the only write on `*`. Terraform
    calls it when a task definition revision is destroyed or replaced, and AWS
    offers no resource-level control for it. Setting `skip_destroy = true` on
    the task definition would remove the need for it, at the cost of leaving
    old revisions ACTIVE; that choice belongs to the Phase 6C-4 Demo change.
- **`iam:PassRole`.** Only the task execution role, and only to
  `ecs-tasks.amazonaws.com`. `RegisterTaskDefinition` passes it as
  `executionRoleArn`. `CreateService` and `UpdateService` also list
  `iam:PassRole` in the service reference; with no `role` and no load
  balancer, the only role this configuration can pass is the same one.
- **Tags on create.** `ecs:TagResource` for `RegisterTaskDefinition` and
  `CreateService`, `iam:TagRole` for `CreateRole`, and `logs:TagResource` for
  `CreateLogGroup`. The CreateLogGroup reference accepts either
  `logs:TagResource` or the legacy `logs:TagLogGroup`; only the former is
  granted.
- **No other condition.** `ecs:enable-execute-command` and `ecs:privileged`
  exist as condition keys, but how they evaluate when a request omits the
  field is not documented in a form this change can cite, and a wrong guess
  in a hand-maintained policy would deny a correct apply. No execute command,
  no privileged container and no root container are enforced by the Demo root
  in Phase 6C-4 instead.
- **Not reached, not granted** (provider source):
  - `ecs:ListServiceDeployments`, `ecs:DescribeServiceDeployments` and
    `ecs:StopServiceDeployment`: only with `wait_for_steady_state = true`;
  - `ecs:DeleteTaskDefinitions`: never called;
  - `ecs:ListTagsForResource` and `iam:ListRoleTags`: the reads return tags;
  - `iam:UpdateRole`: only for `max_session_duration` or a boundary;
  - `iam:RemoveRoleFromInstanceProfile`: the role has no instance profile;
  - `logs:DeleteRetentionPolicy`, `logs:PutLogGroupDeletionProtection`,
    `logs:AssociateKmsKey` and `logs:DisassociateKmsKey`: those arguments are
    not set.
- **Deliberately absent:**
  - `iam:CreateServiceLinkedRole`. `AWSServiceRoleForECS` exists since
    2026-09-28 (Phase 6C-3), and `CreateService` uses it;
  - `ecs:RunTask`, `ecs:StartTask` and `ecs:ExecuteCommand`;
  - every cluster, capacity provider and container instance write;
  - every Auto Scaling, EC2, security group, network, CloudFront, RDS,
    Route 53, SSM, KMS and ECR write.
- **Reused, not repeated.** Nothing: no statement of the Apply inline policy or
  of the other eleven policies covers these resources. The Spot foundation
  policy's ECS statements stop at the cluster and the capacity provider.

### Plan reads (`policy_plan_ecs_application.tf`)

Only what the refresh of the new resources reads and the existing statements
do not already allow:
- `ecs:DescribeTaskDefinition` on `*` (no resource type);
- `ecs:DescribeServices` on the exact service;
- `logs:DescribeLogGroups` on `*` (no resource type);
- `logs:ListTagsForResource` on the exact log group. The log group read sets no
  tags, so the tag interceptor lists them;
- `iam:ListRolePolicies` and `iam:ListAttachedRolePolicies` on the task
  execution role. `iam:GetRole` and `iam:GetRolePolicy` are already allowed on
  `*` by the baseline.

No write, tagging or permissions management action, by the service reference
access levels. Rendered offline with the provider, the Plan inline policy grows
from 37 to 42 statements and from 7,384 to 8,251 of the 10,240 non-whitespace
characters; every existing statement renders unchanged. The canonical SHA-256
of the addition is `adcae7ca88333f5402c81c03805ec8616da5388ba74a67a4503991b63ba3f925`.

### Task execution role (Demo root, Phase 6C-4)

Not an access-root document. These are the runtime permissions of
`aws_iam_role.ecs_task_execution`, which the Demo root writes as its three
inline policies. They are reviewed here so that the Terraform identity above
and the identity the ECS agent uses at run time are not confused.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "GetEcrAuthorizationToken",
      "Effect": "Allow",
      "Action": [
        "ecr:GetAuthorizationToken"
      ],
      "Resource": "*"
    },
    {
      "Sid": "PullDemoApiImage",
      "Effect": "Allow",
      "Action": [
        "ecr:BatchCheckLayerAvailability",
        "ecr:GetDownloadUrlForLayer",
        "ecr:BatchGetImage"
      ],
      "Resource": "arn:aws:ecr:ap-northeast-1:<ACCOUNT_ID>:repository/ec-portfolio-demo-api"
    },
    {
      "Sid": "ReadApiRuntimeSecrets",
      "Effect": "Allow",
      "Action": [
        "ssm:GetParameters"
      ],
      "Resource": [
        "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/db/master-password",
        "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/app/auth-jwt-secret"
      ]
    },
    {
      "Sid": "WriteApiTaskLogs",
      "Effect": "Allow",
      "Action": [
        "logs:CreateLogStream",
        "logs:PutLogEvents"
      ],
      "Resource": "arn:aws:logs:ap-northeast-1:<ACCOUNT_ID>:log-group:/ec-portfolio/demo/ecs/api:log-stream:*"
    }
  ]
}
```

Canonical `77dcb0cccd66dd1b32d4c59bd4a8ebbc1752c957f7b7f90c758aa2bcb9da3374`,
4 statements, 7 actions.

- `ecr:GetAuthorizationToken` has no resource type; the pull actions are on
  the one repository.
- `ssm:GetParameters`, the action the ECS agent calls, on the database password
  and the JWT secret only. No `kms:Decrypt`: both parameters use the AWS
  managed key `alias/aws/ssm`, and the ECS guide requires `kms:Decrypt` only
  for a customer managed key. The On-Demand host already reads the same two
  parameters with no KMS permission.
- `logs:CreateLogStream` and `logs:PutLogEvents` on the log group's streams
  only.
- Trust: `ecs-tasks.amazonaws.com`. No task role: the API makes no AWS call.
- Prerequisite for the Phase 6C-4 Demo change, found during this review: the
  ECS guide requires `ECS_ENABLE_AWSLOGS_EXECUTIONROLE_OVERRIDE=true` in the
  agent configuration for tasks on the EC2 launch type to use Parameter Store
  secrets. `bootstrap-spot-host.sh` writes it into `/etc/ecs/ecs.config`
  (Phase 6C-4 bootstrap prerequisite).

### Order after merge

Each step is approved separately; any AccessDenied or unexpected plan is a STOP.

1. An administrator renders the JSON above from merged `main`, checks its
   canonical SHA-256 against the one recorded here, fills `<ACCOUNT_ID>` and
   creates the policy. AccessAdmin has no `iam:CreatePolicy`.
2. The administrator attaches it to `ECPortfolioTerraformApply` as a customer
   managed policy reference in the Identity Center console and provisions. The
   Apply reserved role then carries 12 customer managed policies.
3. Discovery: Apply lists the 12 references and nothing else changed.
4. `ECPortfolioAccessAdmin` update from merged `main`, as in
   [Changing the `ECPortfolioAccessAdmin` policy](#changing-the-ecportfolioaccessadmin-policy),
   now with 17 customer managed policies.
5. This root: a plan that changes only
   `aws_ssoadmin_permission_set_inline_policy.plan` (5 statements added), then
   apply, convergence and a discovery.
6. The Demo root: the Phase 6C-4 plan and apply.

## Phase 6C-5b-2 cutover observability (Plan read)

Before the first traffic cutover the operator has to prove that a request sent
through CloudFront was served by the Spot host, not inferred from where the EIP
is. The API logs every request with its `X-Correlation-ID`, and only the ECS
tasks on the Spot host ship their logs to `/ec-portfolio/demo/ecs/api`; the
On-Demand host logs locally. So a lookup of a known ID in that log group is the
proof, and a lookup of an ID served before the cutover is the negative control.
The read-only cutover observer runs as `ECPortfolioTerraformPlan`.

### Plan read (`policy_plan_cutover_observability.tf`)

One statement, `FilterExactEcsApiLogGroupEvents`: `logs:FilterLogEvents` on
`arn:aws:logs:ap-northeast-1:<ACCOUNT_ID>:log-group:/ec-portfolio/demo/ecs/api`.

- The observer makes exactly one Logs call, `FilterLogEvents` with a filter
  pattern on the ID, and reads only the event count and the stream name prefix.
- `logs:FilterLogEvents` authorizes on the `log-group` resource type, in the
  standard ARN format without `:*`, and has no dependent action (AWS service
  reference; the CloudWatch Logs identity-based policy examples grant it on the
  plain log group ARN). The statement names the exact ARN and nothing else: no
  `:*`, no other log group, no `*`, no Condition.
- Not granted, because the observer does not call them: `logs:GetLogEvents`
  (authorizes on log streams), `logs:DescribeLogStreams`, `logs:StartQuery`.
  `logs:DescribeLogGroups` stays only in the Phase 6C-4 refresh statement.
- The log group has no KMS key, so no `kms:Decrypt` is needed.
- After this change `ECPortfolioTerraformPlan` can read the content of this one
  log group: request path, method, status and correlation ID. The API writes no
  secret to it.

No write, tagging or permissions management action, by the service reference
access levels. Rendered offline with the provider, the Plan inline policy grows
from 42 to 43 statements and from 8,251 to 8,433 of the 10,240 non-whitespace
characters; every existing statement renders unchanged. The canonical SHA-256
of the addition is `f3100b25d4dbc75a1765de73ea79e10b3c078180659b41ddd4a6091375be3585`.

### Verification after apply

The exact-resource restriction is proven offline, on the rendered policy and its
mutations (`:*`, `*`, another log group, an added read or write action, an added
Condition or resource each fail the gate). After the apply:

- Positive: the observer's log read check finds 0 events for a random ID on
  `/ec-portfolio/demo/ecs/api`, with no error.
- Negative, only where it is meaningful: a `FilterLogEvents` on a different log
  group is used as a live AccessDenied check only if that log group is first
  confirmed to exist. A missing log group or stream is not a reliable check:
  the error text is not a gate.

### Order after merge

Each step is approved separately; any AccessDenied or unexpected plan is a STOP.

1. This root: a plan that changes only
   `aws_ssoadmin_permission_set_inline_policy.plan` (1 statement added), with no
   change to any other permission set, managed policy or role. Then apply,
   convergence and a discovery.
2. The positive check above.

No customer managed policy, Identity Center console step or
`ECPortfolioAccessAdmin` change is involved.

## Phase 6C-5c small instance sizing metrics (Plan read)

The Spot-only service window (08:00–22:00 on weekdays) fits the monthly Budget
only if the Spot host can move from `t3a.medium` (4 GiB) to a 2 GiB type, and
nothing measured so far says whether the ECS task fits. The tasks that ran on
Spot hosts left their memory and CPU only in the default `AWS/ECS` and
`AWS/EC2` CloudWatch metrics: Container Insights is disabled on the cluster, no
CloudWatch agent runs on the hosts, and this change turns on neither. The
read-only sizing query runs as `ECPortfolioTerraformPlan`.

### Plan read (`policy_plan_small_sizing_metrics.tf`)

One statement, `ReadCloudWatchMetricDataInTokyo`: `cloudwatch:GetMetricData` on
`*`, with the condition `StringEquals` `aws:RequestedRegion` =
`ap-northeast-1`.

- The query makes one kind of CloudWatch call, `GetMetricData`, with known
  namespaces, metric names and dimensions: `AWS/ECS` `MemoryUtilization`,
  `MemoryReservation` and `CPUUtilization` of the cluster and the API service,
  and `AWS/EC2` `CPUUtilization` and the CPU credit metrics of the hosts.
- `cloudwatch:GetMetricData` has no resource-level permissions and no condition
  key that narrows it to a namespace (AWS service reference), so the resource
  is `*`. The global `aws:RequestedRegion` condition keeps the grant to Tokyo.
- Not granted: `cloudwatch:ListMetrics` (the dimensions are known, and a metric
  without data comes back as an empty result), `cloudwatch:GetMetricStatistics`,
  `cloudwatch:GetMetricWidgetImage`, and the alarm and dashboard reads.
- After this change `ECPortfolioTerraformPlan` can read the metric values of
  the account in Tokyo: numbers only, no log content and no configuration.
- The document joins the Plan inline policy through
  `plan_cutover_observability`, the other read-only observation of the Demo
  runtime, so the top-level list in `policy_plan.tf` is unchanged.

No write, tagging or permissions management action, by the service reference
access levels. Rendered offline with the provider, the Plan inline policy grows
from 43 to 44 statements and from 8,433 to 8,613 of the 10,240 non-whitespace
characters; every existing statement and the whole Apply inline policy render
unchanged. The canonical SHA-256 of the addition is
`90a44e0add586e50c3ec989d7d546f076d528a632d49b5ad2e2bb0f88cad679f`.

### Verification after apply

- Positive: one `GetMetricData` call as `ECPortfolioTerraformPlan` in
  `ap-northeast-1`, for one `AWS/ECS` metric of the cluster, returns without an
  error.
- Negative: the same call with `--region us-east-1` is denied by the region
  condition.

### Order after merge

Each step is approved separately; any AccessDenied or unexpected plan is a STOP.

1. This root: a plan that changes only
   `aws_ssoadmin_permission_set_inline_policy.plan` (1 statement added), with no
   change to any other permission set, managed policy or role. Then apply,
   convergence and a discovery.
2. The positive and negative checks above.

No customer managed policy, Identity Center console step or
`ECPortfolioAccessAdmin` change is involved.

## Phase 6C-5 D3 origin EIP association

Applied: change 1 on 2026-10-06 (`ECPortfolioOriginEipAssociation` created and
attached by an administrator; the convergence plan reported `No changes`) and
change 2 on 2026-10-07 (`0 added, 1 changed, 0 destroyed`, only
`aws_ssoadmin_permission_set_inline_policy.apply`). The Apply inline policy no
longer grants `ec2:AssociateAddress`, and the convergence plan after change 2
reports `No changes`. The live verification below passed on 2026-10-07: the
positive dry-run with `--instance-id` returned `DryRunOperation`, the negative
dry-run with the On-Demand host's network interface returned
`UnauthorizedOperation`, and the association was unchanged. EC2 does not
require a `network-interface` grant on the `--instance-id` path, so the
`ECPortfolioOriginEipAssociation` document needs no change. D3 is recorded as
"On-Demand path verified / Spot path pending live verification": the Spot path
is verified by the promotion dry-run of the next canary or cutover.

Phase 6C-5 moves the origin Elastic IP between the On-Demand host and a
validated Spot host as a reviewed operator step: the promotion to Spot and the
return to On-Demand, both with `aws ec2 associate-address`. Since Phase 6C-5b-1
the Demo root no longer manages the association (`removed` block in
`compute.tf`), so no Terraform plan or apply calls `ec2:AssociateAddress`. Until
now the operator's call was allowed by the adopted inline statement
`Ec2DemoApply` on `*`, limited only by `aws:RequestedRegion`: any Elastic IP to
any instance or network interface in the region.

D3 narrows it in two changes:

| Change | Permission set | What | Where |
| --- | --- | --- | --- |
| 1 | `ECPortfolioTerraformApply` | new customer managed policy `ECPortfolioOriginEipAssociation`, attached as its thirteenth | created and attached by an administrator from the document below; this root manages neither |
| 1 | `ECPortfolioAccessAdmin` | `CustomerManagedPolicyRead` lists the new policy (17 → 18 ARNs) | the document above; no new write |
| 2 | `ECPortfolioTerraformApply` | `ec2:AssociateAddress` removed from the inline statement `Ec2DemoApply`, and a fail-closed guardrail (a `lifecycle.precondition` on the Apply inline policy resource) that stops the plan and the apply when the Apply inline policy grants `ec2:AssociateAddress` or `ec2:DisassociateAddress` | `policy_apply.tf`, `policy_guardrails.tf` and `permission_sets.tf`, applied by this root |

Change 2 is a separate change, made only after change 1 has been attached and
has converged. Change 1 adds the narrow grant while the broad one still exists,
so the operator never loses the permission in between; the narrowing takes
effect when change 2 removes the broad grant.

The new statements cannot go into the inline policy: rendered offline with the
provider, it already has 10,203 of the 10,240 non-whitespace characters
Identity Center allows. Change 1 does not change the Apply inline policy or its
twelve existing customer managed policies. The IAM quota "Managed policies per
role" has an applied account-level value of 20 (confirmed on 2026-09-29), so a
thirteenth policy fits. The name has no `TerraformApply`: the policy is for the
operator's address moves, not for Terraform.

### `ECPortfolioOriginEipAssociation`

Maintained by hand; this root does not manage it. The document below is the
reviewed source.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AssociateExactOriginEip",
      "Effect": "Allow",
      "Action": "ec2:AssociateAddress",
      "Resource": "arn:aws:ec2:ap-northeast-1:<ACCOUNT_ID>:elastic-ip/eipalloc-06e3397a111101313"
    },
    {
      "Sid": "AssociateOriginEipToOnDemandHost",
      "Effect": "Allow",
      "Action": "ec2:AssociateAddress",
      "Resource": "arn:aws:ec2:ap-northeast-1:<ACCOUNT_ID>:instance/i-01aab176822e4e38c"
    },
    {
      "Sid": "AssociateOriginEipToSpotHost",
      "Effect": "Allow",
      "Action": "ec2:AssociateAddress",
      "Resource": "arn:aws:ec2:ap-northeast-1:<ACCOUNT_ID>:instance/*",
      "Condition": {
        "StringEquals": {
          "ec2:InstanceMarketType": "spot"
        },
        "ArnEquals": {
          "ec2:InstanceProfile": "arn:aws:iam::<ACCOUNT_ID>:instance-profile/ec-portfolio-demo-ecs-spot"
        }
      }
    }
  ]
}
```

`scripts/policy-gate.sh canonical` of this block as written (placeholder
included): `46b035a061fbe2e2eb96d45459e037508a920f6c9fee54571c49fd21c93e6eee`.
3 statements, 1 action (write by the service reference access level), 709 of
the 6,144 non-whitespace characters a managed policy allows.

EC2 authorizes each resource of a request separately. For `AssociateAddress`
the service reference lists three resource types, none of them required:
`elastic-ip`, `instance` and `network-interface`. A call is allowed only when
every resource it is evaluated against is allowed, so each statement names one
resource type:

- **`AssociateExactOriginEip`.** The exact allocation of `aws_eip.ec2_origin`.
  No other Elastic IP can be associated, now or later.
- **`AssociateOriginEipToOnDemandHost`.** The exact ARN of `aws_instance.demo`,
  the target of the planned return and of a failure rollback. Its ID is stable:
  the instance has `prevent_destroy`, and a planned replacement has to update
  this ARN in the same change.
- **`AssociateOriginEipToSpotHost`.** The promotion target. Every scale-up
  launches a new Spot host, and interruption or capacity rebalance replaces it,
  so no instance ID can be written in advance. Both conditions must hold, and a missing key
  fails closed. Both keys are listed for the `instance` resource of
  `AssociateAddress` in the service reference.
  - `ec2:InstanceMarketType` = `spot`. It is fixed for the life of an instance;
    the On-Demand host is `on-demand`.
  - `ec2:InstanceProfile` = the Spot host profile `ec-portfolio-demo-ecs-spot`,
    which only the Spot launch template uses; the On-Demand host uses
    `ec-portfolio-demo-ec2`. No Apply policy grants
    `ec2:AssociateIamInstanceProfile` or
    `ec2:ReplaceIamInstanceProfileAssociation`, so the profile of an existing
    instance cannot be changed to match.
- **Reassociation.** `--allow-reassociation`, which is also the default, moves
  the address from its current holder without `ec2:DisassociateAddress`. The
  first cutover on 2026-10-05 moved it both ways while no Apply policy granted
  `ec2:DisassociateAddress`. The current holder is always the On-Demand host or
  a Spot host, and both are allowed here, so a move still works if EC2 also
  authorizes the current holder.

What it does not stop: Apply can still launch an instance that meets the Spot
conditions itself. It has `ec2:RunInstances` on `*` in `Ec2DemoApply` and
`iam:PassRole` on the Spot role in `ECPortfolioTerraformApplySpotFoundation`.
The policy keeps the address off unrelated instances and every other address
off any instance; narrowing instance launch is outside D3.

Deliberately absent:

| Not granted | Why |
| --- | --- |
| `network-interface`, as an ARN or `*` | The operator associates with `--instance-id`. Whether EC2 also authorizes the instance's network interface on that path is not documented; the verification below settles it. `network-interface/*` would open `--network-interface-id` as a way round the instance conditions |
| `ec2:DisassociateAddress` | Never needed, because of reassociation. A disassociation would leave the origin without an address and the On-Demand host without egress |
| `ec2:ResourceTag/aws:autoscaling:groupName` | Auto Scaling sets this tag and users cannot edit it, but no AWS document states that an `aws:`-prefixed tag is evaluated in this condition. Added only after a live dry-run on a Spot host proves it |
| `ec2:LaunchTemplate` | A key of the `instance` resource type, but not one of the `AssociateAddress` instance keys; it would be absent and deny |
| `ec2:SourceInstanceARN` | The instance a request comes from, not the target. An Identity Center session has none |
| Tag conditions such as `Name` | Apply has `ec2:CreateTags` and `ec2:DeleteTags` on `*`, so it could tag any instance to match |

### Verification

Offline, the document above is checked against its canonical SHA-256 and
against mutations, each of which must fail: a `*` resource, another Elastic
IP, an instance pattern without both conditions, a weakened or wrong
condition, `on-demand`, another action, a `network-interface` resource, an
excluded key, NotAction, NotResource or Deny.

Live, after change 2 has been applied, with the address on the On-Demand host
and no cutover running, as `ECPortfolioTerraformApply`, dry-run only:

| Check | Call | Expected | Otherwise |
| --- | --- | --- | --- |
| Positive | `aws ec2 associate-address --dry-run --allocation-id eipalloc-06e3397a111101313 --instance-id i-01aab176822e4e38c --allow-reassociation` | `DryRunOperation` | STOP: a resource on this path, most likely the network interface, is not allowed |
| Negative | the same call with `--network-interface-id <On-Demand primary network interface>` instead of `--instance-id` | `UnauthorizedOperation` | STOP: the network interface path is open |

The association ID must be the same afterwards. The Spot path is verified by
the promotion dry-run of the next canary or cutover, before any real promotion.
Until then D3 is recorded as "On-Demand path verified / Spot path pending live
verification".

### Order after merge

Each step is approved separately; any AccessDenied or unexpected plan is a STOP.

1. An administrator renders the JSON above from merged `main`, checks its
   canonical SHA-256 against the one recorded here, fills `<ACCOUNT_ID>` and
   creates the policy. AccessAdmin has no `iam:CreatePolicy`.
2. The administrator attaches it to `ECPortfolioTerraformApply` as a customer
   managed policy reference in the Identity Center console and provisions. The
   Apply reserved role then carries 13 customer managed policies.
3. Discovery: Apply lists the 13 references and nothing else changed.
4. `ECPortfolioAccessAdmin` update from merged `main`, as in
   [Changing the `ECPortfolioAccessAdmin` policy](#changing-the-ecportfolioaccessadmin-policy),
   now with 18 customer managed policies. Then the new policy is read back: one
   version, the default, attached once, and its document with the account ID
   replaced by `<ACCOUNT_ID>` has the canonical SHA-256 recorded here.
5. This root: a convergence plan with `No changes`.
6. Change 2, then the live verification above.

### Change 2

- `policy_apply.tf`: `ec2:AssociateAddress` is removed from `Ec2DemoApply`.
  Every other action, the Resource, the Condition and the statement order stay.
- `policy_guardrails.tf` and `permission_sets.tf`: the fail-closed guardrail
  described under [Guardrails](#guardrails).

Rendered offline with the provider, the Apply inline policy keeps its 46
statements and goes from 10,203 to 10,180 of the 10,240 non-whitespace
characters; only `Ec2DemoApply` differs. The Plan inline policy renders
unchanged. With the account ID written as `<ACCOUNT_ID>`, the canonical SHA-256
of the rendered Apply inline policy goes from
`a7423ca67de68a9612022d97354c0f3c391e61edd51dbff4a3c7015ac133bd95` (equal to
the live export) to
`1a2ca52a265999b555ffc47eca97b2093ae72c10288dcba038e2300bf160377d`.

The precondition is tested offline with `terraform test`, the four data sources
that would call AWS overridden and the policy documents rendered by the
provider. The Apply inline policy as written passes. Twelve mutants that grant
either action (by name, as a case variant, through a wildcard, through Allow
with NotAction, through an unmatchable action name) fail exactly this
precondition. A Deny statement naming both actions, an action that only shares
the prefix, and the action in the Plan inline policy do not.

#### Order after merge (change 2)

Each step is approved separately; any AccessDenied or unexpected plan is a STOP.

1. This root: a plan that changes only
   `aws_ssoadmin_permission_set_inline_policy.apply` (the one action removed),
   `Plan: 0 to add, 1 to change, 0 to destroy.`, with no change to the Plan
   inline policy, any customer managed policy or any role. Then apply, a
   discovery and a convergence plan with `No changes`.
   `ECPortfolioOriginEipAssociation` stays attached and unchanged.
2. The live verification above.

## Phase 6C-5c measurement stack permissions

Phase 6C-5c has to decide whether the Spot host can move from `t3a.medium`
(4 GiB) to `t3a.small` (2 GiB). The host's own memory is in no metric the
production cluster reports, and measuring on the production Spot capacity would
change the production task definition, which restarts the API on every host. The
measurement therefore runs on a separate stack in the Demo root: its own ECS
cluster, Spot launch template and Auto Scaling group, host role and instance
profile, task execution role and log group, and a task that runs the production
API and Valkey containers with GC logging, a memory probe and a read-only load
driver. The stack sits behind a code constant that is `false` on `main`; turning
it on is its own reviewed change, and so is turning it off.

This change grants the Terraform identities what the Demo root needs to create,
read, resize and remove exactly those resources. It creates none of them and
changes neither inline policy, so a plan of this root reports `No changes`.

The names below are fixed by this change. The Demo root must use exactly these,
or its plan and apply fail with an AccessDenied.

| Resource | Name |
| --- | --- |
| ECS cluster | `ec-portfolio-demo-measure` |
| Service | `ec-portfolio-demo-api-measure` in cluster `ec-portfolio-demo-measure` |
| Task definition family | `ec-portfolio-demo-api-measure` |
| Log group | `/ec-portfolio/demo/ecs/measure` |
| Host role and instance profile | `ec-portfolio-demo-ecs-spot-measure` (trusted by `ec2.amazonaws.com`) |
| Task execution role | `ec-portfolio-demo-ecs-task-execution-measure` (trusted by `ecs-tasks.amazonaws.com`) |
| Launch template `Name` tag, Auto Scaling group | `ec-portfolio-demo-ecs-spot-measure` |

| Permission set | Change | Where |
| --- | --- | --- |
| `ECPortfolioTerraformApply` | new customer managed policy `ECPortfolioTerraformApplyMeasurementStack` | created and attached by an administrator from the document below; this root manages neither |
| `ECPortfolioTerraformPlan` | new customer managed policy `ECPortfolioTerraformPlanMeasurementStack`, read only | the same |
| `ECPortfolioAccessAdmin` | `CustomerManagedPolicyRead` lists both new policies (18 → 20 ARNs) | the document above; no new write |

Neither document goes into an inline policy. The Apply inline policy has 10,180
of the 10,240 non-whitespace characters Identity Center allows. The Plan inline
policy has 8,613; the pending Phase 6C-5c-1 runtime orchestration change adds
about 1,300, which would leave about 320, fewer than the 1,993 these Plan reads
need.

The discovery of 2026-10-13 records no AWS managed policy and no permissions
boundary on either permission set, 5 customer managed policy references on Plan
and 13 on Apply. After this change they are 6 and 14 (15 if the Phase 6C-5c-1
policy is attached first), within the applied IAM quota "Managed policies per
role" of 20 (confirmed on 2026-09-29). The counts are read again by the
discovery before the attachment.

Both documents follow the calls AWS provider 6.62 makes for the production
equivalents of these resources, already mapped for the Phase 6C-3 and 6C-4
policies (`aws_ecs_cluster`, `aws_ecs_service`, `aws_ecs_task_definition`,
`aws_cloudwatch_log_group`, `aws_iam_role`, `aws_iam_role_policy`,
`aws_iam_instance_profile`, `aws_launch_template`, `aws_autoscaling_group`,
`aws_autoscaling_lifecycle_hook`), plus `aws_autoscaling_schedule`. Resource
types and condition keys were checked against the AWS service reference. They
were not traced against the provider for these new resources: a missing
permission fails closed with an AccessDenied on the first apply, which is a STOP.
The group is created at desired 0, so a partial apply launches nothing.

### `ECPortfolioTerraformApplyMeasurementStack`

Maintained by hand; this root does not manage it. The document below is the
reviewed source.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "CreateMeasurementEcsCluster",
      "Effect": "Allow",
      "Action": [
        "ecs:CreateCluster"
      ],
      "Resource": "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:cluster/ec-portfolio-demo-measure",
      "Condition": {
        "StringEquals": {
          "aws:RequestTag/Name": "ec-portfolio-demo-measure",
          "aws:RequestTag/Project": "ec-portfolio",
          "aws:RequestTag/Environment": "demo"
        }
      }
    },
    {
      "Sid": "ReadDeleteExactMeasurementEcsCluster",
      "Effect": "Allow",
      "Action": [
        "ecs:DescribeClusters",
        "ecs:DeleteCluster"
      ],
      "Resource": "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:cluster/ec-portfolio-demo-measure"
    },
    {
      "Sid": "ManageExactMeasurementEcsService",
      "Effect": "Allow",
      "Action": [
        "ecs:CreateService",
        "ecs:DescribeServices",
        "ecs:UpdateService",
        "ecs:DeleteService"
      ],
      "Resource": "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:service/ec-portfolio-demo-measure/ec-portfolio-demo-api-measure"
    },
    {
      "Sid": "RegisterMeasurementTaskDefinitionFamily",
      "Effect": "Allow",
      "Action": [
        "ecs:RegisterTaskDefinition"
      ],
      "Resource": "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:task-definition/ec-portfolio-demo-api-measure:*"
    },
    {
      "Sid": "TagMeasurementEcsResourcesOnCreateOnly",
      "Effect": "Allow",
      "Action": [
        "ecs:TagResource"
      ],
      "Resource": [
        "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:cluster/ec-portfolio-demo-measure",
        "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:service/ec-portfolio-demo-measure/ec-portfolio-demo-api-measure",
        "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:task-definition/ec-portfolio-demo-api-measure:*"
      ],
      "Condition": {
        "StringEquals": {
          "ecs:CreateAction": [
            "CreateCluster",
            "CreateService",
            "RegisterTaskDefinition"
          ]
        }
      }
    },
    {
      "Sid": "ManageExactMeasurementLogGroup",
      "Effect": "Allow",
      "Action": [
        "logs:CreateLogGroup",
        "logs:PutRetentionPolicy",
        "logs:DeleteLogGroup",
        "logs:ListTagsForResource",
        "logs:TagResource"
      ],
      "Resource": [
        "arn:aws:logs:ap-northeast-1:<ACCOUNT_ID>:log-group:/ec-portfolio/demo/ecs/measure",
        "arn:aws:logs:ap-northeast-1:<ACCOUNT_ID>:log-group:/ec-portfolio/demo/ecs/measure:*"
      ]
    },
    {
      "Sid": "ManageExactMeasurementRoles",
      "Effect": "Allow",
      "Action": [
        "iam:CreateRole",
        "iam:GetRole",
        "iam:DeleteRole",
        "iam:TagRole",
        "iam:ListRolePolicies",
        "iam:ListAttachedRolePolicies",
        "iam:ListInstanceProfilesForRole",
        "iam:PutRolePolicy",
        "iam:GetRolePolicy",
        "iam:DeleteRolePolicy"
      ],
      "Resource": [
        "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-ecs-spot-measure",
        "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-ecs-task-execution-measure"
      ]
    },
    {
      "Sid": "ManageExactMeasurementInstanceProfile",
      "Effect": "Allow",
      "Action": [
        "iam:CreateInstanceProfile",
        "iam:GetInstanceProfile",
        "iam:AddRoleToInstanceProfile",
        "iam:RemoveRoleFromInstanceProfile",
        "iam:DeleteInstanceProfile",
        "iam:TagInstanceProfile"
      ],
      "Resource": "arn:aws:iam::<ACCOUNT_ID>:instance-profile/ec-portfolio-demo-ecs-spot-measure"
    },
    {
      "Sid": "PassMeasurementHostRoleToEc2",
      "Effect": "Allow",
      "Action": [
        "iam:PassRole"
      ],
      "Resource": "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-ecs-spot-measure",
      "Condition": {
        "StringEquals": {
          "iam:PassedToService": "ec2.amazonaws.com"
        }
      }
    },
    {
      "Sid": "PassMeasurementExecutionRoleToEcsTasks",
      "Effect": "Allow",
      "Action": [
        "iam:PassRole"
      ],
      "Resource": "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-ecs-task-execution-measure",
      "Condition": {
        "StringEquals": {
          "iam:PassedToService": "ecs-tasks.amazonaws.com"
        }
      }
    },
    {
      "Sid": "CreateMeasurementLaunchTemplate",
      "Effect": "Allow",
      "Action": [
        "ec2:CreateLaunchTemplate"
      ],
      "Resource": "arn:aws:ec2:ap-northeast-1:<ACCOUNT_ID>:launch-template/*",
      "Condition": {
        "StringEquals": {
          "aws:RequestTag/Name": "ec-portfolio-demo-ecs-spot-measure",
          "aws:RequestTag/Project": "ec-portfolio",
          "aws:RequestTag/Environment": "demo"
        }
      }
    },
    {
      "Sid": "ManageMeasurementLaunchTemplate",
      "Effect": "Allow",
      "Action": [
        "ec2:CreateLaunchTemplateVersion",
        "ec2:ModifyLaunchTemplate",
        "ec2:DeleteLaunchTemplate"
      ],
      "Resource": "arn:aws:ec2:ap-northeast-1:<ACCOUNT_ID>:launch-template/*",
      "Condition": {
        "StringEquals": {
          "aws:ResourceTag/Name": "ec-portfolio-demo-ecs-spot-measure",
          "aws:ResourceTag/Project": "ec-portfolio"
        }
      }
    },
    {
      "Sid": "ManageExactMeasurementAutoScalingGroup",
      "Effect": "Allow",
      "Action": [
        "autoscaling:CreateAutoScalingGroup",
        "autoscaling:UpdateAutoScalingGroup",
        "autoscaling:DeleteAutoScalingGroup",
        "autoscaling:CreateOrUpdateTags",
        "autoscaling:PutLifecycleHook",
        "autoscaling:DeleteLifecycleHook",
        "autoscaling:PutScheduledUpdateGroupAction",
        "autoscaling:DeleteScheduledAction"
      ],
      "Resource": "arn:aws:autoscaling:ap-northeast-1:<ACCOUNT_ID>:autoScalingGroup:*:autoScalingGroupName/ec-portfolio-demo-ecs-spot-measure"
    },
    {
      "Sid": "DescribeMeasurementScheduledActions",
      "Effect": "Allow",
      "Action": [
        "autoscaling:DescribeScheduledActions"
      ],
      "Resource": "*"
    }
  ]
}
```

`scripts/policy-gate.sh canonical` of this block as written (placeholder
included): `7e318370f0e838b2e7a05b85f158660659ad45179a6a79a94679f823174ebfeb`.
14 statements, 45 actions, 4,506 of the 6,144 non-whitespace characters a managed
policy allows.

- **Exact ARNs.** The cluster, the service, the two roles, the instance profile
  and the log group, in both of its forms (`log-group:NAME` and
  `log-group:NAME:*`). `ecs:CreateCluster` additionally requires the `Name`,
  `Project` and `Environment` request tags.
- **Patterns.** Only where AWS assigns part of the name:
  - the task definition revision: `task-definition/ec-portfolio-demo-api-measure:*`
    does not match the production family `ec-portfolio-demo-api`;
  - the Auto Scaling group ID (the group name is fixed);
  - the launch template ID (create is request-tag conditioned, changes are
    resource-tag conditioned on the measurement `Name`).
- **`Resource "*"`.** Only `autoscaling:DescribeScheduledActions`, which has no
  resource type in the service reference.
- **Create, read and delete; update only where the stack needs it.**
  - `autoscaling:UpdateAutoScalingGroup`: the switch between instance types (a
    new launch template version), the operator's desired capacity changes and
    the provider's drain to 0 before a delete;
  - `ec2:CreateLaunchTemplateVersion` and `ec2:ModifyLaunchTemplate`: the switch;
  - `ecs:UpdateService`: a new task definition revision, for example when the
    production API image changes while the stack exists.

  No `ecs:UpdateCluster`, `ecs:PutClusterCapacityProviders`,
  `iam:UpdateAssumeRolePolicy`, `iam:UpdateRoleDescription` or
  `logs:DeleteRetentionPolicy`, and no untagging (`ecs:UntagResource`,
  `iam:UntagRole`, `iam:UntagInstanceProfile`, `logs:UntagResource`,
  `autoscaling:DeleteTags`): an unexpected update fails closed with an
  AccessDenied.
- **Tags on create only.** `ecs:TagResource` is limited by `ecs:CreateAction` to
  `CreateCluster`, `CreateService` and `RegisterTaskDefinition`. `iam:TagRole`,
  `iam:TagInstanceProfile`, `logs:TagResource` and
  `autoscaling:CreateOrUpdateTags` are on the exact resources. The launch
  template's tags use `ec2:CreateTags` from the inline statement `Ec2DemoApply`.
- **`iam:PassRole`.** The host role only to `ec2.amazonaws.com` (the launch
  template, the instance profile and the Auto Scaling launch check), the task
  execution role only to `ecs-tasks.amazonaws.com` (`RegisterTaskDefinition`
  passes it as `executionRoleArn`).
- **Desired capacity.** `autoscaling:SetDesiredCapacity` is not granted. The
  operator raises and lowers the group with
  `aws autoscaling update-auto-scaling-group --desired-capacity`, as for the
  production group. The emergency stop is
  `aws autoscaling update-auto-scaling-group --auto-scaling-group-name ec-portfolio-demo-ecs-spot-measure --desired-capacity 0`.
- **Scheduled actions.** `autoscaling:PutScheduledUpdateGroupAction` and
  `autoscaling:DeleteScheduledAction` on the measurement group only, for the
  Demo root's backstop that returns the group to desired 0 outside the
  measurement window.
- **Deliberately absent:**
  - every Elastic IP action, in particular `ec2:AssociateAddress` and
    `ec2:DisassociateAddress`;
  - capacity provider actions: the measurement cluster has none, and the
    measurement group carries no `AmazonECSManaged` tag;
  - `ecs:RunTask`, `ecs:StartTask`, `ecs:ExecuteCommand` and
    `ecs:DeleteTaskDefinitions`;
  - `iam:AttachRolePolicy`, `iam:DetachRolePolicy`, permissions boundaries and
    `iam:CreateServiceLinkedRole` (`AWSServiceRoleForAutoScaling` and
    `AWSServiceRoleForECS` exist since Phase 6C-3);
  - every action on a production resource.
- **Reused, not repeated.**
  - `ecs:DescribeTaskDefinition`, `ecs:DeregisterTaskDefinition` and
    `logs:DescribeLogGroups` on `*` (`ECPortfolioTerraformApplyEcsApplication`);
  - `autoscaling:DescribeAutoScalingGroups`, `DescribeLifecycleHooks` and
    `DescribeScalingActivities` on `*` (`ECPortfolioTerraformApplySpotFoundation`);
  - from `Ec2DemoApply`: `ec2:Describe*`, `ec2:CreateTags` and `ec2:RunInstances`
    (the Auto Scaling launch check on `CreateAutoScalingGroup` and
    `UpdateAutoScalingGroup`).
- **No other condition.** `ecs:enable-execute-command` and `ecs:privileged` are
  not used, for the reason given under `ECPortfolioTerraformApplyEcsApplication`.
  The Demo root itself sets no execute command and no privileged container.

### `ECPortfolioTerraformPlanMeasurementStack`

Maintained by hand; this root does not manage it. The document below is the
reviewed source.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ReadExactMeasurementEcsCluster",
      "Effect": "Allow",
      "Action": [
        "ecs:DescribeClusters",
        "ecs:ListContainerInstances"
      ],
      "Resource": "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:cluster/ec-portfolio-demo-measure"
    },
    {
      "Sid": "ReadExactMeasurementEcsService",
      "Effect": "Allow",
      "Action": [
        "ecs:DescribeServices"
      ],
      "Resource": "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:service/ec-portfolio-demo-measure/ec-portfolio-demo-api-measure"
    },
    {
      "Sid": "ReadMeasurementContainerInstancesAndTasks",
      "Effect": "Allow",
      "Action": [
        "ecs:DescribeContainerInstances",
        "ecs:DescribeTasks"
      ],
      "Resource": [
        "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:container-instance/ec-portfolio-demo-measure/*",
        "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:task/ec-portfolio-demo-measure/*"
      ]
    },
    {
      "Sid": "ListMeasurementClusterTasks",
      "Effect": "Allow",
      "Action": [
        "ecs:ListTasks"
      ],
      "Resource": "*",
      "Condition": {
        "ArnEquals": {
          "ecs:cluster": "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:cluster/ec-portfolio-demo-measure"
        }
      }
    },
    {
      "Sid": "ReadMeasurementRolePolicyLists",
      "Effect": "Allow",
      "Action": [
        "iam:ListRolePolicies",
        "iam:ListAttachedRolePolicies"
      ],
      "Resource": [
        "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-ecs-spot-measure",
        "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-ecs-task-execution-measure"
      ]
    },
    {
      "Sid": "ReadExactMeasurementLogGroup",
      "Effect": "Allow",
      "Action": [
        "logs:ListTagsForResource",
        "logs:FilterLogEvents",
        "logs:DescribeLogStreams"
      ],
      "Resource": [
        "arn:aws:logs:ap-northeast-1:<ACCOUNT_ID>:log-group:/ec-portfolio/demo/ecs/measure",
        "arn:aws:logs:ap-northeast-1:<ACCOUNT_ID>:log-group:/ec-portfolio/demo/ecs/measure:*"
      ]
    },
    {
      "Sid": "ReadMeasurementLogStreams",
      "Effect": "Allow",
      "Action": [
        "logs:GetLogEvents"
      ],
      "Resource": "arn:aws:logs:ap-northeast-1:<ACCOUNT_ID>:log-group:/ec-portfolio/demo/ecs/measure:log-stream:*"
    },
    {
      "Sid": "ReadAutoScalingActivityForMeasurement",
      "Effect": "Allow",
      "Action": [
        "autoscaling:DescribeScheduledActions",
        "autoscaling:DescribeScalingActivities",
        "autoscaling:DescribeAutoScalingInstances"
      ],
      "Resource": "*"
    }
  ]
}
```

`scripts/policy-gate.sh canonical` of this block as written (placeholder
included): `cb0302816f61d73a7913dc3814bc9aad07290e13f2a72284a70584958ce0378f`.
8 statements, 15 actions, 1,993 of the 6,144 non-whitespace characters a managed
policy allows. Every action is a read (`Describe*`, `List*`, `Get*` or
`logs:FilterLogEvents`) by the service reference access levels.

- **Refresh of the Demo plans.** `ecs:DescribeClusters` and `DescribeServices`
  on the exact cluster and service, `logs:ListTagsForResource` on the log group,
  `iam:ListRolePolicies` and `ListAttachedRolePolicies` on the two roles, and
  `autoscaling:DescribeScheduledActions`.
- **Observation of a measurement run**, without Terraform:
  - `ecs:ListContainerInstances`, `DescribeContainerInstances`, `ListTasks` and
    `DescribeTasks` on the measurement cluster: the host registered and the task
    is running;
  - `logs:FilterLogEvents`, `DescribeLogStreams` and `GetLogEvents` on the
    measurement log group and its streams only: the probe, GC, API and load
    driver lines;
  - `autoscaling:DescribeScalingActivities` and `DescribeAutoScalingInstances`:
    launch and `InService` times, and any ABANDON.
- **`Resource "*"`.** `ecs:ListTasks` only with the condition `ArnEquals`
  `ecs:cluster` = the measurement cluster, and the three Auto Scaling describes,
  which have no resource type.
- **Reused, not repeated.** `ecs:DescribeTaskDefinition`,
  `logs:DescribeLogGroups`, `iam:GetRole`, `iam:GetRolePolicy`,
  `iam:GetInstanceProfile`, `autoscaling:DescribeAutoScalingGroups`,
  `DescribeLifecycleHooks`, `ec2:Describe*` and `cloudwatch:GetMetricData` are
  already in the Plan inline policy.
- After this change `ECPortfolioTerraformPlan` can read the content of the
  measurement log group. The probe and the load driver print only numbers and
  fixed names; the API writes its request lines, as it does in the production
  log group, and no secret.

### Measurement runtime roles (Demo root)

Not access-root documents. The Demo root writes each as the one inline policy of
its measurement role. They are reviewed here, next to the Terraform permissions
that create them, so that the identities the measurement host and task use at
run time are fixed as well. Every value in them is known when the Demo root is
planned, so the Demo change compares its rendered policies with these documents
canonically before any apply, with `<ACCOUNT_ID>`, `<RUNTIME_ARTIFACTS_BUCKET>`
and `<ORIGIN_TLS_BUCKET>` written back in.

#### Host role `ec-portfolio-demo-ecs-spot-measure`: `measurement-host`

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "RegisterWithMeasurementClusterOnly",
      "Effect": "Allow",
      "Action": [
        "ecs:RegisterContainerInstance",
        "ecs:DeregisterContainerInstance",
        "ecs:SubmitAttachmentStateChanges",
        "ecs:SubmitContainerStateChange",
        "ecs:SubmitTaskStateChange"
      ],
      "Resource": "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:cluster/ec-portfolio-demo-measure"
    },
    {
      "Sid": "PollAndDrainMeasurementClusterInstances",
      "Effect": "Allow",
      "Action": [
        "ecs:Poll",
        "ecs:StartTelemetrySession",
        "ecs:UpdateContainerInstancesState"
      ],
      "Resource": "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:container-instance/ec-portfolio-demo-measure/*"
    },
    {
      "Sid": "DiscoverAgentPollEndpoint",
      "Effect": "Allow",
      "Action": "ecs:DiscoverPollEndpoint",
      "Resource": "*"
    },
    {
      "Sid": "GetEcrAuthorizationToken",
      "Effect": "Allow",
      "Action": "ecr:GetAuthorizationToken",
      "Resource": "*"
    },
    {
      "Sid": "PullDemoApiImage",
      "Effect": "Allow",
      "Action": [
        "ecr:BatchCheckLayerAvailability",
        "ecr:GetDownloadUrlForLayer",
        "ecr:BatchGetImage"
      ],
      "Resource": "arn:aws:ecr:ap-northeast-1:<ACCOUNT_ID>:repository/ec-portfolio-demo-api"
    },
    {
      "Sid": "ReadPinnedRuntimeBundleVersion",
      "Effect": "Allow",
      "Action": "s3:GetObjectVersion",
      "Resource": "arn:aws:s3:::<RUNTIME_ARTIFACTS_BUCKET>/runtime/spot-runtime.tar.gz"
    },
    {
      "Sid": "ReadOriginTlsArchiveOnly",
      "Effect": "Allow",
      "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::<ORIGIN_TLS_BUCKET>/origin-tls/letsencrypt.tar.gz"
    },
    {
      "Sid": "ReadOriginVerificationToken",
      "Effect": "Allow",
      "Action": "ssm:GetParameter",
      "Resource": "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/origin/verify-token"
    },
    {
      "Sid": "CompleteOwnLaunchLifecycleAction",
      "Effect": "Allow",
      "Action": "autoscaling:CompleteLifecycleAction",
      "Resource": "arn:aws:autoscaling:ap-northeast-1:<ACCOUNT_ID>:autoScalingGroup:*:autoScalingGroupName/ec-portfolio-demo-ecs-spot-measure"
    }
  ]
}
```

Canonical `bf82e6b8aa0d156809364451464339e3d59d7db9a7ec1b206fd4e282df972c35`, 9 statements, 17 actions.

- The production Spot role's ECS agent, image pull, runtime bundle, verification
  token and lifecycle statements, with the cluster, its container instances and
  the Auto Scaling group replaced by the measurement ones. A measurement host
  cannot register with the production cluster, and a production host cannot
  register with this one: each role names only its own cluster.
- The Auto Scaling group is named by its fixed name with the group ID as `*`,
  the same form the Apply policies use. The ID exists only once the group does,
  and the exact ARN would leave this document unknown in the plan that creates
  it.
- The origin TLS archive is read only (`s3:GetObject`). The bootstrap restores
  the certificate for the local HTTPS end-to-end check, and a measurement host
  can never write it back (`s3:PutObject` is absent).
- Not granted: the production role's `origin-eip-promotion`
  (`ec2:AssociateAddress`, `ec2:DescribeAddresses`,
  `autoscaling:DescribeAutoScalingGroups`), `acme-dns-route53` and
  `session-manager-core`, and every other EC2, IAM, Route 53, Systems Manager
  session or S3 write action. The measurement instance profile is not the
  `ec2:InstanceProfile` the Spot statement of `ECPortfolioOriginEipAssociation`
  requires either, so the operator's promotion permission cannot target a
  measurement host.

#### Task execution role `ec-portfolio-demo-ecs-task-execution-measure`: `measurement-task-execution`

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "GetEcrAuthorizationToken",
      "Effect": "Allow",
      "Action": "ecr:GetAuthorizationToken",
      "Resource": "*"
    },
    {
      "Sid": "PullDemoApiImage",
      "Effect": "Allow",
      "Action": [
        "ecr:BatchCheckLayerAvailability",
        "ecr:GetDownloadUrlForLayer",
        "ecr:BatchGetImage"
      ],
      "Resource": "arn:aws:ecr:ap-northeast-1:<ACCOUNT_ID>:repository/ec-portfolio-demo-api"
    },
    {
      "Sid": "ReadApiRuntimeSecrets",
      "Effect": "Allow",
      "Action": "ssm:GetParameters",
      "Resource": [
        "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/db/master-password",
        "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/app/auth-jwt-secret"
      ]
    },
    {
      "Sid": "WriteMeasurementTaskLogs",
      "Effect": "Allow",
      "Action": [
        "logs:CreateLogStream",
        "logs:PutLogEvents"
      ],
      "Resource": "arn:aws:logs:ap-northeast-1:<ACCOUNT_ID>:log-group:/ec-portfolio/demo/ecs/measure:log-stream:*"
    }
  ]
}
```

Canonical `cd6ba5bf479ba3547ca7c186133cdf768874b792660300d3ab5d7ef63cedfb44`, 4 statements, 7 actions.

- The three policies of the production task execution role in one document,
  with the log group replaced by the measurement one. The production log group,
  and the observers and the cutover proof that read it, never see a measurement
  event.
- The same two parameters. The measurement API uses the production database and
  JWT secret; see the residual risks below.

### Existing grants that reach beyond the measurement resources

This change widens none of them. They are recorded because the measurement
stack runs next to production with the same Apply identity.

| # | Grant | What it allows here | Control |
| --- | --- | --- | --- |
| R1 | `Ec2DemoApply`: `ec2:CreateTags` and `ec2:DeleteTags` on `*` | Retagging the production launch template with the measurement `Name` brings it under the measurement statements, and the reverse brings the measurement template under `ECPortfolioTerraformApplySpotFoundation`. Apply can already change the production template through that policy, so nothing new becomes reachable | Exact saved plans; the Demo measurement plan gate requires every production address to be a no-op |
| R2 | `Ec2DemoApply`: `ec2:RunInstances` on `*` | With `PassMeasurementHostRoleToEc2`, an instance outside the group with the measurement profile. It could read the origin TLS archive and the verification token, as a production Spot host can; Apply can already pass the production Spot role | Procedure: measurement hosts are launched only by the measurement group |
| R3 | `Ec2DemoApply`: `ec2:ModifyInstanceCreditSpecification` on `*` | Switching a measurement or production host to `unlimited` credits, which bills sustained CPU | The launch template sets `standard`; each run reads the credit specification (`ec2:DescribeInstanceCreditSpecifications`, Plan) |
| R4 | `ECPortfolioTerraformApplyEcsApplication`: `ecs:DeregisterTaskDefinition` on `*` | Deregistering a production revision as well as a measurement one; the action has no resource type | Exact saved plans |
| R5 | This change: `iam:PutRolePolicy` on the two measurement roles | Writing any policy into them, for example an Elastic IP action into the host role. The same holds for every production role Apply manages | The Demo change compares the rendered policies with the documents above; exact saved plans |
| R6 | The measurement roles at run time | The origin TLS private key, the verification token, the database password and the JWT secret, as the production Spot host reads them. A measurement host is one more holder while it runs | No new ingress, no DNS name or Elastic IP on the host, no session access, host lifetime inside the measurement window |

### Verification

Offline, on every pull request (`scripts/measurement-stack-policy.test.sh` in the
Access root shell tests). It reads the four documents above from this README:

- each has the canonical SHA-256 recorded with it;
- a shape gate on each:
  - Allow only; no NotAction, NotResource or Principal;
  - exact action names, no wildcard, within the size limit;
  - no forbidden action: Elastic IP, instance launch and tagging, IAM policy
    attachment and boundaries, Route 53, Systems Manager sessions and commands,
    `ecs:ExecuteCommand`, capacity providers, `s3:PutObject`,
    `autoscaling:SetDesiredCapacity` and the like;
  - only reads in the Plan document;
  - `iam:PassRole` only on the two measurement roles, each to its exact service;
  - `*` only for the actions named above, `ecs:ListTasks` only with its
    `ecs:cluster` condition;
  - every other resource from a fixed list of measurement resources (and, for
    the runtime roles, the shared resources they read); launch templates only
    under the measurement `Name` tag;
  - no entry of that list matches a production ARN, with IAM wildcards
    evaluated;
- mutants that each must fail the shape gate.

This root: no Terraform file changes, and the Plan and Apply inline policies
render byte-identical to `main`, so its plan reports `No changes`.

Live, after the Demo change that creates the stack: its plan and apply succeed
with no AccessDenied, and the convergence plan as `ECPortfolioTerraformPlan`
reports `No changes`.

### Order after merge

Each step is approved separately; any AccessDenied or unexpected plan is a STOP.

1. Discovery: Plan carries 5 and Apply 13 customer managed policy references
   (14 if the Phase 6C-5c-1 policy was attached), no AWS managed policy and no
   boundary, and the baseline equals the previous one.
2. An administrator renders both JSON documents above from merged `main`, checks
   each canonical SHA-256 against the one recorded here, fills `<ACCOUNT_ID>`
   and creates the two policies. AccessAdmin has no `iam:CreatePolicy`.
3. The administrator attaches `ECPortfolioTerraformApplyMeasurementStack` to
   `ECPortfolioTerraformApply` and `ECPortfolioTerraformPlanMeasurementStack` to
   `ECPortfolioTerraformPlan` as customer managed policy references in the
   Identity Center console, and provisions each, one at a time.
4. Discovery: Apply lists 14 references (15 with the Phase 6C-5c-1 policy),
   Plan lists 6, and nothing else changed.
5. `ECPortfolioAccessAdmin` update from merged `main`, as in
   [Changing the `ECPortfolioAccessAdmin` policy](#changing-the-ecportfolioaccessadmin-policy),
   now with 20 customer managed policies. Then both new policies are read back:
   one version, the default, attached once, and their documents with the
   account ID replaced by `<ACCOUNT_ID>` have the canonical SHA-256 recorded
   here.
6. This root: a convergence plan with `No changes`.
7. The Demo root: the measurement stack change, separately approved.

After the measurement, the Demo teardown converges first. Then the
administrator detaches both policies, provisions, deletes them, and a change to
this README removes them from `CustomerManagedPolicyRead` (20 → 18).

## Phase 6C-5c cold standby runtime permissions

Phase 6C-5c runs the Demo origin on one Spot host on weekdays from 08:00 to
22:00 JST and keeps the existing On-Demand host (`aws_instance.demo`) stopped as
a cold standby. Five Step Functions state machines, started by EventBridge
Scheduler and by EventBridge events, open and close the day, watch the origin,
bring the On-Demand host up when the Spot host cannot serve, and move the origin
Elastic IP. They keep a DynamoDB control table for idempotency, the run lock and
the operator switches, run fixed Systems Manager command documents on the hosts,
and report failures through EventBridge rules to the existing SNS topic. A
recurring scheduled action on the production Spot group and the existing
`ec2-stop` and `rds-stop` schedules, retimed, stop whatever is still running
after the close if the close itself fails.

This change grants what the Demo root needs to create, read, change and remove
those resources, what the operator needs to run the cold standby by hand when
the automation cannot, and, for a limited time, what the pre-cutover rehearsal
of the On-Demand public IPv4 needs. It creates none of these resources, changes
no live resource and neither inline policy, and enables no schedule.

The names below are fixed by this change. The Demo root must use exactly these,
or its plan and apply fail with an AccessDenied.

| Resource | Name |
| --- | --- |
| State machines | `ec-portfolio-demo-day-open`, `ec-portfolio-demo-ready-check`, `ec-portfolio-demo-day-close`, `ec-portfolio-demo-origin-guard`, `ec-portfolio-demo-od-standby` |
| Roles | `ec-portfolio-demo-runtime-orchestrator` and `ec-portfolio-demo-runtime-eip-writer` (trusted by `states.amazonaws.com`), `ec-portfolio-demo-runtime-events` (trusted by `events.amazonaws.com`) |
| Control table | `ec-portfolio-demo-runtime-control` |
| Rules (default event bus) | `ec-portfolio-demo-origin-guard-signals`, `ec-portfolio-demo-spot-capacity-unavailable`, `ec-portfolio-demo-runtime-orchestration-failed` |
| New schedules (group `ec-portfolio-demo-runtime`) | `ec-portfolio-demo-day-open`, `ec-portfolio-demo-ready-check`, `ec-portfolio-demo-day-close`, `ec-portfolio-demo-origin-guard-tick` |
| Existing schedules (same group) | `ec-portfolio-demo-rds-start`, `ec-portfolio-demo-ec2-start`, `ec-portfolio-demo-ec2-stop`, `ec-portfolio-demo-rds-stop`: updated (disabled or retimed), never deleted by this change |
| Command documents | `ec-portfolio-demo-od-readiness`, `ec-portfolio-demo-spot-smoke` |
| Production group backstop | a scheduled action on `ec-portfolio-demo-ecs-spot` (minimum size 0, maximum size at most 2) |

`ec-portfolio-demo-runtime-eip-writer` is the only runtime role the Demo root may
grant `ec2:AssociateAddress`; it is the role of `origin-guard`, the single
writer of the origin Elastic IP. That grant lives in the Demo root and is
reviewed there; this change only lets the Apply permission set create the role.

| Permission set | Change | Where |
| --- | --- | --- |
| `ECPortfolioTerraformPlan` | new customer managed policy `ECPortfolioTerraformPlanRuntimeOrchestration`, attached as its seventh | created and attached by an administrator from the document below; this root manages neither |
| `ECPortfolioTerraformApply` | new customer managed policies `ECPortfolioTerraformApplyRuntimeOrchestration` (fifteenth), `ECPortfolioTerraformApplyColdStandby` (sixteenth), `ECPortfolioColdStandbyOperator` (seventeenth) and, until the rehearsal is over, `ECPortfolioColdStandbyRehearsal` (eighteenth) | the same |
| `ECPortfolioTerraformPlan`, `ECPortfolioTerraformApply` | fail-closed guardrails on both inline policies (see [Guardrails](#guardrails)); neither inline document changes because of them | `policy_guardrails.tf`, `permission_sets.tf` |
| `ECPortfolioAccessAdmin` | `CustomerManagedPolicyRead` lists the five new policies (20 → 25 ARNs) | the document above; no new write |

Neither inline policy can take the new grants: on 2026-10-16 the discovery read
10,180 (Apply) and 8,613 (Plan) of the 10,240 non-whitespace characters
Identity Center allows. The permission sets reference 14 (Apply) and 6 (Plan)
customer managed policies; with this change Apply carries 18, and 17 once the
rehearsal policy is removed, of the 20 the applied IAM quota "Managed policies
per role" allows (confirmed on 2026-09-29), and Plan carries 7.

The documents were derived from the API calls AWS provider 6.62 makes on
create, read, update and delete, mapped to IAM actions through the AWS service
reference:

- `aws_sfn_state_machine`, `aws_dynamodb_table`, `aws_iam_role`,
  `aws_iam_role_policy`, `aws_cloudwatch_event_rule`,
  `aws_cloudwatch_event_target` and `aws_scheduler_schedule`: as in the Phase
  6C-5c-1 draft (PR #71), widened to five state machines and three roles.
- `aws_ssm_document`: `CreateDocument`; `DescribeDocument`, `GetDocument` and
  `DescribeDocumentPermission` on every read; `UpdateDocument` and
  `UpdateDocumentDefaultVersion`; `DeleteDocument`; the tag calls. The provider
  calls `ModifyDocumentPermission` only when the `permissions` argument is set,
  which shares a document with other accounts. It is not granted, so the Demo
  root must not set that argument.
- `aws_autoscaling_schedule`: `PutScheduledUpdateGroupAction`,
  `DescribeScheduledActions`, `DeleteScheduledAction`.

A provider upgrade, or an argument these resources do not use yet (state machine
logging, tracing, `publish`, encryption with a customer managed key, table
streams, point-in-time recovery, replicas, a dead-letter queue or role on an
event target, document sharing), needs the same check again; a missing
permission then fails closed with an AccessDenied.

Not granted anywhere in this change: `ec2:AssociateAddress` and
`ec2:DisassociateAddress` (the operator keeps `ECPortfolioOriginEipAssociation`),
`ec2:TerminateInstances`, `ec2:RunInstances`, `ec2:ModifyInstanceAttribute`,
`autoscaling:SetDesiredCapacity`, `rds:ModifyDBInstance`, `rds:DeleteDBInstance`,
`rds:RebootDBInstance`, `ssm:SendCommand`, `ssm:ModifyDocumentPermission`,
`scheduler:DeleteSchedule` on the existing schedules (their removal is a later,
separate change), and `states:RedriveExecution`. Redrive is denied explicitly on
the five state machines' executions, in both the Apply and the Plan policy: a
redrive resumes a failed execution at its failed state, which may be a write
whose guard it then skips. A failed run is recovered by a new, approved manual
execution instead.

### `ECPortfolioTerraformApplyRuntimeOrchestration`

Maintained by hand; this root does not manage it. The document below is the
reviewed source; it is PR #71's policy widened to the five state machines and
three roles, with the redrive denial.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ManageExactRuntimeStateMachines",
      "Effect": "Allow",
      "Action": [
        "states:CreateStateMachine",
        "states:DescribeStateMachine",
        "states:UpdateStateMachine",
        "states:DeleteStateMachine",
        "states:ListStateMachineVersions",
        "states:TagResource",
        "states:UntagResource",
        "states:ListTagsForResource"
      ],
      "Resource": [
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-day-open",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-ready-check",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-day-close",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-origin-guard",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-od-standby"
      ]
    },
    {
      "Sid": "ValidateStateMachineDefinitions",
      "Effect": "Allow",
      "Action": "states:ValidateStateMachineDefinition",
      "Resource": "*"
    },
    {
      "Sid": "StartRuntimeStateMachineRehearsals",
      "Effect": "Allow",
      "Action": [
        "states:StartExecution",
        "states:ListExecutions"
      ],
      "Resource": [
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-day-open",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-ready-check",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-day-close",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-origin-guard",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-od-standby"
      ]
    },
    {
      "Sid": "ObserveRuntimeStateMachineExecutions",
      "Effect": "Allow",
      "Action": [
        "states:DescribeExecution",
        "states:GetExecutionHistory",
        "states:StopExecution"
      ],
      "Resource": [
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-day-open:*",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-ready-check:*",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-day-close:*",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-origin-guard:*",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-od-standby:*"
      ]
    },
    {
      "Sid": "ManageExactRuntimeRoles",
      "Effect": "Allow",
      "Action": [
        "iam:CreateRole",
        "iam:GetRole",
        "iam:UpdateRoleDescription",
        "iam:UpdateAssumeRolePolicy",
        "iam:DeleteRole",
        "iam:TagRole",
        "iam:UntagRole",
        "iam:ListRolePolicies",
        "iam:ListAttachedRolePolicies",
        "iam:ListInstanceProfilesForRole",
        "iam:PutRolePolicy",
        "iam:GetRolePolicy",
        "iam:DeleteRolePolicy"
      ],
      "Resource": [
        "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-runtime-orchestrator",
        "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-runtime-eip-writer",
        "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-runtime-events"
      ]
    },
    {
      "Sid": "PassRuntimeOrchestratorRoleToStepFunctions",
      "Effect": "Allow",
      "Action": "iam:PassRole",
      "Resource": "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-runtime-orchestrator",
      "Condition": {
        "StringEquals": {
          "iam:PassedToService": "states.amazonaws.com"
        }
      }
    },
    {
      "Sid": "PassRuntimeEipWriterRoleToStepFunctions",
      "Effect": "Allow",
      "Action": "iam:PassRole",
      "Resource": "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-runtime-eip-writer",
      "Condition": {
        "StringEquals": {
          "iam:PassedToService": "states.amazonaws.com"
        }
      }
    },
    {
      "Sid": "PassRuntimeEventsRoleToEventBridge",
      "Effect": "Allow",
      "Action": "iam:PassRole",
      "Resource": "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-runtime-events",
      "Condition": {
        "StringEquals": {
          "iam:PassedToService": "events.amazonaws.com"
        }
      }
    },
    {
      "Sid": "ManageExactRuntimeControlTable",
      "Effect": "Allow",
      "Action": [
        "dynamodb:CreateTable",
        "dynamodb:DescribeTable",
        "dynamodb:UpdateTable",
        "dynamodb:DeleteTable",
        "dynamodb:DescribeTimeToLive",
        "dynamodb:UpdateTimeToLive",
        "dynamodb:DescribeContinuousBackups",
        "dynamodb:TagResource",
        "dynamodb:UntagResource",
        "dynamodb:ListTagsOfResource"
      ],
      "Resource": "arn:aws:dynamodb:ap-northeast-1:<ACCOUNT_ID>:table/ec-portfolio-demo-runtime-control"
    },
    {
      "Sid": "ManageExactRuntimeRules",
      "Effect": "Allow",
      "Action": [
        "events:PutRule",
        "events:DescribeRule",
        "events:DeleteRule",
        "events:PutTargets",
        "events:RemoveTargets",
        "events:ListTargetsByRule",
        "events:TagResource",
        "events:UntagResource",
        "events:ListTagsForResource"
      ],
      "Resource": [
        "arn:aws:events:ap-northeast-1:<ACCOUNT_ID>:rule/ec-portfolio-demo-origin-guard-signals",
        "arn:aws:events:ap-northeast-1:<ACCOUNT_ID>:rule/ec-portfolio-demo-spot-capacity-unavailable",
        "arn:aws:events:ap-northeast-1:<ACCOUNT_ID>:rule/ec-portfolio-demo-runtime-orchestration-failed"
      ]
    },
    {
      "Sid": "ManageExactRuntimeSchedules",
      "Effect": "Allow",
      "Action": [
        "scheduler:CreateSchedule",
        "scheduler:GetSchedule",
        "scheduler:UpdateSchedule",
        "scheduler:DeleteSchedule"
      ],
      "Resource": [
        "arn:aws:scheduler:ap-northeast-1:<ACCOUNT_ID>:schedule/ec-portfolio-demo-runtime/ec-portfolio-demo-day-open",
        "arn:aws:scheduler:ap-northeast-1:<ACCOUNT_ID>:schedule/ec-portfolio-demo-runtime/ec-portfolio-demo-ready-check",
        "arn:aws:scheduler:ap-northeast-1:<ACCOUNT_ID>:schedule/ec-portfolio-demo-runtime/ec-portfolio-demo-day-close",
        "arn:aws:scheduler:ap-northeast-1:<ACCOUNT_ID>:schedule/ec-portfolio-demo-runtime/ec-portfolio-demo-origin-guard-tick"
      ]
    },
    {
      "Sid": "DenyRuntimeExecutionRedrive",
      "Effect": "Deny",
      "Action": "states:RedriveExecution",
      "Resource": [
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-day-open:*",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-ready-check:*",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-day-close:*",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-origin-guard:*",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-od-standby:*"
      ]
    }
  ]
}
```

Canonical SHA-256 (`scripts/policy-gate.sh canonical`): `326e60d18d480c759f259c330aed3ce83e76d09a57c7c10c9afaabbe17d632f7`.
5,535 of the 6,144 non-whitespace characters an IAM managed policy
may hold, counting `<ACCOUNT_ID>` as twelve.

### `ECPortfolioTerraformApplyColdStandby`

Maintained by hand; this root does not manage it. What the Demo root needs
beyond the runtime orchestration: the two command documents, the update of the
four existing schedules (to disable `rds-start` and `ec2-start`, which would
start the cold standby every morning, and to retime `ec2-stop` and `rds-stop` as
the close backstops), and the backstop scheduled action of the production group.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ManageExactRuntimeCommandDocuments",
      "Effect": "Allow",
      "Action": [
        "ssm:CreateDocument",
        "ssm:DescribeDocument",
        "ssm:GetDocument",
        "ssm:DescribeDocumentPermission",
        "ssm:UpdateDocument",
        "ssm:UpdateDocumentDefaultVersion",
        "ssm:DeleteDocument",
        "ssm:AddTagsToResource",
        "ssm:RemoveTagsFromResource",
        "ssm:ListTagsForResource"
      ],
      "Resource": [
        "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:document/ec-portfolio-demo-od-readiness",
        "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:document/ec-portfolio-demo-spot-smoke"
      ]
    },
    {
      "Sid": "ChangeExactLegacyRuntimeSchedules",
      "Effect": "Allow",
      "Action": [
        "scheduler:GetSchedule",
        "scheduler:UpdateSchedule"
      ],
      "Resource": [
        "arn:aws:scheduler:ap-northeast-1:<ACCOUNT_ID>:schedule/ec-portfolio-demo-runtime/ec-portfolio-demo-rds-start",
        "arn:aws:scheduler:ap-northeast-1:<ACCOUNT_ID>:schedule/ec-portfolio-demo-runtime/ec-portfolio-demo-ec2-start",
        "arn:aws:scheduler:ap-northeast-1:<ACCOUNT_ID>:schedule/ec-portfolio-demo-runtime/ec-portfolio-demo-ec2-stop",
        "arn:aws:scheduler:ap-northeast-1:<ACCOUNT_ID>:schedule/ec-portfolio-demo-runtime/ec-portfolio-demo-rds-stop"
      ]
    },
    {
      "Sid": "PutProductionGroupBackstop",
      "Effect": "Allow",
      "Action": "autoscaling:PutScheduledUpdateGroupAction",
      "Resource": "arn:aws:autoscaling:ap-northeast-1:<ACCOUNT_ID>:autoScalingGroup:*:autoScalingGroupName/ec-portfolio-demo-ecs-spot",
      "Condition": {
        "NumericEquals": {
          "autoscaling:MinSize": "0"
        },
        "NumericLessThanEquals": {
          "autoscaling:MaxSize": "2"
        }
      }
    },
    {
      "Sid": "DeleteProductionGroupScheduledAction",
      "Effect": "Allow",
      "Action": "autoscaling:DeleteScheduledAction",
      "Resource": "arn:aws:autoscaling:ap-northeast-1:<ACCOUNT_ID>:autoScalingGroup:*:autoScalingGroupName/ec-portfolio-demo-ecs-spot"
    },
    {
      "Sid": "ReadScheduledActions",
      "Effect": "Allow",
      "Action": "autoscaling:DescribeScheduledActions",
      "Resource": "*"
    }
  ]
}
```

Canonical SHA-256: `01f97613658bd6bfefd6ddf605c1dd1766f905f1eeb168ecfa20745c86ee569d`. 1,808 of 6,144 characters.

- `PutProductionGroupBackstop`: IAM cannot limit a scheduled action's desired
  capacity, only its minimum and maximum size, so those are pinned to 0 and at
  most 2. The Apply permission set can already change the group's desired
  capacity directly (`ECPortfolioTerraformApplySpotFoundation`), so this adds no
  new way to start a Spot host.
- The existing schedules get `scheduler:UpdateSchedule` only, by exact ARN.
  The new schedules keep theirs in `ECPortfolioTerraformApplyRuntimeOrchestration`.

### `ECPortfolioColdStandbyOperator`

Maintained by hand; this root does not manage it. The operator's long-term
break-glass for the cold standby, used when the state machines cannot act: start
and stop the On-Demand host and the database, and set the control table's
operator switches. It is for people, not for Terraform, like
`ECPortfolioOriginEipAssociation`.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "StartStopExactOnDemandStandby",
      "Effect": "Allow",
      "Action": [
        "ec2:StartInstances",
        "ec2:StopInstances"
      ],
      "Resource": "arn:aws:ec2:ap-northeast-1:<ACCOUNT_ID>:instance/i-01aab176822e4e38c"
    },
    {
      "Sid": "StartStopExactDemoDatabase",
      "Effect": "Allow",
      "Action": [
        "rds:StartDBInstance",
        "rds:StopDBInstance"
      ],
      "Resource": "arn:aws:rds:ap-northeast-1:<ACCOUNT_ID>:db:ec-portfolio-demo-mariadb"
    },
    {
      "Sid": "OperateExactRuntimeControlItems",
      "Effect": "Allow",
      "Action": [
        "dynamodb:GetItem",
        "dynamodb:PutItem",
        "dynamodb:DeleteItem"
      ],
      "Resource": "arn:aws:dynamodb:ap-northeast-1:<ACCOUNT_ID>:table/ec-portfolio-demo-runtime-control",
      "Condition": {
        "ForAllValues:StringEquals": {
          "dynamodb:LeadingKeys": [
            "maintenance",
            "mode",
            "lock#runtime",
            "standby-hold"
          ]
        },
        "Null": {
          "dynamodb:LeadingKeys": "false"
        }
      }
    }
  ]
}
```

Canonical SHA-256: `740d96e849a4708c68940e9255e7e53e609db3e120cf5d3c660676b4655938fe`. 807 of 6,144 characters.

- `StartStopExactOnDemandStandby` and `StartStopExactDemoDatabase` name one
  instance and one database. IAM cannot tell a graceful stop from
  `--force`; the runbook uses the graceful stop only. `StopDBInstance` with a
  snapshot also needs `rds:CreateDBSnapshot`, which is not granted.
- `OperateExactRuntimeControlItems` writes only the items whose partition key is
  `maintenance`, `mode`, `lock#runtime` or `standby-hold`. The `Null` condition
  keeps a request without a partition key from passing the `ForAllValues` test
  vacuously. Run records, instance records and promotion history stay the state
  machines' alone.

### `ECPortfolioTerraformPlanRuntimeOrchestration`

Maintained by hand; this root does not manage it. The Plan permission set's reads
for the Demo root's plans and for the operator's observation of runs and of the
control table. Read actions only, the definition check below, and the same
redrive denial.

`states:ValidateStateMachineDefinition` is the one action that is not a read by
name. AWS provider 6.62 calls it while it plans a state machine whose definition
is known, so the Demo root cannot be planned without it; the first P3-a plan
(2026-10-29) stopped with an AccessDenied on each of the five state machines. The
API checks the definition it is sent and returns the problems it finds; it does
not create, change, start or read any state machine. It has no resource-level
permission, so the statement names `*`, as the same statement in
`ECPortfolioTerraformApplyRuntimeOrchestration` does.

`states:DescribeStateMachineForExecution` (#125) returns the definition an
execution ran, as Step Functions recorded it when the execution started. A run
that starts while an apply updates its state machine may run either definition;
without this read the operator can only infer which one from state names in the
history, and a run that passes no state unique to either definition stays
undecided (the failover of 2026-12-08 18:08, one second after the #115 update).
It is a read of the same executions as `DescribeExecution` and
`GetExecutionHistory`, so it joins `ReadExactRuntimeExecutions` on the same five
execution ARNs.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ReadExactRuntimeStateMachines",
      "Effect": "Allow",
      "Action": [
        "states:DescribeStateMachine",
        "states:ListStateMachineVersions",
        "states:ListTagsForResource",
        "states:ListExecutions"
      ],
      "Resource": [
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-day-open",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-ready-check",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-day-close",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-origin-guard",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-od-standby"
      ]
    },
    {
      "Sid": "ValidateStateMachineDefinitions",
      "Effect": "Allow",
      "Action": "states:ValidateStateMachineDefinition",
      "Resource": "*"
    },
    {
      "Sid": "ReadExactRuntimeExecutions",
      "Effect": "Allow",
      "Action": [
        "states:DescribeExecution",
        "states:GetExecutionHistory",
        "states:DescribeStateMachineForExecution"
      ],
      "Resource": [
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-day-open:*",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-ready-check:*",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-day-close:*",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-origin-guard:*",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-od-standby:*"
      ]
    },
    {
      "Sid": "ReadExactRuntimeControlTable",
      "Effect": "Allow",
      "Action": [
        "dynamodb:DescribeTable",
        "dynamodb:DescribeContinuousBackups",
        "dynamodb:DescribeTimeToLive",
        "dynamodb:ListTagsOfResource",
        "dynamodb:GetItem"
      ],
      "Resource": "arn:aws:dynamodb:ap-northeast-1:<ACCOUNT_ID>:table/ec-portfolio-demo-runtime-control"
    },
    {
      "Sid": "ReadExactRuntimeRolePolicies",
      "Effect": "Allow",
      "Action": [
        "iam:ListRolePolicies",
        "iam:ListAttachedRolePolicies"
      ],
      "Resource": [
        "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-runtime-orchestrator",
        "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-runtime-eip-writer",
        "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-runtime-events"
      ]
    },
    {
      "Sid": "ReadExactRuntimeRules",
      "Effect": "Allow",
      "Action": [
        "events:DescribeRule",
        "events:ListTargetsByRule",
        "events:ListTagsForResource"
      ],
      "Resource": [
        "arn:aws:events:ap-northeast-1:<ACCOUNT_ID>:rule/ec-portfolio-demo-origin-guard-signals",
        "arn:aws:events:ap-northeast-1:<ACCOUNT_ID>:rule/ec-portfolio-demo-spot-capacity-unavailable",
        "arn:aws:events:ap-northeast-1:<ACCOUNT_ID>:rule/ec-portfolio-demo-runtime-orchestration-failed"
      ]
    },
    {
      "Sid": "ReadExactRuntimeCommandDocuments",
      "Effect": "Allow",
      "Action": [
        "ssm:DescribeDocument",
        "ssm:GetDocument",
        "ssm:DescribeDocumentPermission",
        "ssm:ListTagsForResource"
      ],
      "Resource": [
        "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:document/ec-portfolio-demo-od-readiness",
        "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:document/ec-portfolio-demo-spot-smoke"
      ]
    },
    {
      "Sid": "ReadScheduledActions",
      "Effect": "Allow",
      "Action": "autoscaling:DescribeScheduledActions",
      "Resource": "*"
    },
    {
      "Sid": "DenyRuntimeExecutionRedrive",
      "Effect": "Deny",
      "Action": "states:RedriveExecution",
      "Resource": [
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-day-open:*",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-ready-check:*",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-day-close:*",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-origin-guard:*",
        "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-od-standby:*"
      ]
    }
  ]
}
```

Canonical SHA-256: `ecfe0636ed2f142841321d75d011bc47568a2e77302e7c55d7864335f0ec5be0`. 3,468 of 6,144 characters.

### Verification of the cold standby policies

Offline, on every pull request: `scripts/cold-standby-policy.test.sh` reads the
four documents from this README, checks their recorded digests, runs a shape
gate (exact resources, exact conditions, read-only Plan apart from the definition
check, no forbidden action, the exact redrive denial, sizes) and requires the gate
to reject a set of mutants.
It also checks that `CustomerManagedPolicyRead` lists the four policies.

After the policies are attached, read-only, each separately approved:

1. Discovery: Plan lists 7 references and Apply 17; nothing else changed.
2. The four policies read back as AccessAdmin: one version, the default
   (two for the Plan policy once the definition check below is applied),
   attached once, and documents whose canonical SHA-256 (account ID replaced by
   `<ACCOUNT_ID>`) is the one recorded here.
3. `StartInstances`, `StopInstances`, `StartDBInstance` and `StopDBInstance`,
   as Apply, with `--dry-run` where the API offers it (EC2), on the exact
   resources (`DryRunOperation`) and on another instance (`UnauthorizedOperation`).

### Order after merge

Each step is approved separately; any AccessDenied or unexpected plan is a STOP.

1. Discovery: Plan carries 6 and Apply 14 customer managed policy references,
   no AWS managed policy and no boundary, and the baseline equals the previous
   one.
2. An administrator renders the five JSON documents above from merged `main`,
   checks each canonical SHA-256 against the one recorded here, fills
   `<ACCOUNT_ID>` and creates the five policies. AccessAdmin has no
   `iam:CreatePolicy`.
3. The administrator attaches `ECPortfolioTerraformPlanRuntimeOrchestration` to
   `ECPortfolioTerraformPlan` and the four Apply policies to
   `ECPortfolioTerraformApply` as customer managed policy references in the
   Identity Center console, and provisions each permission set, one at a time.
   `ECPortfolioColdStandbyRehearsal` is attached only when the rehearsal is
   approved, and may be left for then.
4. Discovery: Plan lists 7 references, Apply 18 (17 without the rehearsal
   policy), and nothing else changed.
5. `ECPortfolioAccessAdmin` update from merged `main`, as in
   [Changing the `ECPortfolioAccessAdmin` policy](#changing-the-ecportfolioaccessadmin-policy),
   now with 25 customer managed policies. Then the five policies are read back
   as in [Verification](#verification-of-the-cold-standby-policies).
6. This root: a convergence plan with `No changes`. The inline policies are
   unchanged and the new guardrails pass on them.
7. The Demo root: the cold standby changes, each separately approved.

### Removing the rehearsal policy

`ECPortfolioColdStandbyRehearsal` was the eighteenth Apply policy, maintained by
hand and attached only for the pre-cutover rehearsal of the On-Demand public
IPv4. It granted `ec2:ModifyNetworkInterfaceAttribute` on the On-Demand primary
network interface and instance, for `ec2:Attribute/AssociatePublicIpAddress`
`true` or `false` only. The state machines change that attribute with their own
role, and nothing in the production runbook depends on the policy. Its first
version also allowed `states:TestState` on `*`, removed before the rehearsal
(PR #94). Its last reviewed document had the canonical SHA-256
`cfb235207f62cf0e969781bc919f9fea62852cf079929e12356bb16b76ac4405`; that
document and its review stay in the Git history of this README (PR #78, PR #94).

Each step is approved separately; any AccessDenied or difference is a STOP.

1. After the rehearsal, the administrator detaches the policy from
   `ECPortfolioTerraformApply` and provisions. Done on 2026-12-02: the discovery
   showed Apply 17 and Plan 7 references, none of them the rehearsal policy.
2. The administrator deletes the policy; AccessAdmin has no `iam:DeletePolicy`.
   AccessAdmin, whose `CustomerManagedPolicyRead` still names it, then gets
   `NoSuchEntity` from `iam:GetPolicy` on its ARN.
3. This change, merged only after step 2, removes the policy from
   `CustomerManagedPolicyRead` (25 → 24), from this README and from
   `scripts/cold-standby-policy.test.sh`.
4. `ECPortfolioAccessAdmin` update from merged `main`, as in
   [Changing the `ECPortfolioAccessAdmin` policy](#changing-the-ecportfolioaccessadmin-policy),
   now with 24 customer managed policies.
5. Discovery: Apply 17 and Plan 7 references, and the baseline equals the
   previous one.

A later rehearsal that needs the grant again starts from a new reviewed
document.

### Adding the definition check to the Plan policy

`ECPortfolioTerraformPlanRuntimeOrchestration` was created without
`ValidateStateMachineDefinitions`. Version 2 added that one statement and nothing
else (the document above without the execution definition read of the next
section); the other four documents were unchanged. The previous version stays in
IAM for the rollback. Each step is approved separately; any AccessDenied or
difference is a STOP.

1. Discovery: Plan carries 7 and Apply 17 customer managed policy references, and
   the baseline equals the previous one. The Plan policy has fewer than five
   versions; IAM keeps at most five, so with five the change STOPs here and no
   version is deleted to make room.
2. An administrator renders the Plan document above from merged `main`, checks its
   canonical SHA-256 against the one recorded here, fills `<ACCOUNT_ID>` and
   creates it as a new version of `ECPortfolioTerraformPlanRuntimeOrchestration`
   with `--set-as-default`. The previous version is kept, not deleted. The policy
   stays attached under the same name, so no permission set reference changes.
   AccessAdmin cannot do this: its `iam:CreatePolicyVersion` names
   `ECPortfolioTerraformApplyOriginTls` only.
3. Discovery: Plan 7 and Apply 17 again; the permission set baseline equals the
   previous one, and the customer managed policy export differs only in this
   policy's row (default version, version count and document digest). Read back
   as AccessAdmin: the new version is the default and its canonical SHA-256 is the
   one recorded here; the previous version is still present, not the default,
   and its canonical SHA-256 is
   `f885a264c5798030da5c918b21b594579f5202417cf89a4be8d4134ba8afc84b`, the
   document before this change.
4. The Demo root: the P3-a saved plan, as before.

Rollback: the administrator makes the previous version the default again
(`iam:SetDefaultPolicyVersion`) and deletes nothing; the read-back of step 3 then
shows the previous version as the default, and the Demo plan fails closed with
the same AccessDenied.

### Adding the execution definition read to the Plan policy

> **Applied on 2026-12-25, checked on 2026-12-27.** It was not applied alone: the
> new Plan version of [one administrator session](#one-administrator-session)
> brought it at 08:55 JST, so that session took the place of steps 1 to 3 below, and
> the digest of that version is [its own](#standby-and-storage-digests), not the one
> above. Step 4 ran on 2026-12-27 at 10:40 JST: one execution of each of the five
> state machines returned its definition, last updated before that execution
> started, and the name outside the five got `AccessDeniedException` because no
> identity-based policy allows the action. Do not roll back as described here any
> more: the version before also lacks what the Demo root now reads
> ([that section's rollback](#standby-and-storage-rollback)).

The document above adds `states:DescribeStateMachineForExecution` to
`ReadExactRuntimeExecutions` (#125) and nothing else: the same five execution
ARNs, no new statement, and the other four documents are unchanged. The Demo
root's plans do not need it; it is for the operator's records of runs that
overlap a state machine update. Before it, the operator had only the state names
unique to one definition, and recorded a run that passed none as undecided. Each
step is approved separately; any AccessDenied or difference is a STOP.

1. Discovery: Plan carries 7 and Apply 17 customer managed policy references, and
   the baseline equals the previous one. The Plan policy has fewer than five
   versions; with five the change STOPs here and no version is deleted to make
   room.
2. An administrator renders the Plan document above from merged `main`, checks its
   canonical SHA-256 against the one recorded with it, fills `<ACCOUNT_ID>` and
   creates it as a new version of `ECPortfolioTerraformPlanRuntimeOrchestration`
   with `--set-as-default`. The previous version is kept, not deleted, and the
   policy stays attached under the same name, so no permission set reference
   changes.
3. Discovery: Plan 7 and Apply 17 again; the permission set baseline equals the
   previous one, and the customer managed policy export differs only in this
   policy's row (default version, version count and document digest). Read back
   as AccessAdmin: the new version is the default and its canonical SHA-256 is the
   one recorded with the document above; the previous version is still present,
   not the default, and its canonical SHA-256 is
   `0cddfdab77886feef085f7382ab373ff4812ea2f7553cd37729dba482cfda8fd`, the
   document with the definition check and without this read.
4. As `ec-portfolio-plan`: `aws stepfunctions describe-state-machine-for-execution`
   on one recent execution of each of the five state machines returns its
   definition (not printed in a record; its revision and update date are). The
   negative check uses an execution ARN that does not exist, of a state machine
   name outside the five, so it needs no real execution: the call must be
   `AccessDeniedException`. `ExecutionDoesNotExist` means the call passed
   authorization and is a STOP. The Demo root's saved plans are not affected; no
   Demo plan is needed for this change.

Rollback: the administrator makes the previous version the default again
(`iam:SetDefaultPolicyVersion`) and deletes nothing; the read-back of step 3 then
shows the previous version as the default, and the read of step 4 fails closed
with the same AccessDenied as before.

### Rollback

Every policy here is additive and outside this root. Detaching a policy and
provisioning removes its grants; the Demo resources it manages then fail closed
with an AccessDenied on the next plan. The inline policies are not touched, so
this root needs no rollback; reverting the guardrails is an ordinary change.

## Custom viewer domain permissions

The Demo root serves its three CloudFront distributions on `demo.yoonec.dev`
(Store), `admin.yoonec.dev` (Admin) and `api.yoonec.dev` (API)
(`infra/terraform/demo/domain.tf`). It requests one public ACM certificate per
distribution in `us-east-1`, validates it with a CNAME in the existing public
zone, attaches it with the alias to the distribution, and adds Alias `A`/`AAAA`
records. This change grants exactly that and nothing else. It creates no
permission set, no role and no resource, and changes no live resource.

| Permission set | Change | Where |
| --- | --- | --- |
| `ECPortfolioTerraformApply` | new customer managed policy `ECPortfolioTerraformApplyCustomDomain`, attached as its eighteenth of the 20 the "Managed policies per role" quota allows | created and attached by an administrator from the document below; this root manages neither |
| `ECPortfolioTerraformPlan` | one statement, `ReadCustomDomainCertificates`, in the inline policy | `policy_plan_custom_domain.tf` |
| `ECPortfolioAccessAdmin` | `CustomerManagedPolicyRead` lists the new policy (24 → 25 ARNs) | the document above; no new write |

The Apply inline policy has no room (10,180 of 10,240 non-whitespace
characters), so the Apply grants go into their own customer managed policy, as
every Demo phase since Phase 6C-3 does. `ECPortfolioTerraformApplyOriginTls`
is not extended: its documents are not in this repository, and it already
holds four of the five versions IAM keeps.

### `ECPortfolioTerraformApplyCustomDomain`

Maintained by hand; this root does not manage it. The document carries no
live identifier: the hosted zone ID and the distribution IDs are placeholders,
filled only when the policy is created (step 2 of the order below).

`scripts/policy-gate.sh canonical` of this block as written (placeholders
included): `0539f40eeeac303b83af0d1bf9bc5a0c8df5ff63113ba93c4b4afc00bc5ea98a`.
7 statements, 9 actions, 2,440 of the 6,144 non-whitespace characters a
managed policy allows (filled).

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "RequestExactCustomDomainCertificates",
      "Effect": "Allow",
      "Action": "acm:RequestCertificate",
      "Resource": "*",
      "Condition": {
        "StringEquals": {
          "aws:RequestedRegion": "us-east-1",
          "acm:ValidationMethod": "DNS",
          "aws:RequestTag/Project": "ec-portfolio",
          "aws:RequestTag/Environment": "demo"
        },
        "ForAllValues:StringEquals": {
          "acm:DomainNames": [
            "demo.yoonec.dev",
            "admin.yoonec.dev",
            "api.yoonec.dev"
          ]
        },
        "Null": {
          "acm:DomainNames": "false"
        }
      }
    },
    {
      "Sid": "TagNewCustomDomainCertificates",
      "Effect": "Allow",
      "Action": "acm:AddTagsToCertificate",
      "Resource": "arn:aws:acm:us-east-1:<ACCOUNT_ID>:certificate/*",
      "Condition": {
        "StringEquals": {
          "aws:RequestTag/Project": "ec-portfolio",
          "aws:RequestTag/Environment": "demo"
        }
      }
    },
    {
      "Sid": "ManageProjectCertificates",
      "Effect": "Allow",
      "Action": [
        "acm:AddTagsToCertificate",
        "acm:DeleteCertificate"
      ],
      "Resource": "arn:aws:acm:us-east-1:<ACCOUNT_ID>:certificate/*",
      "Condition": {
        "StringEquals": {
          "aws:ResourceTag/Project": "ec-portfolio",
          "aws:ResourceTag/Environment": "demo"
        }
      }
    },
    {
      "Sid": "ReadCustomDomainCertificates",
      "Effect": "Allow",
      "Action": [
        "acm:DescribeCertificate",
        "acm:ListTagsForCertificate"
      ],
      "Resource": "arn:aws:acm:us-east-1:<ACCOUNT_ID>:certificate/*"
    },
    {
      "Sid": "ManageExactCustomDomainAliasRecords",
      "Effect": "Allow",
      "Action": "route53:ChangeResourceRecordSets",
      "Resource": "arn:aws:route53:::hostedzone/<HOSTED_ZONE_ID>",
      "Condition": {
        "ForAllValues:StringEquals": {
          "route53:ChangeResourceRecordSetsNormalizedRecordNames": [
            "demo.yoonec.dev",
            "admin.yoonec.dev",
            "api.yoonec.dev"
          ],
          "route53:ChangeResourceRecordSetsRecordTypes": [
            "A",
            "AAAA"
          ],
          "route53:ChangeResourceRecordSetsActions": [
            "CREATE",
            "UPSERT",
            "DELETE"
          ]
        }
      }
    },
    {
      "Sid": "ManageCustomDomainValidationRecords",
      "Effect": "Allow",
      "Action": "route53:ChangeResourceRecordSets",
      "Resource": "arn:aws:route53:::hostedzone/<HOSTED_ZONE_ID>",
      "Condition": {
        "ForAllValues:StringLike": {
          "route53:ChangeResourceRecordSetsNormalizedRecordNames": [
            "_*.demo.yoonec.dev",
            "_*.admin.yoonec.dev",
            "_*.api.yoonec.dev"
          ]
        },
        "ForAllValues:StringEquals": {
          "route53:ChangeResourceRecordSetsRecordTypes": [
            "CNAME"
          ],
          "route53:ChangeResourceRecordSetsActions": [
            "CREATE",
            "UPSERT",
            "DELETE"
          ]
        }
      }
    },
    {
      "Sid": "UpdateExactDemoDistributions",
      "Effect": "Allow",
      "Action": "cloudfront:UpdateDistribution",
      "Resource": [
        "arn:aws:cloudfront::<ACCOUNT_ID>:distribution/<STORE_DISTRIBUTION_ID>",
        "arn:aws:cloudfront::<ACCOUNT_ID>:distribution/<ADMIN_DISTRIBUTION_ID>",
        "arn:aws:cloudfront::<ACCOUNT_ID>:distribution/<API_DISTRIBUTION_ID>"
      ]
    }
  ]
}
```

- ACM, all in `us-east-1`:
  - `RequestCertificate` has no resource-level permission, so the resource is
    `*`. The conditions bind it to `us-east-1`, DNS validation, exactly the three
    names (`acm:DomainNames`, required present) and the project tags the Demo
    provider sends on create (`default_tags`).
  - `AddTagsToCertificate` is allowed in two statements. One covers the tags
    sent with the request, which have to carry the project tags. The other
    covers a later tag change on a certificate that already carries them.
  - `DeleteCertificate` (a replacement or a rollback) is only allowed on
    certificates tagged `Project = ec-portfolio` and `Environment = demo`.
  - `DescribeCertificate` and `ListTagsForCertificate` are the reads of
    `aws_acm_certificate` and `aws_acm_certificate_validation`.
  - Not granted:
    - `GetCertificate`, `ExportCertificate`, `ImportCertificate`,
      `RenewCertificate`, `ResendValidationEmail` and
      `RemoveTagsFromCertificate`
    - any private CA action
    - any other region
- Route 53, on the existing zone only:
  - The three names may hold only `A` and `AAAA`.
  - Only names `_*.` under the three may hold a `CNAME`; that is where ACM puts
    its validation records.
  - `CREATE`, `UPSERT` and `DELETE` each.
  - `GetChange`, `GetHostedZone` and `ListResourceRecordSets` are already in the
    Apply inline policy.
  - The existing `origin-demo.yoonec.dev` grant is unchanged and outside this
    policy.
- CloudFront:
  - `UpdateDistribution` on the Store, Admin and API distributions by exact
    ARN.
  - The API distribution is also in `ECPortfolioTerraformApplyOriginTls`. It
    is repeated here so that this change does not depend on that policy's
    version.
  - The reads and tag calls are already in the Apply inline policy.

Whether CloudFront needs more than `DescribeCertificate` from the caller to
attach a certificate is not documented as an IAM requirement; a missing action
fails closed with an AccessDenied on the distribution update, which is one
atomic call.

### Plan read (`policy_plan_custom_domain.tf`)

One statement, `ReadCustomDomainCertificates`: `acm:DescribeCertificate` and
`acm:ListTagsForCertificate` on every certificate of the account in
`us-east-1`, where the Demo has no other. These are the reads of the
convergence plan after the apply. The certificate content and private key
(`GetCertificate`, `ExportCertificate`) are not granted. Rendered offline with
the provider, the Plan inline policy grows from 44 to 45 statements and from
8,613 to 8,797 of the 10,240 non-whitespace characters. Every existing
statement and the whole Apply inline policy render unchanged, and the cold
standby guardrails report no grant. The canonical SHA-256 of the addition
(`<ACCOUNT_ID>` unfilled) is
`c82139c995018e41c2d9ee25bae7edfbe27953956d3f59eb6363157a8165ddfb`.

### Order after merge

Each step is approved separately; any AccessDenied or unexpected difference is
a STOP.

1. `ECPortfolioAccessAdmin`: replace its inline policy with the rendering of the
   document above from merged `main` (see
   [Changing the `ECPortfolioAccessAdmin` policy](#changing-the-ecportfolioaccessadmin-policy)).
2. An administrator renders `ECPortfolioTerraformApplyCustomDomain` from
   merged `main` and checks its canonical SHA-256 against the one recorded
   here. The placeholders are filled only in that rendering, at run time:
   - `<ACCOUNT_ID>`
   - `<HOSTED_ZONE_ID>`: the value the Demo root takes at run time as
     `route53_public_hosted_zone_id`, the public zone of `yoonec.dev` found by
     its exact name
   - `<STORE_DISTRIBUTION_ID>`, `<ADMIN_DISTRIBUTION_ID>` and
     `<API_DISTRIBUTION_ID>`: the Demo outputs
     `store_cloudfront_distribution_id`, `admin_cloudfront_distribution_id`
     and `cloudfront_distribution_id`

   No filled value is written back to this README, a log or a pull request.
   The administrator creates the policy from the rendering and attaches it to
   `ECPortfolioTerraformApply`. Discovery: Apply
   carries 18 customer managed policy references and Plan 7. Apart from the new
   reference, the baseline equals the previous one.
3. This root: a plan that changes only
   `aws_ssoadmin_permission_set_inline_policy.plan` (one statement added).
   Then apply, convergence and a discovery.
4. The Demo root: a credentialed plan of the custom domain change. Its apply
   runs while the runtime is off (see the Demo README).

Rollback: detach the policy and remove the Plan document. The certificates,
records and aliases then fail closed with an AccessDenied on the next Demo
plan; remove them from the Demo root first if they were applied.

## Cognito user pool permissions

Applied: steps 1 to 3 of the order below on 2026-12-10. The administrator
replaced the `ECPortfolioAccessAdmin` inline policy and created and attached
`ECPortfolioTerraformApplyCognito` with the base document as its only version.
This root then applied `0 added, 1 changed, 0 destroyed` (only
`aws_ssoadmin_permission_set_inline_policy.plan`), and the convergence plan
reports `No changes`. The read-back matched: Apply carries 19 and Plan 7
customer managed policy references, and no policy of
`ECPortfolioTerraformApply` allows `CreateUserPool`. Steps 4 onwards belong to
the Demo apply that creates the pool.

The Demo root is going to create one Amazon Cognito user pool for customer and
administrator sign-in. It will hold the pool itself (Essentials tier), a prefix
domain with managed login and its branding, the Store and Admin public app
clients, and the `admin` group. This change grants what Terraform needs to
create, update and refresh those resources, and nothing else. It creates no
permission set, no role and no Cognito resource, and changes no live resource.
The Demo resources come in a later change.

| Permission set | Change | Where |
| --- | --- | --- |
| `ECPortfolioTerraformApply` | new customer managed policy `ECPortfolioTerraformApplyCognito`, attached as its nineteenth of the 20 the "Managed policies per role" quota allows | created and attached by an administrator from the document below; this root manages neither |
| `ECPortfolioTerraformPlan` | two statements, `ReadDemoCognitoUserPool` and `ReadDemoCognitoUserPoolDomain`, in the inline policy | `policy_plan_cognito.tf` |
| `ECPortfolioAccessAdmin` | `CustomerManagedPolicyRead` lists the new policy (25 → 26 ARNs) | the document above; no new write |

The Apply inline policy has no room (10,180 of 10,240 non-whitespace
characters), so the Apply grants go into their own customer managed policy, as
every Demo change since Phase 6C-3 does.

### `ECPortfolioTerraformApplyCognito`

Maintained by hand; this root does not manage it. The only placeholder is
`<ACCOUNT_ID>`, filled when the policy is created (step 2 of the order below).

The policy has two documents. `scripts/cognito-policy.test.sh` reads both from
this README and checks their digests and shape.

- The base document, the block below. It is the only version of the policy and
  its default at all times except the create window. It does not allow
  `CreateUserPool`, and none of its statements works on a user pool that does
  not already carry both project tags.
- The create document: the base document plus the two statements
  `CreateDemoUserPool` and `TagDemoUserPoolOnCreate`
  ([below](#create-window-statements)). It is a version
  of the policy only during the create window (steps 6 to 8 of the order
  below), which opens right before the Demo apply that creates the user pool
  and closes as soon as that apply ends, whatever its result.

IAM numbers the versions itself (`v1`, `v2` and so on), so the order below
tells the documents apart by their canonical SHA-256, never by a version ID.

| Document | `scripts/policy-gate.sh canonical` (placeholder included) | Statements | Actions | Non-whitespace characters (filled, of 6,144) |
| --- | --- | ---: | ---: | ---: |
| base | `7d47c50b92bb2617c7a129fc9eb82cec4b53ac769c2e6cec0c10a3dbd22b58b8` | 4 | 20 | 1,663 |
| create | `fc9b1e93bfd8451a95ad9287eb31b8bbc55dfaab6772fa5549fb1edcd99c925b` | 6 | 21 | 2,258 |

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "TagDemoUserPool",
      "Effect": "Allow",
      "Action": "cognito-idp:TagResource",
      "Resource": "arn:aws:cognito-idp:ap-northeast-1:<ACCOUNT_ID>:userpool/*",
      "Condition": {
        "StringEquals": {
          "aws:ResourceTag/Project": "ec-portfolio",
          "aws:ResourceTag/Environment": "demo"
        },
        "ForAllValues:StringEquals": {
          "aws:TagKeys": ["Environment", "Name", "Owner", "Project"]
        }
      }
    },
    {
      "Sid": "ManageDemoUserPool",
      "Effect": "Allow",
      "Action": [
        "cognito-idp:CreateGroup",
        "cognito-idp:CreateManagedLoginBranding",
        "cognito-idp:CreateUserPoolClient",
        "cognito-idp:CreateUserPoolDomain",
        "cognito-idp:SetUserPoolMfaConfig",
        "cognito-idp:UpdateGroup",
        "cognito-idp:UpdateManagedLoginBranding",
        "cognito-idp:UpdateUserPool",
        "cognito-idp:UpdateUserPoolClient",
        "cognito-idp:UpdateUserPoolDomain"
      ],
      "Resource": "arn:aws:cognito-idp:ap-northeast-1:<ACCOUNT_ID>:userpool/*",
      "Condition": {
        "StringEquals": {
          "aws:ResourceTag/Project": "ec-portfolio",
          "aws:ResourceTag/Environment": "demo"
        }
      }
    },
    {
      "Sid": "ReadDemoUserPool",
      "Effect": "Allow",
      "Action": [
        "cognito-idp:DescribeManagedLoginBranding",
        "cognito-idp:DescribeManagedLoginBrandingByClient",
        "cognito-idp:DescribeUserPool",
        "cognito-idp:DescribeUserPoolClient",
        "cognito-idp:GetGroup",
        "cognito-idp:GetUserPoolMfaConfig",
        "cognito-idp:ListTagsForResource",
        "cognito-idp:ListUserPoolClients"
      ],
      "Resource": "arn:aws:cognito-idp:ap-northeast-1:<ACCOUNT_ID>:userpool/*",
      "Condition": {
        "StringEquals": {
          "aws:ResourceTag/Project": "ec-portfolio",
          "aws:ResourceTag/Environment": "demo"
        }
      }
    },
    {
      "Sid": "ReadDemoUserPoolDomain",
      "Effect": "Allow",
      "Action": "cognito-idp:DescribeUserPoolDomain",
      "Resource": "*",
      "Condition": {
        "StringEquals": {
          "aws:RequestedRegion": "ap-northeast-1"
        }
      }
    }
  ]
}
```

The actions are the calls AWS provider 6.62.0 makes for
`aws_cognito_user_pool`, `aws_cognito_user_pool_domain`,
`aws_cognito_managed_login_branding`, `aws_cognito_user_pool_client` and
`aws_cognito_user_group`. The resource types and condition keys are those of
the Service Authorization Reference for `cognito-idp`.

- Scope:
  - Cognito generates the user pool ID, so no grant can name the pool before
    it exists. Every grant is on the user pools of this account in
    `ap-northeast-1`, bound to the project tags the Demo provider sends on
    create (`default_tags`).
  - The create is bound with `aws:RequestTag`; every later call needs both tags
    on the pool (`aws:ResourceTag`). Another user pool of the account is
    reachable only if it carries both tags.
- `CreateUserPool` and `DescribeUserPoolDomain` have no resource-level
  permission, so their resource is `*`. The conditions bind them to the region
  and, for the create, to the project tags.
- `CreateDemoUserPool`, the create itself, is only in the create document.
  Outside the create window the role cannot create a user pool at all: another
  create fails closed with an AccessDenied on `CreateUserPool`, whatever
  Cognito does with its tags, and needs the same reviewed window.
  - AWS provider 6.62.0 calls `CreateUserPool` only to create the pool. Its
    read, update and import of `aws_cognito_user_pool` do not, so every later
    Demo plan and apply works with the base document. A replacement would need
    the create again; `prevent_destroy` and the missing `DeleteUserPool` stop
    one before that.
  - No other policy of `ECPortfolioTerraformApply` allows `CreateUserPool`. In
    the discovery of 2026-12-09 (the inline policy and the default version of
    the 18 customer managed policies, 130 statements), no statement matches
    it, wildcards and `NotAction` included, and the permission set has no AWS
    managed policy and no boundary. Step 5 of the order below checks this again
    against the current state, and step 8 checks the closed window with a
    policy simulation.
- `TagResource`:
  - A `CreateUserPool` that carries `UserPoolTags` also needs `TagResource`:
    the Service Authorization Reference lists it among the actions of the
    `CreateUserPool` operation, and the Cognito developer guide says the same
    for CloudFormation. AWS provider 6.62.0 sends the project tags in
    `CreateUserPool`. After the create it changes tags only through
    `TagResource` and `UntagResource`; its `UpdateUserPool` sends no tags.
  - `TagDemoUserPool` changes tags only on a pool that already carries both
    project tags, and only with the keys the Demo provider sets (`Project`,
    `Environment`, `Owner`, `Name`). It cannot bring another pool into scope.
  - `TagDemoUserPoolOnCreate` is the exception the create needs. A new pool has
    no tags yet, so the statement cannot require `aws:ResourceTag`, and
    Cognito has no condition key that tells a create from a later call. While
    it is in the default version, this role could put both project tags on
    another user pool of the account and bring it into scope, and the tags
    would stay, because `UntagResource` is not granted. It is therefore only in
    the create document, which is the default only during the create window
    (steps 6 to 8 of the order below).
- `ManageDemoUserPool` creates and updates the pool, its MFA configuration, the
  domain, the app clients, the group and the managed login branding.
- The reads are those of the Plan document below. The managed login branding
  read lists the app clients of the pool and reads the branding of each.
- Not granted:
  - `DeleteUserPool`. The Demo root keeps the pool with deletion protection
    and `prevent_destroy`. `UpdateUserPool` can turn deletion protection off,
    but this role still cannot delete the pool.
  - `DeleteUserPoolDomain`, `DeleteUserPoolClient`, `DeleteGroup`,
    `DeleteManagedLoginBranding` and `UntagResource`. Terraform destroys before
    it creates by default, so a replacement or a removal stops with an
    AccessDenied before anything changes. Either needs a reviewed policy
    version.
  - Every user and membership action (`Admin*`, `SignUp`, `ListUsers` and the
    rest). Administrator accounts and their `admin` group membership are
    created outside Terraform, each with its own approval, so no password ever
    reaches the Terraform state.
  - `AddCustomAttributes`, identity providers, resource servers, risk
    configuration, log delivery, UI customization, user import, replicas,
    `iam:PassRole`, SES and SNS.

Not verified offline: that Cognito evaluates `aws:ResourceTag` for each of
these actions as the Service Authorization Reference lists, and which resource
it evaluates for the `TagResource` of a `CreateUserPool` (granted here on
`userpool/*`). A miss fails closed with an AccessDenied in the first
credentialed Demo plan or apply, which is a STOP.

#### Create window statements

Added to the base document only for the create window. The create document is
the base document with these two statements appended to its `Statement` list:

```json
[
  {
    "Sid": "CreateDemoUserPool",
    "Effect": "Allow",
    "Action": "cognito-idp:CreateUserPool",
    "Resource": "*",
    "Condition": {
      "StringEquals": {
        "aws:RequestedRegion": "ap-northeast-1",
        "aws:RequestTag/Project": "ec-portfolio",
        "aws:RequestTag/Environment": "demo"
      }
    }
  },
  {
    "Sid": "TagDemoUserPoolOnCreate",
    "Effect": "Allow",
    "Action": "cognito-idp:TagResource",
    "Resource": "arn:aws:cognito-idp:ap-northeast-1:<ACCOUNT_ID>:userpool/*",
    "Condition": {
      "StringEquals": {
        "aws:RequestTag/Project": "ec-portfolio",
        "aws:RequestTag/Environment": "demo"
      },
      "ForAllValues:StringEquals": {
        "aws:TagKeys": ["Environment", "Name", "Owner", "Project"]
      }
    }
  }
]
```

The canonical SHA-256 does not depend on the order of the statements.

### Plan read (`policy_plan_cognito.tf`)

Two statements:

- `ReadDemoCognitoUserPool`: the reads of the Apply document above on the
  tagged user pools. The tag condition also keeps the app client secrets of
  any other pool out of reach.
- `ReadDemoCognitoUserPoolDomain`: `DescribeUserPoolDomain` in
  `ap-northeast-1`.

No user, group membership or export action is granted. Rendered offline with
the provider, the Plan inline policy grows from 45 to 47 statements and from
8,797 to 9,516 of the 10,240 non-whitespace characters. Every existing
statement and the whole Apply inline policy render unchanged, and the
guardrails report no grant. The canonical SHA-256 of the addition
(`<ACCOUNT_ID>` unfilled) is
`dde99c92c518b46f79c2a14e9f6903d773a482fc2c2d942fc7f1720572b1c749`.

### Order after merge

Each step is approved separately; any AccessDenied or unexpected difference is
a STOP, and nothing is retried. "The administrator" is a person working with
their own administrator access, never with the roles this root manages.
`<base digest>` and `<create digest>` are the two SHA-256 values in the table
above. A version is read back with `aws iam get-policy-version`, `<ACCOUNT_ID>`
is put back into its document, and `scripts/policy-gate.sh canonical` must
print the recorded digest.

1. `ECPortfolioAccessAdmin`: replace its inline policy with the rendering of the
   document above from merged `main` (see
   [Changing the `ECPortfolioAccessAdmin` policy](#changing-the-ecportfolioaccessadmin-policy)).
2. The administrator renders the base document from merged `main` with
   `<ACCOUNT_ID>` filled, checks its canonical SHA-256 against
   `<base digest>`, creates `ECPortfolioTerraformApplyCognito` with it and
   attaches it to `ECPortfolioTerraformApply`. Read back: the policy has one
   version, the default, with `<base digest>`. Discovery: Apply carries 19
   customer managed policy references and Plan 7. Apart from the new reference,
   the baseline equals the previous one. The create document is not a version
   of the policy at this point.
3. This root: a plan that changes only
   `aws_ssoadmin_permission_set_inline_policy.plan` (two statements added).
   Then apply, convergence and a discovery.
4. The Demo root: the Cognito resources, in their own change. A credentialed
   saved plan with the Plan role, reviewed before anything below: it creates
   the Cognito resources only, with no change, replacement or destroy of
   anything else, and passes `scripts/cold-standby-plan-gate.sh cognito`
   (see the Demo README). The window opens only after this review, so the
   review time is not part of it.
5. Pre-checks, by the administrator, right before the window opens:
   - Every user pool of the account in `ap-northeast-1`, all pages of
     `aws cognito-idp list-user-pools`: none is expected. Any pool, with or
     without the project tags, is a STOP, because the create document could
     tag it into scope. A pool left by an earlier interrupted create is
     imported in a reviewed change, never created again.
   - The saved plan still applies: the Demo state has the serial and lineage
     the plan was made from, no Terraform lock, and no other run on that
     state. A policy version change writes nothing to the Terraform state, so
     the window itself cannot make the saved plan stale.
   - The policy reads back as step 2 left it: one version, `<base digest>`,
     still attached to `ECPortfolioTerraformApply` (discovery 19 / 7).
   - No other policy of `ECPortfolioTerraformApply` allows `CreateUserPool`.
     The inline policy from that discovery and the default version document
     of each customer managed policy it references
     (`aws iam get-policy-version` output) are passed to
     `scripts/cognito-policy.test.sh`, which then also fails if any statement
     in them allows `cognito-idp:CreateUserPool`, wildcards and `NotAction`
     included. A finding is a STOP: closing the window would not take the
     create away.
6. The window opens: the administrator adds the create document from merged
   `main` as a new version and makes it the default in the same call
   (`aws iam create-policy-version --set-as-default`). Read back: two versions,
   the default with `<create digest>`. The `CreateDate` of the new version is
   recorded as the open time `T_open` (UTC). IAM changes are eventually
   consistent, so the apply starts no sooner than 60 seconds after the
   read-back. The wait lowers the chance of an early AccessDenied; it does not
   guarantee that the new default is in effect everywhere, because IAM gives no
   bound. Nothing probes the grant first: the create itself is the test, and an
   AccessDenied there ends the window as in step 8.
7. The apply, with the Apply role: the saved plan from step 4, once, without
   `-target` or `-refresh=false`. It is bounded at 15 minutes. At the bound the
   run gets SIGINT, never SIGKILL, so Terraform finishes the calls in flight and
   writes the state before it exits.
8. The window closes as soon as the apply process ends, whatever the result.
   The administrator who opened it closes it; closing depends neither on the
   apply process nor on its credentials:
   - Make the version with `<base digest>` the default, then delete every
     other version. The time of the switch is recorded as the close time
     `T_close` (UTC). The switch is eventually consistent too, so the create
     document can stay in effect for a short time after it.
   - Wait at least 60 seconds after the switch. Nobody uses the Apply role
     during the wait. As at the open, the wait does not guarantee that the
     create document is out of effect everywhere; step 9 covers the time after
     it.
   - Read back: one version, the default, with `<base digest>`, still attached
     to `ECPortfolioTerraformApply` (discovery 19 / 7).
   - A policy simulation, read only, as supplementary evidence:
     `aws iam simulate-principal-policy` for the Apply reserved role
     (`--policy-source-arn`), action `cognito-idp:CreateUserPool`, resource
     `*`, with the context of the Demo create (`aws:RequestedRegion`
     `ap-northeast-1`, `aws:RequestTag/Project` `ec-portfolio`,
     `aws:RequestTag/Environment` `demo`). Expected: `EvalDecision`
     `implicitDeny` with an empty `MissingContextValues`. Anything else is a
     STOP, an `implicitDeny` that lists a missing context value included. As
     a control that the context is complete, `aws iam simulate-custom-policy`
     with the create document and the same context returns `allowed`. The
     simulation reads the policies IAM stores, not what every endpoint
     enforces yet, so it replaces neither the wait nor the check of step 9.
     No user pool is created to test.
   - List every user pool of `ap-northeast-1` again, all pages, with the tags of
     each. After a success, exactly one pool is expected: the one in the Demo
     state, with exactly the tags of the Demo provider. After a failure before
     the pool exists, none is expected. Any other pool, or any other tag, is a
     STOP: see [Unexpected pool, tag or call](#unexpected-pool-tag-or-call).

   Then, by the result of the apply:
   - Success: steps 9 and 10.
   - Failure before the pool exists (an AccessDenied on the create, or a stale
     saved plan): nothing was created. STOP and report; a new plan needs a new
     approval.
   - Partial success (the pool is in the Demo state, a later resource failed):
     STOP and report. The remaining resources need no exception, because the
     pool already carries both project tags. They are completed by a new
     reviewed plan and a separately approved apply with the base document; the
     window is never opened again for them.
   - Bound reached, or the run interrupted: if the pool exists in AWS but not in
     the Demo state (the process ended between the create and the state
     write), STOP. The pool is imported in a reviewed change, never created
     again.
9. The CloudTrail check, by the administrator, read only, after every window
   whatever its result. CloudTrail event history (management events) shows
   which calls the window allowed and what they changed:
   - Cognito, in `ap-northeast-1`:
     `aws cloudtrail lookup-events --region ap-northeast-1 --lookup-attributes AttributeKey=EventSource,AttributeValue=cognito-idp.amazonaws.com --start-time <T_open minus 5 minutes> --end-time <T_close plus 15 minutes>`,
     all pages.
   - IAM, which records its events in `us-east-1`:
     `aws cloudtrail lookup-events --region us-east-1 --lookup-attributes AttributeKey=EventSource,AttributeValue=iam.amazonaws.com --start-time <T_open minus 5 minutes> --end-time <T_close plus 15 minutes>`,
     all pages, kept to the events whose request names the policy.

   Expected, and nothing else:
   - IAM: one `CreatePolicyVersion` at `T_open`, one `SetDefaultPolicyVersion`
     at `T_close` and the `DeletePolicyVersion` calls that follow it, all by
     the administrator.
   - Cognito, by the Apply role: after a success, exactly one `CreateUserPool`,
     and the writes of the saved plan, each on the pool in the Demo state.
     A `TagResource`, if any, is on that pool only, with the tags of the Demo
     provider. After a failure before the pool exists, no write succeeded.
   - Cognito, by anybody else: no write. Reads such as the administrator's
     `ListUserPools` are expected.

   Event history shows an event typically within minutes of the call, with no
   guaranteed bound. The check therefore runs no sooner than 15 minutes after
   `T_close`, and it is complete only when the three IAM events and, after a
   success, the `CreateUserPool` are all visible. If one is missing, the check
   is not passed but incomplete: it runs again, read only, no sooner than
   60 minutes after `T_close`. Still incomplete then, or anything unexpected at
   any time, is a STOP: see
   [Unexpected pool, tag or call](#unexpected-pool-tag-or-call). The two times,
   the queries and the result are recorded in the issue that tracks the window,
   without the account ID.
10. Convergence: a credentialed Demo plan with the Plan role reports
    `No changes`, and the policy and the discovery read back as at the end of
    step 8.

If the process that opened the window cannot close it (it was killed, the
machine slept or the session expired), any administrator closes it from a new
session before doing anything else, including looking into the apply: the
first three bullets of step 8 (switch, wait, read back), which give the same
result however often they run. The base version is told apart by `<base digest>`, not by its version ID.
The time of that switch is `T_close`. After that, the rest of step 8, the cases
above and the CloudTrail check of step 9 apply unchanged.

#### Unexpected pool, tag or call

Found in step 5, 8 or 9: a user pool other than the Demo one, a tag the Demo
provider does not set, a pool the create document tagged into scope, or a
Cognito write outside the saved plan.

1. STOP. No further Demo apply, no new window, no retry.
2. The window is closed first, if it is not already: the first three bullets
   of step 8.
3. The administrator records what was found (pool, tags before and after,
   event names, times and principals) in the tracking issue, with the account
   ID and pool IDs masked, and reports it.
4. Recovery is the administrator's, with their own access, each action with
   its own approval and a read back before and after. The Apply role cannot
   delete a pool or remove a tag, so it is never used for this.
   - A pool the window tagged into scope: remove the tags the window added
     (`aws cognito-idp untag-resource`), never more, and read the tags back.
   - A pool created outside the Demo state: imported into the Demo state in a
     reviewed change, or deleted by the administrator after checking that
     nothing uses it. It is never created again.
   - A Cognito write by the Apply role outside the saved plan: detach
     `ECPortfolioTerraformApplyCognito` from `ECPortfolioTerraformApply` (the
     rollback below) until the cause is known.
5. Steps 9 and 10 run again after the recovery, each with a new approval.

Rollback: detach the policy and remove the Plan document. A Cognito resource
the Demo root already created then fails closed with an AccessDenied on the
next Demo plan. Removing it needs its own approved change, because the pool
keeps deletion protection.

## PAY.JP parameter permissions

The Demo root creates two SSM parameters for PAY.JP test mode, the secret key
and the webhook token (`infra/terraform/demo/payjp.tf`, `payjp_demo_stage`). This
change lets the Apply role manage exactly these two and the Plan role read their
tags. It creates no permission set, no policy and no resource. The other PAY.JP
settings need no grant: they move to the task definition before the first PAY.JP
apply.

| Permission set | Change | Where |
| --- | --- | --- |
| `ECPortfolioTerraformApply` | one statement in the existing customer managed policy `ECPortfolioTerraformApplyPhase5F2a` | a new version, created by an administrator from the document below; this root does not manage the policy |
| `ECPortfolioTerraformPlan` | two ARNs in `ReadDemoParameterTags`, in the inline policy | `policy_plan.tf` |
| `ECPortfolioAccessAdmin` | none: `CustomerManagedPolicyRead` lists the policy already | - |

The Apply inline policy has no room (10,180 of 10,240 non-whitespace
characters), and a new policy would take the last of the 20 the "Managed
policies per role" quota allows (19 are attached). `ECPortfolioTerraformApplyPhase5F2a`
holds the Apply grants of the other runtime parameters already.

### `ECPortfolioTerraformApplyPhase5F2a`

Maintained by hand; this root does not manage it. `scripts/policy-gate.sh
canonical` of this block as written (placeholder included):
`fdf02b92849baa7dc14665632001d84d646055457e09c9678692dae915f5a4fb`.
3 statements, 1,259 of the 6,144 non-whitespace characters a managed policy
allows.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ManageDemoApiLifecyclePolicy",
      "Effect": "Allow",
      "Action": [
        "ecr:GetLifecyclePolicy",
        "ecr:PutLifecyclePolicy",
        "ecr:DeleteLifecyclePolicy"
      ],
      "Resource": "arn:aws:ecr:ap-northeast-1:<ACCOUNT_ID>:repository/ec-portfolio-demo-api"
    },
    {
      "Sid": "ManagePhase5F2aRuntimeParameters",
      "Effect": "Allow",
      "Action": [
        "ssm:PutParameter",
        "ssm:GetParameter",
        "ssm:ListTagsForResource",
        "ssm:AddTagsToResource",
        "ssm:RemoveTagsFromResource"
      ],
      "Resource": [
        "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/runtime/db-host",
        "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/runtime/db-port",
        "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/runtime/db-name",
        "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/runtime/db-username",
        "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/runtime/cors-allowed-origins"
      ]
    },
    {
      "Sid": "ManagePayjpDemoParameters",
      "Effect": "Allow",
      "Action": [
        "ssm:PutParameter",
        "ssm:GetParameter",
        "ssm:AddTagsToResource",
        "ssm:ListTagsForResource"
      ],
      "Resource": [
        "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/payjp/secret-key",
        "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/payjp/webhook-token"
      ]
    }
  ]
}
```

- **Unchanged.** `ManageDemoApiLifecyclePolicy` and
  `ManagePhase5F2aRuntimeParameters` are the whole previous version. The
  canonical SHA-256 of these two alone is
  `2d14ee38270bba4f27292f17cffbdb773346e9b8c4429881c0c4eeda50465a59`.
- **Exact ARNs.** Each of the two parameters by its own ARN, no wildcard.
- **No delete.** No step up to stage `on` and back to `parameters` deletes a
  parameter. `parameters -> off` deletes both secrets and is an administrator's
  separate operation.
- **New values.** `ssm:PutParameter` also covers a new secret key or webhook
  token (see "A new secret key or webhook token" in the Demo README).
- **Not granted.** `ssm:RemoveTagsFromResource`, `ssm:DeleteParameters`,
  `ssm:GetParametersByPath` and KMS: the SecureStrings use the AWS-managed
  `alias/aws/ssm` key, as the existing ones do.

`scripts/payjp-policy.test.sh` reads the document from this file, on every pull
request: the pinned digests, the two unchanged statements, the exact ARNs, that
nothing may be deleted, the same two names in `policy_plan.tf` and in the Demo root's
plan gate, and mutants the check must reject.

### Plan read (`ReadDemoParameterTags`)

Every refresh reads the tags of a parameter once it exists
(`ssm:ListTagsForResource`). The Plan role's other reads of these names are
granted already. Rendered offline with the provider, the Plan inline policy
keeps its 47 statements and grows from 9,516 to 9,693 of the 10,240
non-whitespace characters. Every other statement renders unchanged.

### Order after merge

Before stage `parameters` of the Demo root. Each step is approved separately;
any AccessDenied or difference is a STOP, and nothing is retried.

1. Discovery: Plan carries 7 and Apply 19 customer managed policy references,
   and the baseline equals the previous one. The policy is attached to
   `ECPortfolioTerraformApply`, has fewer than five versions (with five the
   change STOPs, and none is deleted to make room), and the canonical SHA-256
   of its default version, with `<ACCOUNT_ID>` put back, is the one of the two
   unchanged statements above.
2. An administrator renders the document above from merged `main`, checks its
   canonical SHA-256 against the recorded one, fills `<ACCOUNT_ID>` and creates
   it as a new version with `--set-as-default`. The previous version is kept.
   The policy stays attached under the same name, so no permission set
   reference changes.
3. Read back: the new version is the default with the recorded SHA-256, and the
   previous one is still present with its own. Discovery: 19 / 7 again, and the
   export differs only in this policy's row.
4. Policy simulation (`aws iam simulate-principal-policy`, read only, by the
   administrator), so that no parameter is needed: the four actions of
   `ManagePayjpDemoParameters` on the two ARNs are `allowed`;
   `ssm:DeleteParameter` on `payjp/secret-key`, `payjp/webhook-token` and
   `app/auth-jwt-secret` is `implicitDeny`.
5. This root: a plan that changes only
   `aws_ssoadmin_permission_set_inline_policy.plan` (0 / 1 / 0). Then apply,
   convergence and a discovery.

### Rollback

- **Before stage `parameters`.** The administrator makes the previous version
  the default again (`iam:SetDefaultPolicyVersion`) and deletes nothing; the
  Plan read is reverted by a pull request.
- **After it.** Not first: without these grants the refresh of every Demo plan
  stops with an AccessDenied. The Demo root goes back to stage `off`, which an
  administrator does, and converges; then the grants go.

## Standby bundle, API storage and API release permissions

> **Applied on 2026-12-25.** At 08:55 JST an administrator created the three new
> versions of the session below; their digests are the ones in this section, and the
> policy simulation gave the expected decisions. This root's apply followed at 09:49
> (0 added / 1 changed / 0 destroyed), and the plan after it reported `No changes`.
> The documents of the two policies further above are still the versions before it:
> what is live is each of them with the statements below, which is what
> `scripts/standby-storage-policy.test.sh render` prints.

The Demo root created three groups of resources on 2026-12-25, each with its own
pull request (the applies of #241, #244 and #245 finished at 11:04:23, 11:34:29
and 13:38:56 JST):

- what releases the API without Terraform: the `api-release` workflow and its
  role, the GitHub role that only publishes images, and a task definition family
  of its own for the template of the API task (`api_release.tf`);

- one parameter, `runtime/origin-bundle`, which names the approved runtime bundle
  for the On-Demand standby (#187);
- what the API itself calls on AWS: the cart table (#230), the receipt bucket
  (#229) and the role both hosts give the API.

This change lets the Apply role create and change exactly these, and the Plan role
read them. It comes first and alone, because it changes no Demo plan and one
administrator session can then cover all three. It creates no permission set and no
policy, and this root's Terraform does not change.

| Permission set | Change |
| --- | --- |
| `ECPortfolioTerraformApply` | ten statements more in `ECPortfolioTerraformApplyEcsApplication` |
| `ECPortfolioTerraformPlan` | eight statements more in `ECPortfolioTerraformPlanRuntimeOrchestration` |
| `ECPortfolioAccessAdmin` | none: `CustomerManagedPolicyRead` lists both already |

Neither inline policy has room (Apply 10,180 and Plan 9,693 of 10,240
non-whitespace characters), and Apply has 19 of the 20 managed policies the quota
allows. Both changes go through one new version each.

### Standby and storage: Apply statements

Added to the end of `ECPortfolioTerraformApplyEcsApplication`, whose statements
stay as they are.

```json
[
  {
    "Sid": "ManageExactCartTable",
    "Effect": "Allow",
    "Action": [
      "dynamodb:CreateTable",
      "dynamodb:DescribeTable",
      "dynamodb:UpdateTable",
      "dynamodb:DescribeTimeToLive",
      "dynamodb:UpdateTimeToLive",
      "dynamodb:DescribeContinuousBackups",
      "dynamodb:TagResource",
      "dynamodb:UntagResource",
      "dynamodb:ListTagsOfResource"
    ],
    "Resource": "arn:aws:dynamodb:ap-northeast-1:<ACCOUNT_ID>:table/ec-portfolio-demo-cart"
  },
  {
    "Sid": "ManageExactReceiptBucket",
    "Effect": "Allow",
    "Action": [
      "s3:CreateBucket",
      "s3:TagResource",
      "s3:PutBucketTagging",
      "s3:PutBucketPolicy",
      "s3:PutEncryptionConfiguration",
      "s3:PutLifecycleConfiguration",
      "s3:PutBucketPublicAccessBlock",
      "s3:PutBucketOwnershipControls",
      "s3:GetAccelerateConfiguration",
      "s3:GetBucketAcl",
      "s3:GetBucketCORS",
      "s3:GetBucketLogging",
      "s3:GetBucketObjectLockConfiguration",
      "s3:GetBucketOwnershipControls",
      "s3:GetBucketPolicy",
      "s3:GetBucketPublicAccessBlock",
      "s3:GetBucketRequestPayment",
      "s3:GetBucketTagging",
      "s3:GetBucketVersioning",
      "s3:GetBucketWebsite",
      "s3:GetEncryptionConfiguration",
      "s3:GetLifecycleConfiguration",
      "s3:GetReplicationConfiguration",
      "s3:ListBucket"
    ],
    "Resource": "arn:aws:s3:::ec-portfolio-demo-receipts-e404b47e"
  },
  {
    "Sid": "ManageExactApiTaskRole",
    "Effect": "Allow",
    "Action": [
      "iam:CreateRole",
      "iam:GetRole",
      "iam:UpdateRoleDescription",
      "iam:UpdateAssumeRolePolicy",
      "iam:TagRole",
      "iam:UntagRole",
      "iam:ListRolePolicies",
      "iam:ListAttachedRolePolicies",
      "iam:PutRolePolicy",
      "iam:GetRolePolicy"
    ],
    "Resource": "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-api-task"
  },
  {
    "Sid": "PassApiTaskRoleToEcsTasks",
    "Effect": "Allow",
    "Action": [
      "iam:PassRole"
    ],
    "Resource": "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-api-task",
    "Condition": {
      "StringEquals": {
        "iam:PassedToService": "ecs-tasks.amazonaws.com"
      }
    }
  },
  {
    "Sid": "ManageStandbyRuntimeParameters",
    "Effect": "Allow",
    "Action": [
      "ssm:PutParameter",
      "ssm:GetParameter",
      "ssm:AddTagsToResource",
      "ssm:ListTagsForResource"
    ],
    "Resource": "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/runtime/origin-bundle"
  },
  {
    "Sid": "ManageExactApiReleaseWorkflow",
    "Effect": "Allow",
    "Action": [
      "states:CreateStateMachine",
      "states:DescribeStateMachine",
      "states:UpdateStateMachine",
      "states:ListStateMachineVersions",
      "states:TagResource",
      "states:UntagResource",
      "states:ListTagsForResource"
    ],
    "Resource": "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-api-release"
  },
  {
    "Sid": "ManageExactApiReleaseRoles",
    "Effect": "Allow",
    "Action": [
      "iam:CreateRole",
      "iam:GetRole",
      "iam:UpdateRoleDescription",
      "iam:UpdateAssumeRolePolicy",
      "iam:TagRole",
      "iam:UntagRole",
      "iam:ListRolePolicies",
      "iam:ListAttachedRolePolicies",
      "iam:PutRolePolicy",
      "iam:GetRolePolicy"
    ],
    "Resource": [
      "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-runtime-api-release",
      "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-github-api-publish"
    ]
  },
  {
    "Sid": "PassApiReleaseRoleToStepFunctions",
    "Effect": "Allow",
    "Action": [
      "iam:PassRole"
    ],
    "Resource": "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-runtime-api-release",
    "Condition": {
      "StringEquals": {
        "iam:PassedToService": "states.amazonaws.com"
      }
    }
  },
  {
    "Sid": "ManageApiTemplateTaskDefinitionFamily",
    "Effect": "Allow",
    "Action": [
      "ecs:RegisterTaskDefinition",
      "ecs:TagResource",
      "ecs:UntagResource"
    ],
    "Resource": "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:task-definition/ec-portfolio-demo-api-template:*"
  },
  {
    "Sid": "DenyApiReleaseRedrive",
    "Effect": "Deny",
    "Action": "states:RedriveExecution",
    "Resource": "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-api-release:*"
  }
]
```

- **No delete.** Not the table (members' carts), the bucket, the role or a
  parameter. Turning a feature off changes one value and deletes nothing. A
  resource Terraform left tainted, after a create that failed half-way, is
  removed by an administrator.
- **No item, no object.** The Apply role reads and writes no cart and no receipt.
- **`iam:PassRole`.** Only the API's role, only to ECS tasks. The On-Demand host
  takes the same role through its trust policy, which passes nothing. The role of
  `api-release` goes to Step Functions alone.
- **No release.** The Apply role creates the workflow and cannot start it: only
  the GitHub release role of the Demo root can. Redrive is denied, as for the
  other workflows: a redrive resumes a run at the state that failed, past its
  checks.
- **Granted already.** `states:ValidateStateMachineDefinition`,
  `ecs:DescribeTaskDefinition` and `ecs:DeregisterTaskDefinition`, which have no
  resource level; the update of `origin-guard` and of the failure rule; and
  `iam:PassRole` of the task execution role. `iam:PutRolePolicy` on
  `ec-portfolio-demo-github-backend-deploy` is in
  `ECPortfolioTerraformApplyPhase5F1`, whose document is not in this file: an
  apply of 2026-12-07 used it, and step 4 below reads it again.
- **Kept.** The task definition family `ec-portfolio-demo-api`. Terraform stops
  registering revisions of it with the same apply; a later change removes the
  grant.

### Standby and storage: Plan statements

Added to `ECPortfolioTerraformPlanRuntimeOrchestration`, before its last
statement, the redrive denial. Every refresh makes these reads once the resources
exist.

```json
[
  {
    "Sid": "ReadExactCartTable",
    "Effect": "Allow",
    "Action": [
      "dynamodb:DescribeTable",
      "dynamodb:DescribeContinuousBackups",
      "dynamodb:DescribeTimeToLive",
      "dynamodb:ListTagsOfResource"
    ],
    "Resource": "arn:aws:dynamodb:ap-northeast-1:<ACCOUNT_ID>:table/ec-portfolio-demo-cart"
  },
  {
    "Sid": "ReadExactReceiptBucket",
    "Effect": "Allow",
    "Action": [
      "s3:GetAccelerateConfiguration",
      "s3:GetBucketAcl",
      "s3:GetBucketCORS",
      "s3:GetBucketLogging",
      "s3:GetBucketObjectLockConfiguration",
      "s3:GetBucketOwnershipControls",
      "s3:GetBucketPolicy",
      "s3:GetBucketPublicAccessBlock",
      "s3:GetBucketRequestPayment",
      "s3:GetBucketTagging",
      "s3:GetBucketVersioning",
      "s3:GetBucketWebsite",
      "s3:GetEncryptionConfiguration",
      "s3:GetLifecycleConfiguration",
      "s3:GetReplicationConfiguration",
      "s3:ListBucket"
    ],
    "Resource": "arn:aws:s3:::ec-portfolio-demo-receipts-e404b47e"
  },
  {
    "Sid": "ReadExactApiTaskRolePolicies",
    "Effect": "Allow",
    "Action": [
      "iam:ListRolePolicies",
      "iam:ListAttachedRolePolicies"
    ],
    "Resource": "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-api-task"
  },
  {
    "Sid": "ReadStandbyRuntimeParameterTags",
    "Effect": "Allow",
    "Action": [
      "ssm:ListTagsForResource"
    ],
    "Resource": "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/runtime/origin-bundle"
  },
  {
    "Sid": "ReadExactApiReleaseWorkflow",
    "Effect": "Allow",
    "Action": [
      "states:DescribeStateMachine",
      "states:ListStateMachineVersions",
      "states:ListTagsForResource",
      "states:ListExecutions"
    ],
    "Resource": "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-api-release"
  },
  {
    "Sid": "ReadExactApiReleaseExecutions",
    "Effect": "Allow",
    "Action": [
      "states:DescribeExecution",
      "states:GetExecutionHistory"
    ],
    "Resource": "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-api-release:*"
  },
  {
    "Sid": "ReadExactApiReleaseRolePolicies",
    "Effect": "Allow",
    "Action": [
      "iam:ListRolePolicies",
      "iam:ListAttachedRolePolicies"
    ],
    "Resource": [
      "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-runtime-api-release",
      "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-github-api-publish"
    ]
  },
  {
    "Sid": "DenyApiReleaseRedrive",
    "Effect": "Deny",
    "Action": "states:RedriveExecution",
    "Resource": "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-api-release:*"
  }
]
```

- **Granted already.** The value of the parameter (`parameter/ec-portfolio/demo/*`),
  `iam:GetRole`, `iam:GetRolePolicy`, `ecs:DescribeTaskDefinition` and
  `states:ValidateStateMachineDefinition`.
- **Executions of `api-release`.** Read to see what a release did. Its input is
  two image SHAs and a flag; its history has the task definition, where a secret
  is the name of a parameter.
- **Not granted.** `dynamodb:GetItem`, `Query` and `Scan` on the carts, and
  `s3:GetObject`. `s3:ListBucket`, which the provider needs for `HeadBucket`, does
  list the names of the receipts.

### Standby and storage: digests

`scripts/standby-storage-policy.test.sh render <apply|plan>` prints the whole new
document from this file, placeholder included.

| Policy | New version, canonical SHA-256 | Version it replaces |
| --- | --- | --- |
| `ECPortfolioTerraformApplyEcsApplication` | `3d33b947be803cff4a91f183437db10625957ce01a690bcb44835dca18417a6e` | `b2089da66621d1693e6a4ea7b53d4fb2181e98f1ab15abc5811ee432edc056ce` |
| `ECPortfolioTerraformPlanRuntimeOrchestration` | `223b902fd1fa6a309a9b97c9fea6bfbf8c3f0447b278d4e9b34735058f126b86` | `ecfe0636ed2f142841321d75d011bc47568a2e77302e7c55d7864335f0ec5be0` |

The new Plan version also brought the read of #125
(`states:DescribeStateMachineForExecution`), which the document above already had
and IAM did not. It is live since 2026-12-25 and was checked on 2026-12-27
([execution definition read](#adding-the-execution-definition-read-to-the-plan-policy)).

The same test pins both digests, checks the exact actions and ARNs, and rejects a
set of mutants. From the pull request that adds the resources on, it also compares
the names with the Demo root.

### One administrator session

It covers this section (#187, #229, #230 and the API release), the
[PAY.JP parameters](#payjp-parameter-permissions) (#216) and the
[execution definition read](#adding-the-execution-definition-read-to-the-plan-policy)
(#125). Nothing on the Demo changes and no host has to run, so it can be done on
any day; not while a Demo plan or apply is running.

| Policy | Version it may replace | New version | For |
| --- | --- | --- | --- |
| `ECPortfolioTerraformApplyPhase5F2a` | `2d14ee38…` | `fdf02b92…` | #216 |
| `ECPortfolioTerraformApplyEcsApplication` | `b2089da6…` | `3d33b947…` | #187, #229, #230, API release |
| `ECPortfolioTerraformPlanRuntimeOrchestration` | `0cddfdab…`, or `ecfe0636…` if #125 was applied alone | `223b902f…` | #125, #187, #229, #230, API release |

Each step is approved separately; any AccessDenied or difference is a STOP, and
nothing is retried.

1. Discovery: Plan carries 7 and Apply 19 customer managed policy references, and
   the baseline equals the previous one. Each of the three policies is attached to
   one role and has fewer than five versions (with five the change STOPs, and none
   is deleted to make room). The canonical SHA-256 of its default version, with
   `<ACCOUNT_ID>` put back, is one it may replace.
2. An administrator renders the three documents from merged `main`, checks the
   digests, fills `<ACCOUNT_ID>` and creates each as a new version with
   `--set-as-default`. All three are checked before the first is created. The
   previous versions are kept, and no reference changes. After a failure the
   versions already created stay: each only adds grants nothing uses yet.
3. Read back: each new version is the default with its digest, and the version it
   replaced is still there. Discovery: 19 / 7 again, and the export differs only
   in these three rows.
4. Policy simulation (`aws iam simulate-principal-policy`, read only, by the
   administrator), so that no resource is needed. `allowed`: the actions above on
   their ARNs, and those of the PAY.JP section on theirs. `implicitDeny`:
   `ssm:DeleteParameter` on `runtime/origin-bundle` and `payjp/secret-key`,
   `ssm:PutParameter` on `runtime/not-listed`, `dynamodb:DeleteTable`,
   `s3:DeleteBucket` and `iam:DeleteRole` on the three new resources,
   `iam:PassRole` of the API's role to `ec2.amazonaws.com`,
   `states:StartExecution` and `states:DeleteStateMachine` on `api-release`, and
   `iam:PassRole` of its role to `ec2.amazonaws.com`. `explicitDeny`:
   `states:RedriveExecution` on an execution of `api-release`. Also `allowed`
   before the Demo apply: `iam:PutRolePolicy` and `iam:GetRolePolicy` on
   `ec-portfolio-demo-github-backend-deploy` for the Apply role; anything else is
   a STOP, because the apply adds one policy there.
5. This root: the plan of the PAY.JP section, which changes only
   `aws_ssoadmin_permission_set_inline_policy.plan` (0 / 1 / 0), its apply and the
   convergence. The simulation of its two ARNs for the Plan role comes after it.

### Standby and storage: rollback

- **Before the Demo applies.** The administrator makes the previous version of a
  policy the default again (`iam:SetDefaultPolicyVersion`) and deletes nothing.
  For the Plan policy that is the one with the statement of #125, if it exists.
- **After one of them.** Not at all while the resources are in the Demo root:
  without these grants the refresh of every Demo plan stops with an AccessDenied.
