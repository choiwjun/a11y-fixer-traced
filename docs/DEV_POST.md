---
title: I traced an agent that fixes accessibility bugs, and Sentry showed me where it wasted its time
published: true
tags: devchallenge, sentrychallenge, ai, a11y
cover_image: https://raw.githubusercontent.com/choiwjun/a11y-fixer-traced/main/docs/img/01-agents-dashboard.png
---

*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)*

## What I Built

**A11y Fixer** is a small tool-calling agent that fixes accessibility bugs in a web page. It runs axe-core (WCAG 2.2 AA) in a real Chromium, edits one element at a time, checks again, and stops when the page is clean. It is for anyone who wants a first pass on the boring WCAG failures (missing labels, alt text, contrast, `lang`) before a human review.

- **Model:** gpt-4o-mini through the OpenAI API (any OpenAI-compatible endpoint works).
- **Harness:** my own loop in Python (about 450 lines with the tools and CLI), no framework. The page checker is Node + Playwright + axe-core.
- **Tools:** `check_page`, `read_page`, `replace_element`, `set_attribute`, `finish`.

One chat has two turns: "fix the checkout page" (10 violations), then "now do the same for the newsletter page" (5 violations).

## Demo

Demo video, 82 seconds: a live run, then the same run in Sentry (Agents dashboard, Conversations, Timeline).

https://github.com/choiwjun/a11y-fixer-traced/blob/main/docs/demo.mp4

In that run both pages go to 0 violations (checkout in 20.2 s, newsletter in 10.3 s). It is a command-line agent, so there is no web page to log in to. To run it yourself, follow the README: `python -m agent.run --label demo --model gpt-4o-mini -v`.

## Code

https://github.com/choiwjun/a11y-fixer-traced (MIT). The raw logs of every run in this post are in [`runs/`](https://github.com/choiwjun/a11y-fixer-traced/tree/main/runs).

## How I Traced My Agent with Sentry

I used the Sentry Python SDK 3.1.0 and instrumented the loop by hand, following Sentry's manual Agent Tracing conventions:

- One `gen_ai.invoke_agent` span per user turn. Its children are a `gen_ai.chat` span per model call (model, input and output tokens, messages) and a `gen_ai.execute_tool` span per tool call (tool name, arguments, result).
- `sentry_sdk.ai.set_conversation_id()` once per chat, so both turns show up as one conversation.
- A tool call the page rejects (a selector that matches 0 or 2+ elements, invalid HTML) ends its span with `status=error` and `error.type=ToolError`.
- The automatic OpenAI integration is off, so model calls are not counted twice.

Model calls, tool calls and token usage then show up in **Explore → Agents** (cost, runs, tool calls, models), in the **AI spans of each trace**, and in **Conversations**.

![Sentry's Agents dashboard for the v1 and v2 runs](https://raw.githubusercontent.com/choiwjun/a11y-fixer-traced/main/docs/img/01-agents-dashboard.png)

## What the Traces Showed

### 1. How the agent performs

I ran the first version (v1) three times. gpt-4o-mini fixed every violation on both pages in all three runs, with zero tool errors. By axe's measure the job was done. Across the three runs Sentry recorded 97.0 s of agent time, 102,970 input tokens and an estimated $0.0098 of model cost. Only 46.1 s of the 97.0 s was model time.

### 2. What went wrong

**The second turn was paying for the first.** In the newsletter turn, the first `chat` span started at 2,642 input tokens (2,741 and 2,713 in the other runs). The newsletter page is small. Those tokens were the checkout page's markup and tool results, still in the message list, and every later call in the turn paid for them again.

![v1, newsletter turn: the first chat span is already 2.7K input tokens](https://raw.githubusercontent.com/choiwjun/a11y-fixer-traced/main/docs/img/03-v1-newsletter-turn.png)

**Every edit started a browser.** `execute_tool set_attribute` averaged 670 ms over 44 calls. That is 29.5 s of the 97.0 s, just setting attributes. `check_page` averaged 992 ms. These two tools alone took 45.4 s, 47% of agent time. The cause was the checker: one Node process and one Chromium launch per tool call.

![v1, checkout turn: each set_attribute span takes 640–870 ms](https://raw.githubusercontent.com/choiwjun/a11y-fixer-traced/main/docs/img/02-v1-checkout-edits.png)

### 3. How I fixed it

1. **Each turn starts from summaries, not transcripts.** A new turn now gets the system prompt, earlier turns as (user text, final summary) pairs, and the new request. Tool traffic about another page stays out.
2. **One browser for the whole run.** The checker keeps one Chromium open and answers one JSON request per line. Edits still go through the browser, so selectors and the one-element rule work as before.

Both changes have tests: a scripted model and a local Sentry sink check the span tree, and check that turn 2's first request holds no tool messages from turn 1.

Then I ran v2 three times. Same model, same pages, numbers from Sentry span queries:

| Metric | v1 (3 runs) | v2 (3 runs) | Change |
|---|---|---|---|
| Violations left | 0 / 0 / 0 | 0 / 0 / 0 | same |
| Tool errors | 0 | 0 | same |
| First turn-2 chat, input tokens | 2,642 / 2,741 / 2,713 | 368 / 372 / 377 | −86% |
| Newsletter turn, input tokens (steps) | 65,314 (5, 7, 7) | 20,783 (7, 5, 7) | −68% |
| Input tokens, all chat spans | 102,970 | 52,932 | −49% |
| Estimated model cost (Sentry) | $0.0098 | $0.0061 | −38% |
| `set_attribute`, average | 670 ms | 72 ms | −89% |
| `check_page`, average | 992 ms | 344 ms | −65% |
| Agent time, all `invoke_agent` spans | 97.0 s | 55.4 s | −43% |
| Model time, all `chat` spans | 46.1 s | 44.6 s | about the same |

Model time did not change, which is what I expected: neither fix touched the model. The savings are all context size and tool latency.

One honest caveat: the model is not fully deterministic. Checkout took 5 steps in some runs and 7 in others, in both versions. Checkout is the first turn, so fix 1 does not touch it: its tokens went from 37,656 to 32,149 only because v1 had two 7-step runs and v2 had one. The newsletter row is the fair comparison: the same step counts (one 5-step run, two 7-step runs) in both versions.

The traces also show things I did not fix. The decorative banner got descriptive alt text instead of `alt=""`, and in some runs the checkbox got the label "Consent to receive email" while the visible text says "I agree to receive email". axe passes both; a careful reviewer would not.

## Traces and Screenshots

The v2 newsletter turn, same view as the v1 screenshot above: the first chat span is 377 input tokens, and each `set_attribute` span takes about 55–61 ms.

![v2, the same newsletter turn: 377 input tokens, set_attribute about 55–61 ms](https://raw.githubusercontent.com/choiwjun/a11y-fixer-traced/main/docs/img/04-v2-newsletter-turn.png)

The demo video above also walks through one full trace in Sentry: the Agents dashboard, the conversation with every tool call, and the Timeline with each span's tokens and duration.

## Bonus

- **Conversations:** both turns of each run appear as one conversation, with its messages, tools and errors.

  ![v2 conversations in Sentry: one per run, 0 errors](https://raw.githubusercontent.com/choiwjun/a11y-fixer-traced/main/docs/img/05-v2-conversations.png)

- **Broken tool calls:** none of the six measured runs produced one. The error path (`status=error`, `error.type=ToolError`) is covered by tests with a scripted model that sends a bad selector.
- **Wasted tokens:** the turn-2 carry-over above, 44,531 input tokens across three newsletter turns.
