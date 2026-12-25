# Order receipts (PDF)

<!-- markdownlint-disable MD013 MD060 -->

Status: implemented and tested locally, off by default. No bucket, role or setting exists in AWS yet ([#229](https://github.com/nagi4757/ec-portfolio/issues/229)).

A member downloads a receipt of a paid or refunded order from the Store's order page, in Japanese or Korean. The payments of this site are not real, so every page carries a large DEMO mark, says that it is a sample, and has no seller name, address or registration number.

## Behaviour

| Topic | Behaviour |
|---|---|
| When it is made | On the member's request. Checkout and refunds never call S3, so a storage failure cannot affect them |
| Endpoint | `POST /api/user/orders/{id}/receipt` with `{"language":"ja"\|"ko"}`, answered with a link and its expiry. The order detail has `receiptAvailable`; the Store shows the button only when it is true |
| Whose order | The order is read by its id and the signed-in member's id. Another member's order gets the same `404 ORDER_NOT_FOUND` as one that does not exist |
| Which orders | Paid ones, and those cancelled by a completed refund. An unpaid order, or one whose payment or refund is unresolved, gets `409 RECEIPT_NOT_AVAILABLE` |
| Refunded orders | A receipt of their own with 返金済み / 환불 완료, the refund's time and amount, and what remains. A copy downloaded before the refund cannot be recalled; the footer points to the order page for the latest state |
| Key | `receipts/v1/{order id}/{language}-{SHA-256 of the printed content}.pdf`. Different content has a different key, so a PDF from before a refund, or before the member changed their name, is never served again |
| Retention | 7 days, by a lifecycle rule. The database holds the facts; a deleted PDF is made again on the next request |
| Link | A presigned GET for 5 minutes. Whoever has it can download the file without signing in, so it is never logged or stored, and the answer is `no-store` |
| Same request twice at once | Both reach the same key. `If-None-Match: *` keeps the first object, and both callers get a link to it. At most two PDFs are made at the same time per API process |
| S3 fails | `503 RECEIPT_TEMPORARILY_UNAVAILABLE`, normally within 5 seconds, and the Store asks the member to try later. A refused permission counts as a failure, never as "not stored yet" |

The product names and prices are the ones stored with the order. The times come from the order, the payment attempt and the refund attempt, which the database writes in UTC; the receipt prints them in Japan time. The feature needs no schema change.

## Settings

| Variable | Value |
|---|---|
| `APP_RECEIPT_STORAGE` | `none` (default) or `s3`. An empty or unknown value stops the start-up |
| `APP_RECEIPT_S3_BUCKET`, `APP_RECEIPT_S3_REGION` | Required with `s3` |
| `APP_RECEIPT_S3_ENDPOINT` | A local S3-compatible container only. Refused in the `demo` and `prod` profiles |
| `APP_AWS_CREDENTIALS` | `container` (Spot: the ECS task role) or `file` (On-Demand and local tests). Shared by every feature that calls AWS. Missing or unknown, it stops the start-up while such a feature is on, and is ignored while none is |
| `APP_AWS_CREDENTIALS_FILE` | Another path for that file, in local tests only. Refused in the `demo` and `prod` profiles |

Setting `none` again turns the feature off: the button disappears and nothing else changes. The bucket can stay.

## AWS credentials

`AwsCredentialsConfig` provides one credentials bean for the receipts and the cart ([ADR-005](adr/ADR-005-dynamodb-cart.md)). It never uses the SDK's default search, which remembers a file that was missing at the start until the process restarts.

With `file`, the API reads `/run/ec-portfolio/api-credentials/credentials.json` for every AWS call, so a file that appears late, is replaced or expires counts from the next call on. The host process that writes it has to follow these rules:

- The content is the output of `aws sts assume-role ... --query Credentials --output json`: `AccessKeyId`, `SecretAccessKey`, `SessionToken` and `Expiration`, all required. A permanent access key is refused.
- Write a new file in the same directory, readable by UID 10001, and rename it over the old one.
- Mount the directory into the container, read-only. A single mounted file keeps showing the one that was replaced.
- Renew well before `Expiration`. A download link stops working when the credentials that signed it expire, even within its 5 minutes.

Without usable credentials the API starts and serves everything else; only receipts answer 503. Every operation on the storage ends within 2.5 seconds, whatever it waits for: the credentials, a name lookup or S3. Left alone, the SDK waits about six seconds for a task role endpoint that accepts connections and never answers (measured locally), and signing a link has no limit at all. The log names the operation and the exception type, never the content of the file.

## What AWS needs (not created)

- One private bucket: Block Public Access, TLS only, SSE-S3, no versioning, and a lifecycle rule that deletes `receipts/` after 7 days.
- One IAM role for the API on both hosts, as decided in #230: the ECS task role on Spot, and assumed by the host on On-Demand. For receipts it needs `s3:GetObject` and `s3:PutObject` on `receipts/*`, and `s3:ListBucket` on the bucket. No delete permission.
- `s3:ListBucket` without an `s3:prefix` condition. S3 answers 404 for a missing key only to a caller with `s3:ListBucket`, and 403 otherwise, and then every first download fails. AWS does not document how a prefix condition counts in that check, and the bucket holds nothing but receipts.
- The settings on both hosts. A change of environment variables alone does not reach the On-Demand standby today ([#196](https://github.com/nagi4757/ec-portfolio/issues/196)).

## Dependencies and fonts

| Part | Licence | Notes |
|---|---|---|
| Apache PDFBox 3.0.8 | Apache-2.0 | |
| AWS SDK for Java 2.60.4, `s3` | Apache-2.0 | The synchronous client only; the Netty client is excluded |
| BIZ UDPGothic Regular | SIL OFL 1.1 | 4.7 MB. Every kanji of JIS X 0208, no Hangul |
| NanumGothic Regular | SIL OFL 1.1 | 2.1 MB. All 11,172 Hangul syllables, no kanji |

Each character is printed with the first of the two fonts that has it, so Korean names on Japanese receipts work, and the reverse. A character in neither, such as an emoji, is printed as 〓. The PDFs embed only the glyphs they use. The licence texts are next to the fonts in `apps/api/src/main/resources/fonts`.

## Measured locally (2026-12-23, arm64, container limit 1 GiB)

| | Before | With this change |
|---|---|---|
| Image size | 530 MB | 566 MB |
| Application jar | 55.1 MB | 73.9 MB |
| Memory after 300 order reads, receipts off | 324 MiB | 325 MiB |
| Memory after 300 order reads, receipts on | - | 339 MiB |
| Memory after 200 receipt requests from 8 clients | - | 527 MiB |

Those 200 requests asked for 50 different receipts; all succeeded, with a median of 185 ms, a 95th percentile of 374 ms and a maximum of 747 ms. Making one PDF takes about 10 ms once the process is warm, and a file is about 31 to 35 KB. These are single runs on a development machine, not values of the Demo environment.

## Tests

`ReceiptIntegrationTest` runs the API against [Versity Gateway](https://github.com/versity/versitygw) (Apache-2.0), an S3-compatible server that checks signatures, link expiry and `If-None-Match`. It covers another member's order, a refund, eight requests at once, a storage that stops answering, refused credentials and a missing bucket. The API gets short-lived credentials of a role with the permissions above from the gateway's own IAM service, through the credentials file: missing at the start, replaced and expired. That service is not AWS. In particular it answers 404 for a missing key without `s3:ListBucket`, so the real role still needs a check against Amazon S3.
