"""Run the A11y Fixer on the demo pages as one conversation and send the traces to Sentry.

Environment:
  SENTRY_DSN        where traces go (required unless --no-sentry)
  OPENAI_API_KEY    key for any OpenAI-compatible endpoint
  OPENAI_BASE_URL   optional, e.g. https://openrouter.ai/api/v1
  A11Y_MODEL        model id, default gpt-4o-mini
"""
import argparse
import json
import os
import pathlib
import time
import uuid

import sentry_sdk
import sentry_sdk.ai
from openai import OpenAI
from sentry_sdk.integrations.openai import OpenAIIntegration

from .agent import Fixer
from .tools import Page

ROOT = pathlib.Path(__file__).resolve().parent.parent
TURNS = [
    ("checkout", "Fix the accessibility problems on the checkout page."),
    ("newsletter", "Thanks. Now do the same for the newsletter page."),
]


def init_sentry(dsn: str | None, release: str):
    sentry_sdk.init(
        dsn=dsn,
        release=release,
        environment=os.environ.get("SENTRY_ENVIRONMENT", "demo"),
        traces_sample_rate=1.0,
        debug=os.environ.get("SENTRY_DEBUG") == "1",
        data_collection={"gen_ai": {"inputs": True, "outputs": True}},
        # The agent creates its own gen_ai.chat spans; the automatic OpenAI spans would duplicate them.
        disabled_integrations=[OpenAIIntegration()],
    )


def provider_of(base_url: str | None) -> str:
    if not base_url:
        return "openai"
    for name in ("openrouter", "groq", "together", "deepseek", "mistral", "anthropic", "google"):
        if name in base_url:
            return name
    return "openai"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="run", help="name for this run in runs/<label>.jsonl")
    ap.add_argument("--model", default=os.environ.get("A11Y_MODEL", "gpt-4o-mini"))
    ap.add_argument("--max-steps", type=int, default=24)
    ap.add_argument("--pages", nargs="*", default=[t[0] for t in TURNS])
    ap.add_argument("-v", "--verbose", action="store_true", help="print each tool call as it runs")
    args = ap.parse_args(argv)

    base_url = os.environ.get("OPENAI_BASE_URL")
    init_sentry(os.environ.get("SENTRY_DSN"), release=f"a11y-fixer@{args.label}")
    client = OpenAI(base_url=base_url) if base_url else OpenAI()
    fixer = Fixer(client, args.model, provider_of(base_url), max_steps=args.max_steps, verbose=args.verbose)

    conversation = f"conv_{uuid.uuid4().hex[:16]}"
    sentry_sdk.ai.set_conversation_id(conversation)
    sentry_sdk.set_user({"id": "demo-runner"})

    out_dir = ROOT / "out" / args.label
    out_dir.mkdir(parents=True, exist_ok=True)
    log = ROOT / "runs" / f"{args.label}.jsonl"
    log.parent.mkdir(exist_ok=True)

    for name, text in [t for t in TURNS if t[0] in args.pages]:
        page = Page(name, (ROOT / "pages" / f"{name}.html").read_text())
        if args.verbose:
            print(f"\n> {text}", flush=True)
        with sentry_sdk.start_span(name=f"fix {name}", attributes={"sentry.op": "function"}):
            res = fixer.turn(page, text)
        (out_dir / f"{name}.html").write_text(page.html)
        row = {"label": args.label, "model": args.model, "conversation": conversation, "page": name,
               "at": time.strftime("%Y-%m-%dT%H:%M:%S"), **res.__dict__}
        with log.open("a") as f:
            f.write(json.dumps(row) + "\n")
        print(f"{name}: {res.before} -> {res.after} violations, {res.steps} steps, "
              f"{res.tool_errors} tool errors, {res.input_tokens}+{res.output_tokens} tokens, {res.seconds}s")

    sentry_sdk.flush()
    print(f"conversation {conversation}")


if __name__ == "__main__":
    main()
