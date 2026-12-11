"""A small tool-calling agent that fixes accessibility bugs on one HTML page.

Tracing follows Sentry's Agent Tracing conventions:
  invoke_agent A11y Fixer          (gen_ai.invoke_agent)  one per user turn
    chat <model>                   (gen_ai.chat)          one per model request
    execute_tool <name>            (gen_ai.execute_tool)  one per tool call
"""
import json
import time
from dataclasses import dataclass, field

import sentry_sdk

from .tools import TOOL_SPECS, Page, ToolError, run_tool

AGENT = "A11y Fixer"
SYSTEM = (
    "You fix accessibility problems in one HTML page. Use check_page to find WCAG violations, "
    "read_page to see the markup, set_attribute to add or change one attribute, and replace_element to change one element at a time. "
    "Keep the page's look and content; add names, labels, alt text or attributes rather than removing things. "
    "Check again after your edits. Call finish when the check is clean."
)


@dataclass
class TurnResult:
    finished: bool
    summary: str
    steps: int
    tool_errors: int
    input_tokens: int
    output_tokens: int
    seconds: float
    before: int
    after: int
    tools: list = field(default_factory=list)


def _otel_text(role: str, text: str) -> dict:
    return {"role": role, "parts": [{"type": "text", "content": text}]}


def _otel_messages(messages: list[dict]) -> list[dict]:
    """OpenAI chat messages -> OpenTelemetry GenAI message shape (system prompt excluded)."""
    out = []
    for m in messages:
        if m["role"] == "system":
            continue
        parts = []
        if m.get("content"):
            kind = "tool_call_response" if m["role"] == "tool" else "text"
            if kind == "text":
                parts.append({"type": "text", "content": m["content"]})
            else:
                parts.append({"type": kind, "id": m.get("tool_call_id"), "response": m["content"]})
        for c in m.get("tool_calls") or []:
            parts.append({"type": "tool_call", "id": c["id"], "name": c["function"]["name"],
                          "arguments": c["function"]["arguments"]})
        out.append({"role": m["role"], "parts": parts})
    return out


class Fixer:
    def __init__(self, client, model: str, provider: str, max_steps: int = 24, temperature: float = 0.0,
                 verbose: bool = False):
        self.client = client
        self.verbose = verbose
        self.model = model
        self.provider = provider
        self.max_steps = max_steps
        self.temperature = temperature
        self.tools = [{"type": "function", "function": t} for t in TOOL_SPECS]
        self.messages: list[dict] = [{"role": "system", "content": SYSTEM}]
        # Earlier turns as (user text, final summary). Their tool traffic is about another page, so a new
        # turn starts from these short pairs instead of the full transcript (v1 traces: turn 2 began at
        # 2,642 input tokens, all of it the checkout page's markup and tool results).
        self.history: list[tuple[str, str]] = []

    def _chat(self):
        with sentry_sdk.start_span(
            name=f"chat {self.model}",
            attributes={
                "sentry.op": "gen_ai.chat",
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": self.provider,
                "gen_ai.request.model": self.model,
                "gen_ai.agent.name": AGENT,
                "gen_ai.request.temperature": self.temperature,
                "gen_ai.system_instructions": SYSTEM,
                "gen_ai.tool.definitions": json.dumps(TOOL_SPECS),
                "gen_ai.input.messages": json.dumps(_otel_messages(self.messages)),
            },
        ) as span:
            try:
                res = self.client.chat.completions.create(
                    model=self.model, messages=self.messages, tools=self.tools, temperature=self.temperature
                )
            except Exception as exc:
                span.status = "error"
                span.set_attribute("error.type", type(exc).__name__)
                raise
            choice = res.choices[0]
            msg = choice.message
            span.set_attribute("gen_ai.response.model", res.model or self.model)
            if res.id:
                span.set_attribute("gen_ai.response.id", res.id)
            span.set_attribute("gen_ai.response.finish_reasons", json.dumps([choice.finish_reason]))
            usage = res.usage
            span.set_attribute("gen_ai.usage.input_tokens", usage.prompt_tokens if usage else 0)
            span.set_attribute("gen_ai.usage.output_tokens", usage.completion_tokens if usage else 0)
            cached = getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", None)
            if cached:
                span.set_attribute("gen_ai.usage.cache_read.input_tokens", cached)
            out = {"role": "assistant", "content": msg.content or ""}
            if msg.tool_calls:
                out["tool_calls"] = [
                    {"id": c.id, "type": "function",
                     "function": {"name": c.function.name, "arguments": c.function.arguments}}
                    for c in msg.tool_calls
                ]
            span.set_attribute("gen_ai.output.messages", json.dumps(_otel_messages([out])))
            return out, usage

    def _tool(self, page: Page, call: dict) -> tuple[str, bool]:
        name = call["function"]["name"]
        raw = call["function"]["arguments"] or "{}"
        spec = next((t for t in TOOL_SPECS if t["name"] == name), None)
        with sentry_sdk.start_span(
            name=f"execute_tool {name}",
            attributes={
                "sentry.op": "gen_ai.execute_tool",
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.agent.name": AGENT,
                "gen_ai.tool.name": name,
                "gen_ai.tool.description": spec["description"] if spec else "",
                "gen_ai.tool.call.id": call["id"],
                "gen_ai.tool.call.arguments": raw,
            },
        ) as span:
            try:
                args = json.loads(raw)
                result = run_tool(page, name, args)
                span.set_attribute("gen_ai.tool.call.result", result)
                self._say(f"  {name} {raw[:70]}", result)
                return result, True
            except (ToolError, json.JSONDecodeError) as exc:
                span.status = "error"
                span.set_attribute("error.type", type(exc).__name__)
                span.set_attribute("sentry.status.message", str(exc))
                self._say(f"  {name} {raw[:70]}", f"ERROR: {exc}")
                return f"ERROR: {exc}", False

    def _say(self, call: str, result: str):
        if self.verbose:
            first = result.strip().splitlines()[0] if result.strip() else ""
            print(f"{call}\n      -> {first[:90]}", flush=True)

    def turn(self, page: Page, user_text: str) -> TurnResult:
        """Run one user turn to the end (finish, no more tool calls, or the step limit)."""
        self.messages = [{"role": "system", "content": SYSTEM}]
        for said, done in self.history:
            self.messages += [{"role": "user", "content": said}, {"role": "assistant", "content": done}]
        self.messages.append({"role": "user", "content": user_text})
        before = len(page.violations())
        t0 = time.monotonic()
        steps = errors = tin = tout = 0
        used, summary, finished = [], "", False
        with sentry_sdk.start_span(
            name=f"invoke_agent {AGENT}",
            attributes={
                "sentry.op": "gen_ai.invoke_agent",
                "gen_ai.operation.name": "invoke_agent",
                "gen_ai.agent.name": AGENT,
                "gen_ai.provider.name": self.provider,
                "gen_ai.request.model": self.model,
                "gen_ai.system_instructions": SYSTEM,
                "gen_ai.input.messages": json.dumps([_otel_text("user", user_text)]),
                "page.name": page.name,
                "page.violations_before": before,
            },
        ) as span:
            while steps < self.max_steps and not finished:
                steps += 1
                msg, usage = self._chat()
                tin += usage.prompt_tokens if usage else 0
                tout += usage.completion_tokens if usage else 0
                self.messages.append(msg)
                calls = msg.get("tool_calls") or []
                if not calls:
                    summary = msg["content"]
                    break
                for call in calls:
                    result, ok = self._tool(page, call)
                    used.append(call["function"]["name"])
                    errors += not ok
                    self.messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
                    if call["function"]["name"] == "finish" and ok:
                        finished = True
                        summary = json.loads(call["function"]["arguments"]).get("summary", "")
            after = len(page.violations())
            span.set_attribute("page.violations_after", after)
            span.set_attribute("agent.steps", steps)
            span.set_attribute("agent.tool_errors", errors)
            # Totals under our own names: gen_ai.usage.* here would count the chat spans' tokens twice.
            span.set_attribute("agent.input_tokens", tin)
            span.set_attribute("agent.output_tokens", tout)
            span.set_attribute("gen_ai.output.messages", json.dumps([_otel_text("assistant", summary)]))
            if not finished and steps >= self.max_steps:
                span.status = "error"
                span.set_attribute("error.type", "StepLimitReached")
        self.history.append((user_text, summary or "Stopped before finishing."))
        return TurnResult(finished, summary, steps, errors, tin, tout, round(time.monotonic() - t0, 2),
                          before, after, used)
