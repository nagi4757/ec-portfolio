#!/usr/bin/env python3
"""The Demo Cognito resources (cognito.tf) against the permissions and the design they depend on.
Offline and pure: no AWS, no Terraform, no provider, no state.

    python3 -I -B cognito.test.py    # the real source, then broken variants of it that must fail

What the checks hold, and why:
  - Only the resource types the Apply role may create and update ("Cognito user pool permissions" in
    infra/terraform/access/README.md), nowhere else in the Demo root, each with prevent_destroy because
    the role has no delete permission. No Cognito user, membership or data source in Terraform.
  - The pool: Essentials tier, deletion protection, TOTP as the only MFA factor, Cognito's own email
    sender, no Lambda trigger, and tag keys within the role's aws:TagKeys condition.
  - The clients: public (no secret), authorization code only, openid/email scopes, Cognito users only,
    token revocation and refresh token rotation, no password flow, and callback and sign-out URLs that
    are exact HTTPS URLs on the client's own custom domain.
A broken variant is the real source with one exact text edit (at each place the text occurs); each one
must fail.
"""
import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
DEMO = Path(__file__).resolve().parent.parent
SOURCE = DEMO / "cognito.tf"

ALLOWED_TYPES = {"aws_cognito_user_pool", "aws_cognito_user_pool_domain", "aws_cognito_user_pool_client",
                 "aws_cognito_managed_login_branding", "aws_cognito_user_group"}
ALLOWED_TAG_KEYS = {"Project", "Environment", "Owner", "Name"}
CLIENTS = {"store", "admin"}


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
        if attribute(pool, "mfa_configuration") not in ('"OPTIONAL"', '"ON"'):
            problems.append("user pool: mfa_configuration must be OPTIONAL or ON")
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
        flows = set(strings(attribute(client, "explicit_auth_flows")))
        if "ALLOW_REFRESH_TOKEN_AUTH" not in flows or flows & {"ALLOW_USER_PASSWORD_AUTH",
                                                              "ALLOW_ADMIN_USER_PASSWORD_AUTH", "ALLOW_CUSTOM_AUTH"}:
            problems.append("%s: explicit_auth_flows must refresh and must not allow password or custom auth" % where)
        if attribute(client, "callback_urls") != "[each.value.callback_url]" or \
                attribute(client, "logout_urls") != "[each.value.logout_url]":
            problems.append("%s: callback and sign-out URLs must come from local.cognito_app_clients" % where)
        rotation = nested(client, "refresh_token_rotation")
        if len(rotation) != 1 or attribute(rotation[0], "feature") != '"ENABLED"':
            problems.append("%s: refresh token rotation must be enabled" % where)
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
        minutes = re.search(r"(?m)^\s*refresh_token_minutes\s*=\s*(\d+)\s*$", entry)
        if not minutes or not 60 <= int(minutes.group(1)) <= 480:
            problems.append("client %s: refresh token lifetime must be 60 to 480 minutes" % name)
        elif name == "admin" and int(minutes.group(1)) > 60:
            problems.append("client admin: refresh token lifetime must be at most 60 minutes")
    for key in ("cognito_access_token_minutes", "cognito_id_token_minutes"):
        value = re.search(r"(?m)^\s*%s\s*=\s*(\d+)\s*$" % key, source)
        if not value or not 5 <= int(value.group(1)) <= 60:
            problems.append("%s must be 5 to 60 minutes" % key)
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
    others = {path.name: path.read_text() for path in DEMO.glob("*.tf") if path.name != SOURCE.name}
    locals_text = others["locals.tf"]
    common = re.search(r"(?s)\n  common_tags = \{\n(.*?)\n  \}", locals_text).group(1)
    tags = {key: value.strip('"') for key, value in re.findall(r"(?m)^\s*(\w+)\s*=\s*(\S+)\s*$", common)}
    return source, others, tags


# One exact text edit each, applied to the real source; every one must make check() fail.
BROKEN = {
    "prevent_destroy off": ("prevent_destroy = true", "prevent_destroy = false", 5),
    "deletion protection off": ('deletion_protection = "ACTIVE"', 'deletion_protection = "INACTIVE"', 1),
    "Lite tier": ('user_pool_tier      = "ESSENTIALS"', 'user_pool_tier      = "LITE"', 1),
    "MFA off": ('mfa_configuration = "OPTIONAL"', 'mfa_configuration = "OFF"', 1),
    "TOTP off": ("software_token_mfa_configuration {\n    enabled = true", "software_token_mfa_configuration {\n    enabled = false", 1),
    "SES sender": ('email_sending_account = "COGNITO_DEFAULT"', 'email_sending_account = "DEVELOPER"', 1),
    "unverified email change": ('attributes_require_verification_before_update = ["email"]', "attributes_require_verification_before_update = []", 1),
    "extra tag key": ("Name = local.cognito_user_pool_name", "Name = local.cognito_user_pool_name\n    Team = \"x\"", 1),
    "client secret": ("generate_secret                      = false", "generate_secret                      = true", 1),
    "implicit grant": ('allowed_oauth_flows                  = ["code"]', 'allowed_oauth_flows                  = ["code", "implicit"]', 1),
    "admin scope": ('allowed_oauth_scopes                 = ["email", "openid"]', 'allowed_oauth_scopes                 = ["aws.cognito.signin.user.admin", "email", "openid"]', 1),
    "external IdP": ('supported_identity_providers         = ["COGNITO"]', 'supported_identity_providers         = ["COGNITO", "Google"]', 1),
    "password flow": ('explicit_auth_flows           = ["ALLOW_REFRESH_TOKEN_AUTH"]', 'explicit_auth_flows           = ["ALLOW_REFRESH_TOKEN_AUTH", "ALLOW_USER_PASSWORD_AUTH"]', 1),
    "no revocation": ("enable_token_revocation       = true", "enable_token_revocation       = false", 1),
    "existence errors": ('prevent_user_existence_errors = "ENABLED"', 'prevent_user_existence_errors = "LEGACY"', 1),
    "rotation off": ('feature                    = "ENABLED"', 'feature                    = "DISABLED"', 1),
    "hour units": ('access_token  = "minutes"', 'access_token  = "hours"', 1),
    "no precondition": ("\n    precondition {", "\n    dynamic_precondition_removed {", 1),
    "localhost callback": ('callback_url          = "https://${local.custom_domain_hostnames.store}/auth/callback"', 'callback_url          = "http://localhost:5173/auth/callback"', 1),
    "cross-domain callback": ('callback_url          = "https://${local.custom_domain_hostnames.admin}/auth/callback"', 'callback_url          = "https://${local.custom_domain_hostnames.store}/auth/callback"', 1),
    "wildcard logout": ('logout_url            = "https://${local.custom_domain_hostnames.store}/"', 'logout_url            = "https://*.yoonec.dev/"', 1),
    "long admin refresh": ("      refresh_token_minutes = 60\n", "      refresh_token_minutes = 480\n", 1),
    "day-long access token": ("cognito_access_token_minutes = 60", "cognito_access_token_minutes = 1440", 1),
    "third client": ("  cognito_app_clients = {\n", "  cognito_app_clients = {\n    mobile = {\n      callback_url          = \"https://${local.custom_domain_hostnames.store}/auth/callback\"\n      logout_url            = \"https://${local.custom_domain_hostnames.store}/\"\n      refresh_token_minutes = 480\n    }\n", 1),
    "custom domain": ("managed_login_version = 2\n", "managed_login_version = 2\n  certificate_arn       = \"arn:aws:acm:us-east-1:000000000000:certificate/x\"\n", 1),
    "group role": ('  precedence   = 0\n', '  precedence   = 0\n  role_arn     = "arn:aws:iam::000000000000:role/x"\n', 1),
    "user in Terraform": ("\n# Managed login needs a style", "\nresource \"aws_cognito_user\" \"admin\" {\n  user_pool_id = aws_cognito_user_pool.demo.id\n  username     = \"admin\"\n}\n\n# Managed login needs a style", 1),
    "group membership in Terraform": ("\n# Managed login needs a style", "\nresource \"aws_cognito_user_in_group\" \"admin\" {\n  user_pool_id = aws_cognito_user_pool.demo.id\n  group_name   = \"admin\"\n  username     = \"admin\"\n}\n\n# Managed login needs a style", 1),
    "Lambda trigger": ("  email_configuration {\n", "  lambda_config {\n    pre_sign_up = \"arn:aws:lambda:ap-northeast-1:000000000000:function:x\"\n  }\n\n  email_configuration {\n", 1),
}


class CognitoTest(unittest.TestCase):
    def test_real_source(self):
        source, others, tags = real_inputs()
        self.assertEqual(check(source, others, tags), [])

    def test_broken_variants_fail(self):
        source, others, tags = real_inputs()
        for label, (old, new, count) in BROKEN.items():
            self.assertEqual(source.count(old), count, "variant %r no longer matches the source" % label)
            # A text that occurs more than once is broken at each occurrence on its own.
            starts = [match.start() for match in re.finditer(re.escape(old), source)]
            for number, start in enumerate(starts, 1):
                with self.subTest(label, occurrence=number):
                    broken = source[:start] + new + source[start + len(old):]
                    self.assertNotEqual(check(broken, others, tags), [], label)

    def test_cognito_outside_cognito_tf_fails(self):
        source, others, tags = real_inputs()
        others = dict(others, **{"extra.tf": 'resource "aws_cognito_resource_server" "api" {\n}\n'})
        self.assertNotEqual(check(source, others, tags), [])

    def test_default_tags_outside_the_condition_fail(self):
        source, others, tags = real_inputs()
        for broken in (dict(tags, Project="other"), dict(tags, Environment="prod"), dict(tags, CostCenter="x")):
            with self.subTest(broken):
                self.assertNotEqual(check(source, others, broken), [])

    def test_braces_in_strings_and_comments(self):
        text = 'resource "a" "b" {\n  x = "${replace(y, "}", "{")}"\n  # }\n  z {\n    w = 1\n  }\n}\n'
        self.assertEqual([label for label, _ in blocks(text)], ['resource "a" "b"'])
        self.assertEqual(attribute(blocks(text)[0][1], "w"), None)


if __name__ == "__main__":
    unittest.main(verbosity=1)
