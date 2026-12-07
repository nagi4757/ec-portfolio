# Viewer-facing custom domains for the three existing CloudFront distributions.
#
# Each distribution gets one name, one ACM certificate (DNS validated in the
# existing public zone) and Alias A/AAAA records. The *.cloudfront.net names stay
# valid: the runtime end-to-end checks, the frontends' API base URL and existing
# links keep using them, so nothing has to move in the same change. The origin
# side (origin-demo.yoonec.dev, the host's Let's Encrypt certificate and the
# X-Origin-Verify header) is not touched.
locals {
  custom_domain_hostnames = {
    store = "demo.${local.base_domain}"
    admin = "admin.${local.base_domain}"
    api   = "api.${local.base_domain}"
  }

  custom_domain_distributions = {
    store = aws_cloudfront_distribution.frontend["store"]
    admin = aws_cloudfront_distribution.frontend["admin"]
    api   = aws_cloudfront_distribution.api
  }

  custom_domain_alias_records = {
    for pair in setproduct(keys(local.custom_domain_hostnames), ["A", "AAAA"]) :
    "${pair[0]}-${lower(pair[1])}" => {
      distribution = pair[0]
      type         = pair[1]
    }
  }
}

# One certificate per distribution, so renewing or replacing the name of one
# distribution never touches another (the API distribution carries the runtime
# end-to-end checks). Public ACM certificates are free and renew automatically
# while their validation records stay in place.
resource "aws_acm_certificate" "custom_domain" {
  for_each = local.custom_domain_hostnames
  provider = aws.us_east_1

  domain_name       = each.value
  validation_method = "DNS"
  key_algorithm     = "RSA_2048"

  lifecycle {
    create_before_destroy = true
  }

  tags = {
    Name = "${local.name_prefix}-${each.key}-viewer"
  }
}

resource "aws_route53_record" "custom_domain_validation" {
  for_each = local.custom_domain_hostnames

  zone_id = data.aws_route53_zone.demo_public.zone_id
  name    = one(aws_acm_certificate.custom_domain[each.key].domain_validation_options).resource_record_name
  type    = one(aws_acm_certificate.custom_domain[each.key].domain_validation_options).resource_record_type
  ttl     = 300
  records = [one(aws_acm_certificate.custom_domain[each.key].domain_validation_options).resource_record_value]
}

resource "aws_acm_certificate_validation" "custom_domain" {
  for_each = local.custom_domain_hostnames
  provider = aws.us_east_1

  certificate_arn         = aws_acm_certificate.custom_domain[each.key].arn
  validation_record_fqdns = [aws_route53_record.custom_domain_validation[each.key].fqdn]
}

# Alias records to CloudFront are free to query and follow the distribution's
# addresses; AAAA matches is_ipv6_enabled on all three distributions.
resource "aws_route53_record" "custom_domain_alias" {
  for_each = local.custom_domain_alias_records

  zone_id = data.aws_route53_zone.demo_public.zone_id
  name    = local.custom_domain_hostnames[each.value.distribution]
  type    = each.value.type

  alias {
    name                   = local.custom_domain_distributions[each.value.distribution].domain_name
    zone_id                = local.custom_domain_distributions[each.value.distribution].hosted_zone_id
    evaluate_target_health = false
  }
}
