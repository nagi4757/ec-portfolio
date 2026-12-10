#!/usr/bin/env python3
"""The Demo Cognito resources (cognito.tf) against the permissions and the design they depend on.
Offline and pure: no AWS, no Terraform, no provider, no state.

cognito.tf and its four outputs are kept in deferred/ until the runtime fix of #138 is applied
(deferred/README.md). The checks read the file there, and also require that nothing Cognito is left in
the Demo root meanwhile, so no plan of the root creates the pool.

    python3 -I -B cognito.test.py    # the real source, then broken variants of it that must fail

What the checks hold, and why:
  - Only the resource types the Apply role may create and update ("Cognito user pool permissions" in
    infra/terraform/access/README.md), nowhere else in the Demo root, each with prevent_destroy because
    the role has no delete permission. No Cognito user, membership or data source in Terraform.
  - The pool: Essentials tier, deletion protection, MFA required with TOTP as the only factor, the
    password as the only first factor, Cognito's own email sender, no Lambda trigger, and tag keys within
    the role's aws:TagKeys condition.
  - The clients: public (no secret), authorization code only, openid/email scopes, Cognito users only,
    token revocation and refresh token rotation, and callback and sign-out URLs that are exact HTTPS URLs
    on the client's own custom domain.
  - The SDK flows: listed explicitly (left out, Cognito turns on ALLOW_REFRESH_TOKEN_AUTH and the provider
    keeps it), ALLOW_USER_AUTH only, and never ALLOW_REFRESH_TOKEN_AUTH while rotation is on: Cognito
    requires that flow off for rotation. Head f9f558b listed exactly that flow with rotation on.
  - Token lifetimes per client: Store at most 60 / 60 / 480 minutes, Admin at most 30 / 30 / 60, each
    refresh lifetime longer than the access and ID lifetimes.
A broken variant is the real source with one exact text edit (at each place the text occurs); each one
must fail, and with the problem it was written for.
"""
import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
DEMO = Path(__file__).resolve().parent.parent
SOURCE = DEMO / "deferred" / "cognito.tf"
DEFERRED_OUTPUTS = DEMO / "deferred" / "cognito-outputs.tf"
OUTPUT_NAMES = ["cognito_user_pool_id", "cognito_issuer", "cognito_managed_login_url", "cognito_app_client_ids"]

ALLOWED_TYPES = {"aws_cognito_user_pool", "aws_cognito_user_pool_domain", "aws_cognito_user_pool_client",
                 "aws_cognito_managed_login_branding", "aws_cognito_user_group"}
ALLOWED_TAG_KEYS = {"Project", "Environment", "Owner", "Name"}
CLIENTS = {"store", "admin"}
# Upper bounds per client, in minutes: access, ID, refresh (ADR-002).
TOKEN_LIMITS = {"store": (60, 60, 480), "admin": (30, 30, 60)}


def blocks(text, header=r'(resource|data|locals|lifecycle|precondition|[a-z_]+)(\s+"[^"]*")*'):
    """Top-level blocks of an HCL text: (label line, body). Strings, interpolations and comments are
    skipped while matching braces, so a brace inside "${...}" or a comment never closes a block."""
    found, depth, i, start, label = [], 0, 0, None, None
    stack = []  # "string" or ["interp", depth]
    while i < len(text):
        c = text[i]
        if stack and stack[-1] == "string":
            if c == "\\":
                i += 2
                continue
            if text.startswith("${", i):
                stack.append(["interp", 0])
                i += 2
                continue
            if c == '"':
                stack.pop()
        elif stack:
            interp = stack[-1]
            if c == '"':
                stack.append("string")
            elif c == "{":
                interp[1] += 1
            elif c == "}":
                if interp[1] == 0:
                    stack.pop()
                else:
                    interp[1] -= 1
        elif c == "#" or text.startswith("//", i):
            i = text.find("\n", i)
            if i < 0:
                break
            continue
        elif c == '"':
            stack.append("string")
        elif c == "{":
            if depth == 0:
                line_start = text.rfind("\n", 0, i) + 1
                label, start = text[line_start:i].strip(), i + 1
            depth += 1
        elif c == "}":
            depth -= 1
            if depth < 0:
                raise ValueError("unbalanced braces")
            if depth == 0:
                found.append((label, text[start:i]))
        i += 1
    if depth or stack:
        raise ValueError("unterminated block or string")
    return [(label, body) for label, body in found if re.fullmatch(header, label)]


def nested(body, name):
    """The bodies of the blocks called name directly inside body."""
    return [inner for label, inner in blocks(body) if label == name]


def attribute(body, name):
    """The expression of a top-level attribute of body, or None. Nested blocks are not searched."""
    flat = body
    for label, inner in blocks(body):
        flat = flat.replace(inner, "")
    match = re.search(r"(?m)^\s*%s\s*=\s*(.+?)\s*$" % re.escape(name), flat)
    return match.group(1) if match else None


def strings(expression):
    return re.findall(r'"([^"]*)"', expression or "")


def resources(text):
    out = {}
    for label, body in blocks(text):
        match = re.fullmatch(r'resource\s+"([^"]+)"\s+"([^"]+)"', label)
        if match:
            out[match.groups()] = body
    return out


def check(source, other_sources, common_tags):
    """Every problem found in the Cognito source, as messages; none for a conforming source."""
    problems = []
    found = resources(source)
    types = {kind for kind, _ in found}
    for kind in sorted(types - ALLOWED_TYPES):
        problems.append("resource type not granted to the Apply role: %s" % kind)
    for kind in sorted(ALLOWED_TYPES - types):
        problems.append("expected resource type missing: %s" % kind)
    if re.search(r'(?m)^data\s+"aws_cognito', source):
        problems.append("Cognito data source in cognito.tf")
    for name, text in other_sources.items():
        if re.search(r'(?m)^(resource|data)\s+"aws_cognito', text):
            problems.append("Cognito resource outside cognito.tf: %s" % name)

    for (kind, name), body in found.items():
        lifecycle = nested(body, "lifecycle")
        if len(lifecycle) != 1 or attribute(lifecycle[0], "prevent_destroy") != "true":
            problems.append("%s.%s: lifecycle.prevent_destroy = true missing" % (kind, name))

    if set(common_tags) - ALLOWED_TAG_KEYS or common_tags.get("Project") != "ec-portfolio" or \
            common_tags.get("Environment") != "demo":
        problems.append("default tags do not match the Apply role's tag conditions: %s" % common_tags)

    pools = [body for (kind, _), body in found.items() if kind == "aws_cognito_user_pool"]
    if len(pools) != 1:
        problems.append("expected exactly one user pool, found %d" % len(pools))
    for pool in pools[:1]:
        expect = {"user_pool_tier": '"ESSENTIALS"', "deletion_protection": '"ACTIVE"'}
        for key, value in expect.items():
            if attribute(pool, key) != value:
                problems.append("user pool: %s must be %s" % (key, value))
        if attribute(pool, "mfa_configuration") != '"ON"':
            problems.append("user pool: MFA must be required (mfa_configuration = \"ON\")")
        policy = nested(pool, "sign_in_policy")
        if len(policy) != 1 or strings(attribute(policy[0], "allowed_first_auth_factors")) != ["PASSWORD"]:
            problems.append("user pool: the password must be the only first sign-in factor")
        totp = nested(pool, "software_token_mfa_configuration")
        if len(totp) != 1 or attribute(totp[0], "enabled") != "true":
            problems.append("user pool: TOTP MFA must be enabled")
        for block in ("sms_configuration", "email_mfa_configuration", "lambda_config", "user_pool_add_ons",
                      "schema", "web_authn_configuration"):
            if nested(pool, block):
                problems.append("user pool: %s is not part of the design or not granted" % block)
        email = nested(pool, "email_configuration")
        if len(email) != 1 or attribute(email[0], "email_sending_account") != '"COGNITO_DEFAULT"' or \
                attribute(email[0], "source_arn") is not None:
            problems.append("user pool: email must use COGNITO_DEFAULT (SES is not granted)")
        update = nested(pool, "user_attribute_update_settings")
        if len(update) != 1 or "email" not in strings(attribute(update[0], "attributes_require_verification_before_update")):
            problems.append("user pool: a changed email must be verified before it takes effect")
        if strings(attribute(pool, "username_attributes")) != ["email"]:
            problems.append("user pool: email must be the sign-in name")
        admin_create = nested(pool, "admin_create_user_config")
        if len(admin_create) != 1 or attribute(admin_create[0], "allow_admin_create_user_only") is None:
            problems.append("user pool: admin_create_user_config.allow_admin_create_user_only missing")
        tag_body = re.search(r"(?s)\n  tags = \{(.*?)\n  \}", pool)
        tag_keys = set(re.findall(r"(?m)^\s*([A-Za-z]+)\s*=", tag_body.group(1))) if tag_body else set()
        if tag_keys - ALLOWED_TAG_KEYS:
            problems.append("user pool: tag keys outside the Apply role's aws:TagKeys: %s" % sorted(tag_keys - ALLOWED_TAG_KEYS))

    clients = [(name, body) for (kind, name), body in found.items() if kind == "aws_cognito_user_pool_client"]
    for name, client in clients:
        where = "client %s" % name
        if attribute(client, "for_each") != "local.cognito_app_clients":
            problems.append("%s: must be one client per entry of local.cognito_app_clients" % where)
        expect = {"generate_secret": "false", "allowed_oauth_flows_user_pool_client": "true",
                  "enable_token_revocation": "true", "prevent_user_existence_errors": '"ENABLED"'}
        for key, value in expect.items():
            if attribute(client, key) != value:
                problems.append("%s: %s must be %s" % (where, key, value))
        if strings(attribute(client, "allowed_oauth_flows")) != ["code"]:
            problems.append("%s: authorization code is the only allowed flow" % where)
        scopes = set(strings(attribute(client, "allowed_oauth_scopes")))
        if "openid" not in scopes or scopes - {"openid", "email"}:
            problems.append("%s: scopes must be openid and email only, got %s" % (where, sorted(scopes)))
        if strings(attribute(client, "supported_identity_providers")) != ["COGNITO"]:
            problems.append("%s: only Cognito users may sign in" % where)
        rotation = nested(client, "refresh_token_rotation")
        rotating = len(rotation) == 1 and attribute(rotation[0], "feature") == '"ENABLED"'
        if not rotating:
            problems.append("%s: refresh token rotation must be enabled" % where)
        listed = attribute(client, "explicit_auth_flows")
        flows = set(strings(listed))
        if listed is None or not flows:
            problems.append("%s: explicit_auth_flows must be listed; left out, Cognito turns on "
                            "ALLOW_REFRESH_TOKEN_AUTH and the provider keeps it" % where)
        if rotating and "ALLOW_REFRESH_TOKEN_AUTH" in flows:
            problems.append("%s: ALLOW_REFRESH_TOKEN_AUTH is incompatible with refresh token rotation" % where)
        if flows and flows != {"ALLOW_USER_AUTH"}:
            problems.append("%s: ALLOW_USER_AUTH must be the only SDK flow, got %s" % (where, sorted(flows)))
        for key in ("access_token", "id_token", "refresh_token"):
            if attribute(client, "%s_validity" % key) != "each.value.%s_minutes" % key:
                problems.append("%s: %s_validity must come from local.cognito_app_clients" % (where, key))
        if attribute(client, "callback_urls") != "[each.value.callback_url]" or \
                attribute(client, "logout_urls") != "[each.value.logout_url]":
            problems.append("%s: callback and sign-out URLs must come from local.cognito_app_clients" % where)
        units = nested(client, "token_validity_units")
        if len(units) != 1 or any(attribute(units[0], key) != '"minutes"'
                                  for key in ("access_token", "id_token", "refresh_token")):
            problems.append("%s: token validity units must all be minutes" % where)
        lifecycle = nested(client, "lifecycle")
        if not lifecycle or len(nested(lifecycle[0], "precondition")) != 1:
            problems.append("%s: the URL precondition is missing" % where)

    local_bodies = [body for label, body in blocks(source) if label == "locals"]
    apps = None
    for body in local_bodies:
        match = re.search(r"(?s)\n  cognito_app_clients = \{\n(.*?)\n  \}\n", body)
        if match:
            apps = {name: entry for name, entry in re.findall(r"(?s)    (\w+) = \{\n(.*?)\n    \}", match.group(1))}
    if apps is None:
        problems.append("local.cognito_app_clients not found")
        apps = {}
    if set(apps) != CLIENTS:
        problems.append("app clients must be exactly %s, got %s" % (sorted(CLIENTS), sorted(apps)))
    for name, entry in apps.items():
        for key, path in (("callback_url", "/auth/callback"), ("logout_url", "/")):
            value = re.search(r'(?m)^\s*%s\s*=\s*"([^"]*)"' % key, entry)
            expected = "https://${local.custom_domain_hostnames.%s}%s" % (name, path)
            if not value or value.group(1) != expected:
                problems.append("client %s: %s must be %s" % (name, key, expected))
        minutes = {}
        for key in ("access_token_minutes", "id_token_minutes", "refresh_token_minutes"):
            value = re.search(r"(?m)^\s*%s\s*=\s*(\d+)\s*$" % key, entry)
            minutes[key] = int(value.group(1)) if value else None
        if None in minutes.values():
            problems.append("client %s: access, ID and refresh token lifetimes must be literal minutes" % name)
            continue
        access, id_token, refresh = (minutes[key] for key in ("access_token_minutes", "id_token_minutes",
                                                              "refresh_token_minutes"))
        limits = TOKEN_LIMITS.get(name)
        if limits and not (5 <= access <= limits[0] and 5 <= id_token <= limits[1] and 60 <= refresh <= limits[2]):
            problems.append("client %s: token lifetimes %d / %d / %d exceed %d / %d / %d minutes"
                            % ((name, access, id_token, refresh) + limits))
        if refresh <= max(access, id_token):
            problems.append("client %s: the refresh token must outlive the access and ID tokens" % name)
    code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("#"))
    if re.search(r"localhost|127\.0\.0\.1|http://|\*\.", code):
        problems.append("a local, plain HTTP or wildcard URL in cognito.tf")

    domains = [body for (kind, _), body in found.items() if kind == "aws_cognito_user_pool_domain"]
    for domain in domains:
        if attribute(domain, "managed_login_version") != "2":
            problems.append("domain: managed login (version 2) expected")
        if attribute(domain, "certificate_arn") is not None:
            problems.append("domain: a custom domain is not part of the design or the grants")
    groups = [body for (kind, _), body in found.items() if kind == "aws_cognito_user_group"]
    if len(groups) != 1 or attribute(groups[0], "name") != '"admin"' or attribute(groups[0], "role_arn") is not None:
        problems.append("exactly one group, admin, with no IAM role")
    return problems


def real_inputs():
    source = SOURCE.read_text()
    # Every .tf file of the root: a cognito.tf there besides the deferred one is a Cognito resource outside it.
    others = {path.name: path.read_text() for path in DEMO.glob("*.tf") if path != SOURCE}
    locals_text = others["locals.tf"]
    common = re.search(r"(?s)\n  common_tags = \{\n(.*?)\n  \}", locals_text).group(1)
    tags = {key: value.strip('"') for key, value in re.findall(r"(?m)^\s*(\w+)\s*=\s*(\S+)\s*$", common)}
    return source, others, tags


# One exact text edit each, applied to the real source: (old, new, occurrences, the problem it must raise).
FLOWS = 'explicit_auth_flows           = ["ALLOW_USER_AUTH"]'
STORE_URLS = ('      callback_url          = "https://${local.custom_domain_hostnames.store}/auth/callback"\n'
              '      logout_url            = "https://${local.custom_domain_hostnames.store}/"\n')
BROKEN = {
    # The compatibility defect of head f9f558b, and the ways back to it.
    "f9f558b: refresh flow with rotation": (FLOWS, 'explicit_auth_flows           = ["ALLOW_REFRESH_TOKEN_AUTH"]', 1, "incompatible with refresh token rotation"),
    "refresh flow added": (FLOWS, 'explicit_auth_flows           = ["ALLOW_REFRESH_TOKEN_AUTH", "ALLOW_USER_AUTH"]', 1, "incompatible with refresh token rotation"),
    "flows left to the default": ("  " + FLOWS + "\n", "", 1, "left out, Cognito turns on ALLOW_REFRESH_TOKEN_AUTH"),
    "empty flow list": (FLOWS, "explicit_auth_flows           = []", 1, "left out, Cognito turns on ALLOW_REFRESH_TOKEN_AUTH"),
    "SRP flow": (FLOWS, 'explicit_auth_flows           = ["ALLOW_USER_AUTH", "ALLOW_USER_SRP_AUTH"]', 1, "must be the only SDK flow"),
    "password flow": (FLOWS, 'explicit_auth_flows           = ["ALLOW_USER_AUTH", "ALLOW_USER_PASSWORD_AUTH"]', 1, "must be the only SDK flow"),
    "custom auth flow": (FLOWS, 'explicit_auth_flows           = ["ALLOW_CUSTOM_AUTH", "ALLOW_USER_AUTH"]', 1, "must be the only SDK flow"),
    "rotation off": ('feature                    = "ENABLED"', 'feature                    = "DISABLED"', 1, "rotation must be enabled"),
    # The pool.
    "prevent_destroy off": ("prevent_destroy = true", "prevent_destroy = false", 5, "prevent_destroy = true missing"),
    "deletion protection off": ('deletion_protection = "ACTIVE"', 'deletion_protection = "INACTIVE"', 1, "deletion_protection must be"),
    "Lite tier": ('user_pool_tier      = "ESSENTIALS"', 'user_pool_tier      = "LITE"', 1, "user_pool_tier must be"),
    "MFA optional": ('mfa_configuration = "ON"', 'mfa_configuration = "OPTIONAL"', 1, "MFA must be required"),
    "MFA off": ('mfa_configuration = "ON"', 'mfa_configuration = "OFF"', 1, "MFA must be required"),
    "TOTP off": ("software_token_mfa_configuration {\n    enabled = true", "software_token_mfa_configuration {\n    enabled = false", 1, "TOTP MFA must be enabled"),
    "email OTP first factor": ('allowed_first_auth_factors = ["PASSWORD"]', 'allowed_first_auth_factors = ["EMAIL_OTP", "PASSWORD"]', 1, "the only first sign-in factor"),
    "passkey first factor": ('allowed_first_auth_factors = ["PASSWORD"]', 'allowed_first_auth_factors = ["PASSWORD", "WEB_AUTHN"]', 1, "the only first sign-in factor"),
    "no sign-in policy": ("  sign_in_policy {\n", "  sign_in_policy_removed {\n", 1, "the only first sign-in factor"),
    "SES sender": ('email_sending_account = "COGNITO_DEFAULT"', 'email_sending_account = "DEVELOPER"', 1, "COGNITO_DEFAULT"),
    "unverified email change": ('attributes_require_verification_before_update = ["email"]', "attributes_require_verification_before_update = []", 1, "must be verified before"),
    "extra tag key": ("Name = local.cognito_user_pool_name", "Name = local.cognito_user_pool_name\n    Team = \"x\"", 1, "aws:TagKeys"),
    "Lambda trigger": ("  email_configuration {\n", "  lambda_config {\n    pre_sign_up = \"arn:aws:lambda:ap-northeast-1:000000000000:function:x\"\n  }\n\n  email_configuration {\n", 1, "lambda_config"),
    # The clients.
    "client secret": ("generate_secret                      = false", "generate_secret                      = true", 1, "generate_secret must be"),
    "implicit grant": ('allowed_oauth_flows                  = ["code"]', 'allowed_oauth_flows                  = ["code", "implicit"]', 1, "authorization code is the only"),
    "admin scope": ('allowed_oauth_scopes                 = ["email", "openid"]', 'allowed_oauth_scopes                 = ["aws.cognito.signin.user.admin", "email", "openid"]', 1, "scopes must be openid and email"),
    "external IdP": ('supported_identity_providers         = ["COGNITO"]', 'supported_identity_providers         = ["COGNITO", "Google"]', 1, "only Cognito users"),
    "no revocation": ("enable_token_revocation       = true", "enable_token_revocation       = false", 1, "enable_token_revocation must be"),
    "existence errors": ('prevent_user_existence_errors = "ENABLED"', 'prevent_user_existence_errors = "LEGACY"', 1, "prevent_user_existence_errors must be"),
    "hour units": ('access_token  = "minutes"', 'access_token  = "hours"', 1, "units must all be minutes"),
    "fixed access lifetime": ("access_token_validity  = each.value.access_token_minutes", "access_token_validity  = 60", 1, "access_token_validity must come from"),
    "no precondition": ("\n    precondition {", "\n    dynamic_precondition_removed {", 1, "URL precondition is missing"),
    "localhost callback": (STORE_URLS.split("\n")[0], '      callback_url          = "http://localhost:5173/auth/callback"', 1, "callback_url must be"),
    "cross-domain callback": ('callback_url          = "https://${local.custom_domain_hostnames.admin}/auth/callback"', 'callback_url          = "https://${local.custom_domain_hostnames.store}/auth/callback"', 1, "callback_url must be"),
    "wildcard logout": ('logout_url            = "https://${local.custom_domain_hostnames.store}/"', 'logout_url            = "https://*.yoonec.dev/"', 1, "logout_url must be"),
    "third client": ("  cognito_app_clients = {\n", "  cognito_app_clients = {\n    mobile = {\n" + STORE_URLS + "      access_token_minutes  = 60\n      id_token_minutes      = 60\n      refresh_token_minutes = 480\n    }\n", 1, "app clients must be exactly"),
    # Token lifetimes.
    "Admin access 60 minutes": ("      access_token_minutes  = 30\n", "      access_token_minutes  = 60\n", 1, "client admin: token lifetimes"),
    "Admin ID 60 minutes": ("      id_token_minutes      = 30\n", "      id_token_minutes      = 60\n", 1, "client admin: token lifetimes"),
    "Admin refresh 8 hours": ("      refresh_token_minutes = 60\n", "      refresh_token_minutes = 480\n", 1, "client admin: token lifetimes"),
    "Store access 1 day": ("      access_token_minutes  = 60\n", "      access_token_minutes  = 1440\n", 1, "client store: token lifetimes"),
    "Store refresh 1 day": ("      refresh_token_minutes = 480\n", "      refresh_token_minutes = 1440\n", 1, "client store: token lifetimes"),
    "Store refresh no longer than access": ("      refresh_token_minutes = 480\n", "      refresh_token_minutes = 60\n", 1, "must outlive the access and ID tokens"),
    # Outside the grants.
    "custom domain": ("managed_login_version = 2\n", "managed_login_version = 2\n  certificate_arn       = \"arn:aws:acm:us-east-1:000000000000:certificate/x\"\n", 1, "custom domain is not part"),
    "group role": ('  precedence   = 0\n', '  precedence   = 0\n  role_arn     = "arn:aws:iam::000000000000:role/x"\n', 1, "with no IAM role"),
    "user in Terraform": ("\n# Managed login needs a style", "\nresource \"aws_cognito_user\" \"admin\" {\n  user_pool_id = aws_cognito_user_pool.demo.id\n  username     = \"admin\"\n}\n\n# Managed login needs a style", 1, "not granted to the Apply role: aws_cognito_user"),
    "group membership in Terraform": ("\n# Managed login needs a style", "\nresource \"aws_cognito_user_in_group\" \"admin\" {\n  user_pool_id = aws_cognito_user_pool.demo.id\n  group_name   = \"admin\"\n  username     = \"admin\"\n}\n\n# Managed login needs a style", 1, "not granted to the Apply role: aws_cognito_user_in_group"),
}


class CognitoTest(unittest.TestCase):
    def test_real_source(self):
        source, others, tags = real_inputs()
        self.assertEqual(check(source, others, tags), [])

    def test_broken_variants_fail(self):
        source, others, tags = real_inputs()
        for label, (old, new, count, expected) in BROKEN.items():
            self.assertEqual(source.count(old), count, "variant %r no longer matches the source" % label)
            # A text that occurs more than once is broken at each occurrence on its own.
            starts = [match.start() for match in re.finditer(re.escape(old), source)]
            for number, start in enumerate(starts, 1):
                with self.subTest(label, occurrence=number):
                    problems = check(source[:start] + new + source[start + len(old):], others, tags)
                    self.assertTrue(any(expected in problem for problem in problems),
                                    "%s: expected %r among %s" % (label, expected, problems))

    def test_cognito_outside_cognito_tf_fails(self):
        source, others, tags = real_inputs()
        others = dict(others, **{"extra.tf": 'resource "aws_cognito_resource_server" "api" {\n}\n'})
        self.assertNotEqual(check(source, others, tags), [])

    def test_default_tags_outside_the_condition_fail(self):
        source, others, tags = real_inputs()
        for broken in (dict(tags, Project="other"), dict(tags, Environment="prod"), dict(tags, CostCenter="x")):
            with self.subTest(broken):
                self.assertNotEqual(check(source, others, broken), [])

    def test_deferred_out_of_the_root(self):
        # While deferred, no file of the root declares or refers to a Cognito resource: a root plan creates no pool.
        self.assertFalse((DEMO / "cognito.tf").exists())
        for path in sorted(DEMO.glob("*.tf")):
            with self.subTest(path.name):
                self.assertNotIn("aws_cognito_", path.read_text())
        outputs = DEFERRED_OUTPUTS.read_text()
        self.assertEqual(re.findall(r'(?m)^output\s+"([^"]+)"', outputs), OUTPUT_NAMES)
        self.assertEqual(sorted(set(re.findall(r"aws_cognito_\w+\.\w+", outputs))),
                         ["aws_cognito_user_pool.demo", "aws_cognito_user_pool_client.app", "aws_cognito_user_pool_domain.demo"])

    def test_braces_in_strings_and_comments(self):
        text = 'resource "a" "b" {\n  x = "${replace(y, "}", "{")}"\n  # }\n  z {\n    w = 1\n  }\n}\n'
        self.assertEqual([label for label, _ in blocks(text)], ['resource "a" "b"'])
        self.assertEqual(attribute(blocks(text)[0][1], "w"), None)


if __name__ == "__main__":
    unittest.main(verbosity=1)
