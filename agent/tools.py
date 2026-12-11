"""The page the agent works on, and the tools it can call."""
import json
import pathlib
import subprocess

CHECKER = pathlib.Path(__file__).resolve().parent.parent / "checker" / "check.mjs"


class ToolError(Exception):
    """A tool call the agent made that could not be carried out."""


def _checker(request: dict) -> dict:
    out = subprocess.run(
        ["node", str(CHECKER)], input=json.dumps(request), capture_output=True, text=True, timeout=60, check=True
    )
    return json.loads(out.stdout)


class Page:
    def __init__(self, name: str, html: str):
        self.name = name
        self.html = html
        self.edits = 0

    def violations(self) -> list[dict]:
        return _checker({"op": "check", "html": self.html})["violations"]


TOOL_SPECS = [
    {
        "name": "read_page",
        "description": "Return the full HTML of the page being fixed.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "check_page",
        "description": "Run an axe-core WCAG 2.2 AA check on the current page. Returns a list of violations, each with rule, impact, selector and the element's HTML.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "replace_element",
        "description": "Replace exactly one element, found by a CSS selector, with new HTML (one element). Fails if the selector matches zero or several elements.",
        "parameters": {
            "type": "object",
            "properties": {
                "selector": {"type": "string", "description": "CSS selector matching exactly one element"},
                "html": {"type": "string", "description": "The replacement element's full outer HTML"},
            },
            "required": ["selector", "html"],
            "additionalProperties": False,
        },
    },
    {
        "name": "set_attribute",
        "description": "Set one attribute (for example lang, alt, aria-label) on exactly one element found by a CSS selector.",
        "parameters": {
            "type": "object",
            "properties": {
                "selector": {"type": "string", "description": "CSS selector matching exactly one element"},
                "name": {"type": "string"},
                "value": {"type": "string"},
            },
            "required": ["selector", "name", "value"],
            "additionalProperties": False,
        },
    },
    {
        "name": "finish",
        "description": "Call when the check is clean or nothing more can be fixed. Give a short summary of what changed.",
        "parameters": {
            "type": "object",
            "properties": {"summary": {"type": "string"}},
            "required": ["summary"],
            "additionalProperties": False,
        },
    },
]


def run_tool(page: Page, name: str, args: dict) -> str:
    """Run one tool and return its text result. Raises ToolError for a bad call."""
    if name == "read_page":
        return page.html
    if name == "check_page":
        return json.dumps(page.violations())
    if name == "replace_element":
        if not isinstance(args.get("selector"), str) or not isinstance(args.get("html"), str):
            raise ToolError("replace_element needs string arguments 'selector' and 'html'")
        res = _checker({"op": "patch", "html": page.html, "selector": args["selector"], "replacement": args["html"]})
        if "error" in res:
            raise ToolError(res["error"])
        page.html = res["html"]
        page.edits += 1
        return "replaced"
    if name == "set_attribute":
        if not all(isinstance(args.get(k), str) for k in ("selector", "name", "value")):
            raise ToolError("set_attribute needs string arguments 'selector', 'name' and 'value'")
        res = _checker({"op": "setattr", "html": page.html, "selector": args["selector"],
                        "name": args["name"], "value": args["value"]})
        if "error" in res:
            raise ToolError(res["error"])
        page.html = res["html"]
        page.edits += 1
        return "set"
    if name == "finish":
        return "done"
    raise ToolError(f"unknown tool {name}")
