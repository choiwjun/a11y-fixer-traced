<!--
DRAFT. Not published. Every number and finding below must come from a real Sentry trace.
Sections marked TODO stay empty until the real runs exist. Do not fill them from guesses.
Publishing is done by the user on DEV with the #sentrychallenge tag and the official template.
-->

# I traced an agent that fixes accessibility bugs, and Sentry showed me where it wasted its tokens

## What I built

A11y Fixer is a small tool-calling agent. You give it a web page; it runs axe-core (WCAG 2.2 AA),
edits one element at a time, checks again, and stops when the page is clean. Five tools:
`check_page`, `read_page`, `replace_element`, `set_attribute`, `finish`.

Code: TODO (public repo link)
Demo: TODO (video or link)

## How I instrumented it

- One `gen_ai.invoke_agent` span per user turn, with `gen_ai.chat` and `gen_ai.execute_tool` children
  following Sentry's manual instrumentation conventions.
- `sentry_sdk.ai.set_conversation_id()` once per chat, so both turns (checkout, then newsletter) appear
  as one conversation.
- Rejected tool calls (wrong selector, bad HTML) end their span with `status=error` and `error.type`.
- The automatic OpenAI integration is disabled so model spans are not duplicated.

## Run 1: what the traces showed

TODO from real traces only:
- Tokens per turn and where they went (screenshot: Conversations detail)
- Broken tool calls (screenshot: Tool Errors widget, one failing span)
- Latency split: model vs. tools (screenshot: trace waterfall)

## What I changed

TODO: each change tied to one trace finding.

## Run 2: before and after

| Metric | Run 1 | Run 2 |
|---|---|---|
| Input tokens per page | TODO | TODO |
| Tool errors | TODO | TODO |
| Steps | TODO | TODO |
| Seconds | TODO | TODO |
| Violations left | TODO | TODO |
| Estimated cost | TODO | TODO |

## Bonus

- Conversations: TODO screenshot
- Broken tool calls: TODO
- Wasted tokens: TODO
