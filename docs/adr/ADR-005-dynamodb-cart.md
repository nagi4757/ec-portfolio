# ADR-005: Carts in Amazon DynamoDB

<!-- markdownlint-disable MD013 MD060 -->

- Status: Accepted. The API and the Store are implemented and tested locally, off by default (`APP_CART_STORE=valkey`). The table and the role exist in AWS; the Demo keeps its carts in Valkey until `cart_store` is switched.
- Date: 2026-12-23
- Related: [#230](https://github.com/nagi4757/ec-portfolio/issues/230), [#229](https://github.com/nagi4757/ec-portfolio/issues/229) (shares the AWS credentials), [ADR-001](ADR-001-cost-optimized-demo-aws.md)

## Context

The carts are in a Valkey container beside the API, without persistence. Every replacement of the Spot host, every failover to the On-Demand host and every night stop empties them. Orders do not depend on the cart, but a member who comes back finds nothing.

## Decision

Keep one item per member and product in one DynamoDB table, behind the existing `CartRepository` interface. Valkey stays the default store, and one setting switches between the two.

| Option (Tokyo, AWS public prices of 2026-12-10) | Per month | Why (not) |
|---|---|---|
| **DynamoDB on-demand** | about $0.01 | Survives host changes and the night stop, bills nothing while unused, needs no change to the VPC |
| ElastiCache for Valkey, one `cache.t4g.micro` | $14.60 | Cannot be stopped at night, only deleted. One node is lost like today's container |
| ElastiCache Serverless for Valkey | $7.37 and requests | The minimum storage is billed around the clock |
| Valkey with persistence on EBS | — | The volume has to follow the EIP between two hosts during a failover |
| MariaDB | no extra cost | Would keep the carts too, but the cart's traffic would share the one small instance with the orders |

The DynamoDB figure assumes 10,000 reads and 4,000 changes a month; it is not measured. A hundred times that is about $0.8.

## Table

| Item | Value |
|---|---|
| Partition key / sort key | `userId` (N) / `productId` (N) |
| Attributes | `quantity` (N), `expiresAt` (N, epoch seconds). No name, price or personal data |
| Capacity | On-demand, deletion protection, no index, no point-in-time recovery |
| Reads | `Query` with strong consistency, so a member sees the line that was just added |

## A change counts once

The SDK sends a request again when its answer is lost. With `UpdateItem` and `ADD`, two units become four (seen in a local test). So every change is a `TransactWriteItems` with a `ClientRequestToken`: DynamoDB answers the same token again for 10 minutes without applying the change again. Adding, and subtracting a paid quantity, also depend on what is there:

1. Read the line with `Query`.
2. Compute the new quantity.
3. Write it on the condition that the line still has the quantity and the expiry that were read, or is still absent.

| Result | What happens |
|---|---|
| Applied, or repeated with the same token | Done, once |
| Another write came first (condition or transaction conflict) | Known not to be applied: start again from the read, at most 5 times |
| No answer at all | `503 CART_UNAVAILABLE`. The change may have been applied, so the API does not read again and add again; the Store asks the member to look at the cart later |

Setting a quantity, removing a line and clearing the cart need no condition: they do not depend on the quantity that is there. They do need the token. Without it, the repeated request overwrites what another tab wrote in the meantime (seen in a local test: set to 2, then 3 added elsewhere, ended as 2). A transaction costs two write units instead of one.

The subtraction after a payment follows the rule of the Valkey script: a line that holds fewer units than were paid is left alone, because the member changed it in the meantime.

## Expiry

Each line expires 30 days after its last change; reading does not extend it. DynamoDB deletes expired items with a delay of up to a few days, so the API ignores them when it reads and starts from zero when it adds to one.

## When DynamoDB fails

One cart request, or the cleanup after a payment, waits at most about 3 seconds for DynamoDB in total, whatever it repeats. A single call has 2 seconds with at most three attempts of 0.7 seconds; the connection has 0.5 seconds.

The SDK ends a call by interrupting its thread, and not everything reacts to that. A credentials endpoint that accepts connections and never answers holds it for about six seconds, a name lookup until the resolver gives up (5.1 seconds in a local test with a lookup of five). So each call runs on a thread of its own, and the request stops waiting after the limit whatever the call is stuck in (`AwsCalls`, used by the receipts as well).

- A write the request stopped waiting for counts as "no answer at all" above. When its lookup is answered later, it sends nothing any more: by then the member may have changed the cart again, and setting and removing have no condition that would stop an old write.
- Stuck calls pile up until the lookup ends, so at most 50 run at a time, as many as the HTTP client opens connections. One more gets its 503 at once.

| Function | Result |
|---|---|
| Cart | `503 CART_UNAVAILABLE` |
| New checkout | The same 503, before stock or an order is reserved |
| A payment that already succeeded | The order is confirmed. The bought lines can stay in the cart, as they can today when the process stops at that point |
| Sign-in, products, orders, refunds, admin | Not affected. A cart request holds no database connection while it waits |
| Readiness | Does not look at DynamoDB |

A new checkout reads the cart while it holds the member's row lock and one database connection, for at most 2 seconds.

## Settings

| Variable | Value |
|---|---|
| `APP_CART_STORE` | `valkey` (default) or `dynamodb`. An empty or unknown value stops the start-up: showing every member the other store's cart is worse |
| `APP_CART_DYNAMODB_TABLE`, `APP_CART_DYNAMODB_REGION` | Required with `dynamodb` |
| `APP_CART_DYNAMODB_ENDPOINT` | A local DynamoDB container only. Refused in the `demo` and `prod` profiles |
| `APP_AWS_CREDENTIALS` | Required with `dynamodb`; shared with the receipts ([order-receipts.md](../order-receipts.md#aws-credentials)) |

The start-up calls no AWS service. Without credentials the API runs and only the cart answers 503.

Carts are not copied when the store changes. The switch is planned for after the night stop, when the Valkey carts are gone anyway. Valkey itself stays: the PAY.JP call limits and the readiness check use it.

## What AWS needs (not created)

- The table, with its time to live on `expiresAt`.
- `dynamodb:Query`, `dynamodb:PutItem` and `dynamodb:DeleteItem` on that table, for the one role the API gets on both hosts. The actions inside a transaction are checked as `PutItem` and `DeleteItem`. No `UpdateItem`, no `Scan`, no index.
- The settings on both hosts, from one Terraform value. If the On-Demand host cannot read the setting it must stop, not fall back to `valkey`.

## Measured locally (2026-12-23, arm64, container limit 1 GiB)

| | Before | With this change |
|---|---|---|
| Image / application jar | 566 MB / 73.9 MB | 573 MB / 77.3 MB |
| Memory after 600 cart requests, carts in Valkey | 339 MiB | 338 MiB |
| Memory after 600 cart requests, carts in DynamoDB | - | 363 MiB |
| Cart request while the cart's store is stopped | 500 after 60 seconds (Valkey) | 503 after 1.3 seconds (DynamoDB) |

Single runs on a development machine with DynamoDB Local, not values of the Demo environment. With `valkey` the 60 seconds are unchanged.

## Consequences

- After the database is restored to an earlier point, the cart table must be emptied: member numbers would be given out again, and a new member would see another member's cart.
- Known limit: many checkouts at once while DynamoDB does not answer make other requests wait too, because each holds one of the ten database connections for up to 2 seconds. A product list took 1.3 seconds with 30 checkouts at once and 0.08 with 5 (one local run each). Every checkout ended with 503, and the API recovered by itself.
- Known limit: a write that was already sent when the request gave up can still arrive, and setting or removing has no condition that would stop it. The API can only hold back what it has not sent yet.
- Known limit: an item without `quantity` or `expiresAt` is not shown, and its product cannot be added until the member empties the cart. The API never writes one, so do not create items in the console.
- The plan gate and the deployment scripts have to know the role before it is attached (a separate change).
- Not covered by local tests: the IAM policy, the ECS task role on the host network, and the credentials handed over on the On-Demand host. They are checked when they are first applied.
