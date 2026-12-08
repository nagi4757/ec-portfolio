# Demo E2E test products

Use a local API and an isolated, disposable database for tests that create products or exercise checkout. Use existing catalog items for read-only Demo smoke checks. An Admin-created product becomes public immediately, even with zero stock. Run a test that requires visibility from anonymous clients in the isolated environment whenever possible.

## If a Demo product is explicitly approved

1. Record the target environment, test owner, purpose and cleanup owner before creating anything. The approval must cover the specific Demo write and subsequent deactivation.
2. Use a unique name beginning with `E2E-`, for example `E2E-YYYYMMDD-<run-id> <scenario>`. Keep the prefix on updates. Use synthetic content. Record each product ID from the creation response or Admin detail view. The prefix helps discovery and grants no permission to change another run's products.
3. At the end of the test, including failure or interruption, match the exact ID and name in Admin and use the existing **deactivate** action. Preserve the row and its order references. If an ID is uncertain or the operator lacks approval, record the outstanding cleanup and hand it back to the owner.
4. Verify each recorded ID anonymously during the Demo API's operating hours. Also check the visible Store list. Record the time, IDs, HTTP statuses and counts in the tracking issue. Keep tokens, cookies, personal data and raw authenticated responses out of the report.

## Read-only public checks

Set `PRODUCT_ID` to the ID recorded for this test. Run the following in Bash with `curl` and `jq`. The first check distinguishes the application's product-specific 404 from an unavailable origin or an edge error. The second checks the catalog-wide count for the reserved prefix using the public keyword search.

```bash
(
  set -u
  : "${PRODUCT_ID:?Set the product ID from the test record}"
  [[ "$PRODUCT_ID" =~ ^[1-9][0-9]*$ ]] || exit 1
  api=https://api.yoonec.dev/api/public/products
  body=$(mktemp) || exit 1
  trap 'rm -f "$body"' EXIT

  status=$(curl -sS --max-time 20 -o "$body" -w '%{http_code}' "$api/$PRODUCT_ID") || exit 1
  [[ "$status" == 404 ]] || { echo "Expected product 404, got $status" >&2; exit 1; }
  jq -e '.code == "PRODUCT_NOT_FOUND"' "$body" >/dev/null || exit 1

  status=$(curl -sS --max-time 20 --get --data-urlencode 'keyword=E2E-' \
    --data-urlencode 'size=1' -o "$body" -w '%{http_code}' "$api") || exit 1
  [[ "$status" == 200 ]] || { echo "Expected search 200, got $status" >&2; exit 1; }
  jq -e '.total == 0 and .items == []' "$body" >/dev/null || exit 1

  echo "PASS: product $PRODUCT_ID returns 404 PRODUCT_NOT_FOUND and the E2E- search returns 0 items"
)
```

The block prints `PASS: ...` and exits with status 0 only when both checks pass. Any other outcome exits with status 1 without printing `PASS`. If the search returns matches, inspect their IDs and owners before taking any action. The keyword search can also match the string inside a name. A 403, timeout, 5xx, unexpected JSON or a positive count leaves verification open.

## 2026-12-08 incident

After the operator deactivated ID 4 in Admin, the public detail returned `404 PRODUCT_NOT_FOUND`, the `E2E` search returned zero matches, and the item disappeared from the Store. Public items 1–3 were unchanged. These observations support deactivation indirectly. The stored `active` value and the original creator were not independently verified. [Issue #118](https://github.com/nagi4757/ec-portfolio/issues/118)
