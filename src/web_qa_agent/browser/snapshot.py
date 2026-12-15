"""Shrink an aria snapshot to a token budget while keeping what the model needs to act."""

import re
from dataclasses import dataclass, field

from web_qa_agent.llm.tokens import estimate_tokens

INTERACTIVE = {
    "button",
    "link",
    "textbox",
    "searchbox",
    "checkbox",
    "radio",
    "combobox",
    "option",
    "spinbutton",
    "slider",
    "switch",
    "tab",
    "menuitem",
    "menuitemcheckbox",
    "menuitemradio",
    "listbox",
    "treeitem",
    "gridcell",
}
KEEP = INTERACTIVE | {
    "heading",
    "dialog",
    "alertdialog",
    "alert",
    "status",
    "main",
    "navigation",
    "banner",
    "contentinfo",
    "form",
    "region",
    "search",
    "table",
    "row",
    "columnheader",
    "rowheader",
    "cell",
    "list",
    "listitem",
    "group",
    "img",
}
TEXT_LIMIT = 100
LINE = re.compile(r"^(\s*)- (.*)$")


@dataclass
class Node:
    text: str
    children: list["Node"] = field(default_factory=list)

    @property
    def role(self) -> str:
        return re.split(r'[\s:"\[]', self.text, maxsplit=1)[0]


@dataclass
class TrimResult:
    text: str
    tokens: int
    original_tokens: int
    steps: list[str]


def parse(snapshot: str) -> list[Node]:
    root = Node("root")
    stack: list[tuple[int, Node]] = [(-1, root)]
    for raw in snapshot.splitlines():
        match = LINE.match(raw)
        if not match:  # continuation of a multi-line value; attach to the last node
            if stack[-1][1] is not root:
                stack[-1][1].text += " " + raw.strip()
            continue
        indent, body = len(match.group(1)), match.group(2)
        while stack[-1][0] >= indent:
            stack.pop()
        node = Node(body)
        stack[-1][1].children.append(node)
        stack.append((indent, node))
    return root.children


def render(nodes: list[Node], depth: int = 0) -> list[str]:
    lines = []
    for node in nodes:
        text = node.text
        if not node.children and text.endswith(":"):
            text = text[:-1]
        lines.append(f"{'  ' * depth}- {text}")
        lines.extend(render(node.children, depth + 1))
    return lines


def _clean(nodes: list[Node]) -> list[Node]:
    """Drop link targets and shorten long text, everywhere."""
    kept = []
    for node in nodes:
        if node.text.startswith("/url:"):
            continue
        if len(node.text) > TEXT_LIMIT:
            node.text = node.text[:TEXT_LIMIT].rstrip() + "…"
        node.children = _clean(node.children)
        kept.append(node)
    return kept


def _collapse(nodes: list[Node], keep: int) -> int:
    """Shorten runs of same-role siblings to the first `keep`. Returns items hidden."""
    hidden = 0
    for node in nodes:
        hidden += _collapse(node.children, keep)
        roles = [child.role for child in node.children]
        if len(roles) > keep and len(set(roles)) == 1:
            extra = len(roles) - keep
            node.children = node.children[:keep] + [
                Node(f"text: ({extra} more {roles[0]} not shown)")
            ]
            hidden += extra
    return hidden


def _drop_plain_text(nodes: list[Node]) -> bool:
    """Remove the last leaf that is neither interactive nor structural. False if none left."""
    for node in reversed(nodes):
        if _drop_plain_text(node.children):
            return True
    for index in range(len(nodes) - 1, -1, -1):
        node = nodes[index]
        if not node.children and node.role not in KEEP and "more" not in node.text:
            del nodes[index]
            return True
    return False


def trim_snapshot(snapshot: str, budget: int) -> TrimResult:
    original = estimate_tokens(snapshot)
    nodes, steps = _clean(parse(snapshot)), []

    def size() -> int:
        return estimate_tokens("\n".join(render(nodes)))

    if size() > budget:
        for keep in (10, 6, 3):
            hidden = _collapse(nodes, keep)
            if hidden:
                steps.append(f"collapsed lists to {keep} items ({hidden} hidden)")
            if size() <= budget:
                break
    dropped = 0
    while size() > budget and _drop_plain_text(nodes):
        dropped += 1
    if dropped:
        steps.append(f"dropped {dropped} plain text lines")
    lines = render(nodes)
    if estimate_tokens("\n".join(lines)) > budget:
        kept, used = [], 0
        for line in lines:
            used += estimate_tokens(line + "\n")
            if used > budget - 20:
                break
            kept.append(line)
        steps.append(f"cut {len(lines) - len(kept)} lines at the end")
        lines = kept + [f"- text: ({len(lines) - len(kept)} more lines not shown)"]
    text = "\n".join(lines)
    return TrimResult(text, estimate_tokens(text), original, steps)
