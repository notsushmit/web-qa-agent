# web-qa-agent

web-qa-agent is a QA agent for web apps: it will take plain-English user stories, drive a real
browser through each user flow, sort failures into real bugs, flaky behaviour and its own mistakes,
and turn passing runs into plain Playwright tests. Status: **work in progress**.

## Run the targets locally

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync
```

```bash
uv run uvicorn shop.app:create_app --factory --app-dir targets/buggy_shop --port 8000
```

Then open <http://localhost:8000>.
