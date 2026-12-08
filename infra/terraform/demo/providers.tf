provider "aws" {
  region = local.aws_region

  default_tags {
    tags = local.common_tags
  }
}

# CloudFront accepts a viewer certificate only from ACM in us-east-1, so the
# custom domain certificates (domain.tf) are the only resources created here.
provider "aws" {
  alias  = "us_east_1"
  region = "us-east-1"

  default_tags {
    tags = local.common_tags
  }
}
