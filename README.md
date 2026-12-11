# A11y Fixer, traced

A small tool-calling agent that fixes accessibility bugs in an HTML page, instrumented end to end with
[Sentry Agent Tracing](https://docs.sentry.io/product/agents/). Built for the DEV × Sentry Agent Tracing Challenge.

The agent checks a page with axe-core (WCAG 2.2 AA), edits one element at a time, checks again, and stops
when the page is clean. Every model call, tool call, token count and failed tool call lands in Sentry, and
the two pages it fixes in one chat show up as one conversation.

## Demo

[docs/demo.mp4](docs/demo.mp4) (82 s): a live run with `-v`, then the same run in Sentry (Agents dashboard, Conversations, Timeline).
Its log is [`runs/demo.jsonl`](runs/demo.jsonl).

## Trace shape

```
fix checkout                         function
└─ invoke_agent A11y Fixer           gen_ai.invoke_agent   page.violations_before / _after, agent.steps
   ├─ chat <model>                   gen_ai.chat           tokens, input/output messages, finish reason
   ├─ execute_tool check_page        gen_ai.execute_tool   result = axe violations
   ├─ chat <model>
   ├─ execute_tool replace_element   status=error, error.type=ToolError when the selector is wrong
   └─ ...
```

- All `gen_ai.*` spans share one `gen_ai.conversation.id` per chat, so Sentry's **Conversations** view
  replays both turns (checkout, then newsletter) as one chat.
- A tool call the page rejects (selector matches 0 or 2+ elements, invalid HTML, `<html>` replacement)
  ends its span with `status=error`, which fills the **Tool Errors** widget.
- Token totals per turn sit on the agent span as `agent.input_tokens` / `agent.output_tokens`, not as
  `gen_ai.usage.*`, so Sentry does not count them twice.

## Tools

| Tool | What it does |
|---|---|
| `check_page` | axe-core WCAG 2.2 AA run in headless Chromium; returns rule, impact, selector, element HTML |
| `read_page` | returns the full page HTML |
| `replace_element` | replaces exactly one element (by CSS selector) with new HTML |
| `set_attribute` | sets one attribute on exactly one element (e.g. `lang` on `<html>`) |
| `finish` | ends the turn with a summary |

## Run

Needs Python 3.12, Node 22+, and Playwright's Chromium.

```sh
uv venv .venv && uv pip install --python .venv/bin/python sentry-sdk==3.1.0 openai
(cd checker && npm install && npx playwright install chromium)

export SENTRY_DSN=...            # your Sentry project DSN
export OPENAI_API_KEY=...        # any OpenAI-compatible endpoint
export OPENAI_BASE_URL=...       # optional, e.g. https://openrouter.ai/api/v1
.venv/bin/python -m agent.run --label v1 --model gpt-4o-mini   # add -v to print each tool call
```

Each run writes the fixed pages to `out/<label>/` and one row per turn to `runs/<label>.jsonl`
(violations before/after, steps, tool errors, tokens, seconds). Set `SENTRY_ENVIRONMENT` to tell runs
apart in Sentry and `SENTRY_DEBUG=1` to see what the SDK sends.

`python3 tools/compare.py v1 v2` prints a median table over `runs/v1*.jsonl` and `runs/v2*.jsonl`.

## What the traces changed (v1 → v2)

Three real runs of each version, gpt-4o-mini, both pages fixed to 0 violations every time.

1. **Turn 2 carried turn 1.** The newsletter turn's first chat span started at 2,642 input tokens: the
   checkout page's markup and tool results, irrelevant to the new page. v2 starts each turn from the
   earlier turns' user text and final summary only: first chat of turn 2 is 368–377 tokens, and the
   newsletter turns used 20,783 input tokens instead of 65,314 (same step counts).
2. **Every edit launched a browser.** `execute_tool set_attribute` averaged 670 ms over 44 calls (29.5 s
   of 97.0 s agent time). The checker is now one long-lived Chromium: `set_attribute` 72 ms,
   `check_page` 992 ms → 344 ms.

Totals over three runs: agent time 97.0 s → 55.4 s, input tokens 102,970 → 52,932, model time about the
same (46.1 s → 44.6 s). `python3 tools/compare.py v1 v2` prints per-page medians from `runs/`.

## Tests

```sh
.venv/bin/python -m unittest discover -s tests -p "test_*.py"
```

The tests run the agent against a scripted OpenAI-compatible model and a local Sentry envelope sink
(`tests/fakes.py`), then check the span tree, attributes, conversation ID and tool-error status. No keys
and no network.

## License

MIT
