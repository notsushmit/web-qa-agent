# Targets

web-qa-agent is tested against two web apps. They play different roles.

| | buggy-shop | Juice Shop |
|---|---|---|
| Who built it | this repo | OWASP, not us |
| URL when running | <http://localhost:8100> | <http://localhost:3000> |
| Compose service | `buggy-shop` | `juice-shop` |
| Known bugs | yes, seeded and switchable | none we know of or track |
| Ground truth | `eval/ground_truth.yaml` | none |
| Used for | measuring accuracy | showing the agent generalises |

## buggy-shop

Wrenfield is a small homeware shop: catalogue with categories and pagination, search, product
pages, a basket, discount codes, checkout, accounts and order history. It is a FastAPI app with
server-rendered pages and a SQLite database rebuilt from seed data on every start.

Behaviour changes are switched on with environment variables:

- `BUG_FLAGS`: `none` (default), `all`, or comma-separated ids such as `B01,C03`.
- `BUG_SEED`: seed for the one intermittent bug, so its pattern is repeatable.
- `TEST_HOOKS=1`: enables `POST /_test/reset`, which restores the start-up state. Off by default.

There are ten functional bugs (`B01` to `B10`, one of them intermittent) and ten cosmetic
changes (`C01` to `C10`). The cosmetic ones are not bugs: they move or reword things so we can
test self-healing and false alarms. `C06` to `C10` each break a recorded locator in a different
way: a renamed form label, changed link text, a button moved to another landmark, a reworded
heading that a check reads, and list items that become articles. Nothing in the pages, scripts, styles, headers or error
messages reveals which flags are on.

The answer key lives in `eval/ground_truth.yaml`, outside the app. For each flag it lists the type,
category, the stories that should catch it and the symptom in plain English. The app never reads
it and the Docker image does not contain it. The user stories in `stories/buggy_shop/` were
committed before any flag existed, so accuracy numbers (bugs found, false alarms, flaky versus
real) can be counted against a fixed list.

Every flow should register its own user. The shop never reduces stock, so flows running in
parallel do not interfere with each other.

## Juice Shop

[OWASP Juice Shop](https://owasp.org/www-project-juice-shop/) is a large, deliberately insecure
shop that we did not write. It is pinned to `v20.5.0` and published on `127.0.0.1` only, because
it is intentionally vulnerable. On first load it shows a welcome dialog and a cookie banner that a
tester has to dismiss.

It has no ground truth here, so no accuracy is claimed for it. Its stories (`stories/juice_shop/`)
check that the agent can drive an app it has never seen.

## Running them

```bash
docker compose up --wait                  # both
docker compose up --wait buggy-shop       # one
BUG_FLAGS=B05,C01 BUG_SEED=7 docker compose up --wait buggy-shop
docker compose down
```
