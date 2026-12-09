# Deferred Demo resources

Terraform reads only the `*.tf` files of the Demo root itself. This directory is
not a module and no `module` block refers to it, so nothing here is in a plan or
an apply.

## Cognito user pool (`cognito.tf`, `cognito-outputs.tf`)

The seven Cognito resources of
[#132](https://github.com/nagi4757/ec-portfolio/pull/132) were merged as code
only and were never applied. Every plan of the Demo root from main would
therefore create the user pool, which is on hold. The runtime fix of
[#138](https://github.com/nagi4757/ec-portfolio/issues/138) has to be applied
first, with a plan that changes only the two state machines, and `-target` is
not used. Both files are therefore kept here until that apply has converged.

- `cognito.tf` is the file from the Demo root, byte for byte (SHA-256
  `f4431ebf657b5b86ad9323c50bad3dfdd624c452feef7df4b312700bb1ca4669`).
- `cognito-outputs.tf` holds the four outputs that were at the end of
  `outputs.tf`, byte for byte: `cognito_user_pool_id`, `cognito_issuer`,
  `cognito_managed_login_url` and `cognito_app_client_ids`.
- The addresses do not change. When the files are back in the root, the plan
  shows the same seven creates as before: `aws_cognito_user_pool.demo`,
  `aws_cognito_user_pool_domain.demo`, `aws_cognito_user_pool_client.app["store"]`
  and `["admin"]`, `aws_cognito_managed_login_branding.app["store"]` and
  `["admin"]`, and `aws_cognito_user_group.admin`.
- `scripts/cognito.test.py` checks the file here, unchanged. It also checks
  that nothing Cognito is left in the root while the files are here.
- ADR-002 and the IAM design in `infra/terraform/access` do not change.

No Cognito resource exists in the Demo state, so moving the files out changes
nothing in AWS. The Demo root has not been applied since #132 was merged, and
the Apply role has no `CreateUserPool` grant: `ECPortfolioTerraformApplyCognito`
is not attached.

### Restoring

After the #138 apply and its `No changes` convergence plan, revert the commit
that moved the files here (`git revert <merge commit>`). That moves both files
back, `cognito.tf` as it was and the four outputs to the end of `outputs.tf`,
and restores the test and the documentation. The Cognito apply then follows
its own approved order ("Order after merge" in
[infra/terraform/access/README.md](../../access/README.md)).
