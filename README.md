# web-qa-agent

web-qa-agent is a QA agent for web apps: it will take plain-English user stories, drive a real
browser through each user flow, sort failures into real bugs, flaky behaviour and its own mistakes,
and turn passing runs into plain Playwright tests. Status: **work in progress**.

## Targets

- **buggy-shop** ("Wrenfield"): a small shop we built, with switchable seeded bugs and an answer
  key in `eval/`. http://localhost:8100
- **Juice Shop**: OWASP's deliberately insecure shop, pinned to a version. http://localhost:3000

See [docs/targets.md](docs/targets.md) for what each is for.

## Run them locally

Requires [uv](https://docs.astral.sh/uv/) and Docker.

```bash
make setup    # install dependencies and the Chromium used by the smoke tests
make up       # start both targets and wait until they are healthy
make smoke    # quick browser check of both
make down     # stop and remove them
```

Choose which behaviour changes buggy-shop has:

```bash
BUG_FLAGS=B05,C01 BUG_SEED=7 docker compose up --build --wait buggy-shop
```

`make lint`, `make fmt` and `make test` run the code checks.
