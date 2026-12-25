# What the API itself calls on AWS: the table of the carts (#230) and the bucket
# of the order receipts (#229), and the one role it gets for the two on both
# hosts.
#
#   Spot        the ECS task role (ecs_application.tf).
#   On-Demand   ec-portfolio-api-credentials.timer assumes the role as root and
#               hands the API short-lived credentials in a file, because the IMDS
#               guard keeps every container away from the host's own role.
#
# Both features are switched here, as code rather than variables: main always says
# what runs, and nobody's plan turns one off by leaving out a -var. Each switch is
# its own reviewed plan (cold-standby-plan-gate.sh api-switch) of the task template,
# and its own release. The On-Demand host starts with the settings of the revision
# the service runs, so a failover never shows a member another cart.
locals {
  cart_store      = "dynamodb" # valkey or dynamodb
  receipt_storage = "s3"       # none or s3

  cart_table_name    = "${local.name_prefix}-cart"
  api_task_role_name = "${local.name_prefix}-api-task"

  # A fixed suffix instead of bucket_prefix: the name is in the task definition,
  # which the plan gate reads in full before the bucket exists. No account ID in
  # it: a member's download link shows the name.
  receipt_bucket_name = "${local.name_prefix}-receipts-e404b47e"

  # Built from the names, so the policies that name them are known at plan time.
  # Postconditions check each against the ARN AWS returns.
  cart_table_arn     = "arn:${data.aws_partition.current.partition}:dynamodb:${local.aws_region}:${data.aws_caller_identity.current.account_id}:table/${local.cart_table_name}"
  receipt_bucket_arn = "arn:${data.aws_partition.current.partition}:s3:::${local.receipt_bucket_name}"

  # What api-release passes to ECS with the template (api_release.tf).
  api_task_role_arn = "arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}:role/${local.api_task_role_name}"

  # The production Spot task; the measurement task leaves them out
  # (ecs_measurement.tf). deploy-api.sh gives the standby the same names, with
  # APP_AWS_CREDENTIALS=file. All of them are set while a feature is off, so a
  # switch changes one value.
  ecs_api_storage_environment = {
    APP_AWS_CREDENTIALS      = "container"
    APP_CART_DYNAMODB_REGION = local.aws_region
    APP_CART_DYNAMODB_TABLE  = local.cart_table_name
    APP_CART_STORE           = local.cart_store
    APP_RECEIPT_S3_BUCKET    = local.receipt_bucket_name
    APP_RECEIPT_S3_REGION    = local.aws_region
    APP_RECEIPT_STORAGE      = local.receipt_storage
  }
}

# One item for each member and product, ordered by product. The API writes
# quantity and expiresAt; it ignores an expired item before DynamoDB deletes it.
resource "aws_dynamodb_table" "cart" {
  name         = local.cart_table_name
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "userId"
  range_key    = "productId"

  deletion_protection_enabled = true

  attribute {
    name = "userId"
    type = "N"
  }

  attribute {
    name = "productId"
    type = "N"
  }

  ttl {
    attribute_name = "expiresAt"
    enabled        = true
  }

  tags = {
    Name = local.cart_table_name
  }

  lifecycle {
    postcondition {
      condition     = self.arn == local.cart_table_arn
      error_message = "The cart table ARN differs from the one the API role's policy names."
    }
  }
}

# The receipts: PDFs the API makes from the orders and can make again. No
# versioning, so the expiry below really deletes them.
resource "aws_s3_bucket" "receipts" {
  bucket        = local.receipt_bucket_name
  force_destroy = false

  tags = {
    Name = local.receipt_bucket_name
  }

  lifecycle {
    postcondition {
      condition     = self.arn == local.receipt_bucket_arn
      error_message = "The receipt bucket ARN differs from the one the API role's policy names."
    }
  }
}

resource "aws_s3_bucket_public_access_block" "receipts" {
  bucket                  = aws_s3_bucket.receipts.id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "receipts" {
  bucket = aws_s3_bucket.receipts.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "receipts" {
  bucket = aws_s3_bucket.receipts.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "receipts" {
  bucket = aws_s3_bucket.receipts.id

  rule {
    id     = "expire-receipts"
    status = "Enabled"

    filter {
      prefix = "receipts/"
    }

    expiration {
      days = 7
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

# Transport only, as for the other two private buckets (runtime_artifacts.tf):
# access is narrowed on the role's side.
resource "aws_s3_bucket_policy" "receipts" {
  bucket = aws_s3_bucket.receipts.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyInsecureTransport"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource = [
          local.receipt_bucket_arn,
          "${local.receipt_bucket_arn}/*",
        ]
        Condition = {
          Bool = {
            "aws:SecureTransport" = "false"
          }
        }
      },
    ]
  })

  depends_on = [aws_s3_bucket_public_access_block.receipts]
}

# Two callers: an ECS task of this account (the conditions the ECS guide gives
# against a confused deputy; a single cluster cannot be named there), and the
# On-Demand host's role, by its own ARN. In one account that is enough, so the
# host's role gets no policy for it.
resource "aws_iam_role" "api_task" {
  name        = local.api_task_role_name
  description = "Demo API: the cart table and the receipt bucket, on both hosts"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "SpotTask"
        Effect = "Allow"
        Principal = {
          Service = "ecs-tasks.amazonaws.com"
        }
        Action = "sts:AssumeRole"
        Condition = {
          StringEquals = {
            "aws:SourceAccount" = data.aws_caller_identity.current.account_id
          }
          ArnLike = {
            "aws:SourceArn" = "arn:${data.aws_partition.current.partition}:ecs:${local.aws_region}:${data.aws_caller_identity.current.account_id}:*"
          }
        }
      },
      {
        Sid    = "OnDemandHost"
        Effect = "Allow"
        Principal = {
          AWS = aws_iam_role.ec2.arn
        }
        Action = "sts:AssumeRole"
      },
    ]
  })

  tags = {
    Name = local.api_task_role_name
  }

  lifecycle {
    postcondition {
      condition     = self.arn == local.api_task_role_arn
      error_message = "The role ARN differs from the one the api-release policy names."
    }
  }
}

# Exactly the calls the API makes. Every write of a cart puts or deletes whole
# items in a transaction, which needs the same two permissions and no UpdateItem.
# Nothing scans.
# s3:ListBucket has no prefix condition: without it S3 answers 403 instead of 404
# for a receipt that does not exist yet, and how a condition counts there is not
# documented (docs/order-receipts.md). Nothing deletes a receipt but the bucket.
# On Spot the Valkey container can get this role as well: it belongs to the task.
resource "aws_iam_role_policy" "api_task_storage" {
  name = "api-storage"
  role = aws_iam_role.api_task.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ReadAndWriteCarts"
        Effect = "Allow"
        Action = [
          "dynamodb:Query",
          "dynamodb:PutItem",
          "dynamodb:DeleteItem",
        ]
        Resource = local.cart_table_arn
      },
      {
        Sid    = "ReadAndStoreReceipts"
        Effect = "Allow"
        Action = [
          "s3:GetObject",
          "s3:PutObject",
        ]
        Resource = "${local.receipt_bucket_arn}/receipts/*"
      },
      {
        Sid      = "TellMissingReceiptsFromRefusedOnes"
        Effect   = "Allow"
        Action   = "s3:ListBucket"
        Resource = local.receipt_bucket_arn
      },
    ]
  })
}
