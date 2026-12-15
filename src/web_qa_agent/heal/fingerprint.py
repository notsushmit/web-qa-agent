"""Describe an element with facts that survive a reload, to find it again after a UI change.

Recorded: role, accessible name, the original `within`, label and placeholder, nearest landmark
and heading, visible text, index among same-role elements (page-wide and inside its landmark),
tag name and how strong the original locator was. Never ids made at runtime or coordinates.
"""

import re

from playwright.sync_api import ElementHandle, Locator, Page

DESCRIBE_JS = """
(el) => {
  const implicit = {NAV: 'navigation', MAIN: 'main', HEADER: 'banner', FOOTER: 'contentinfo',
    ASIDE: 'complementary', FORM: 'form', DIALOG: 'dialog', SECTION: 'region'};
  const landmarks = new Set(['banner', 'navigation', 'main', 'contentinfo', 'complementary',
    'form', 'region', 'search', 'dialog', 'alertdialog']);
  const clean = (text) => (text || '').replace(/\\s+/g, ' ').trim();
  let landmark = null;
  for (let node = el.parentElement; node; node = node.parentElement) {
    const role = node.getAttribute('role') || implicit[node.tagName];
    if (role && landmarks.has(role)) {
      landmark = {role, name: clean(node.getAttribute('aria-label'))};
      break;
    }
  }
  let heading = '';
  for (const h of document.querySelectorAll('h1,h2,h3,h4,h5,h6,[role=heading]')) {
    if (h === el) continue;
    const before = h.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING;
    if (before) heading = clean(h.innerText);
    else break;
  }
  const field = ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName);
  const labels = el.labels ? Array.from(el.labels).map(l => clean(l.innerText)).join(' ') : '';
  return {
    tag: el.tagName.toLowerCase(),
    label: labels || clean(el.getAttribute('aria-label')),
    placeholder: clean(el.getAttribute('placeholder')),
    // Form fields hold whatever was typed, which changes every run: no text for them.
    text: field ? '' : clean(el.innerText).slice(0, 80),
    landmark,
    heading: heading.slice(0, 80),
  };
}
"""
NAME = re.compile(r'^-?\s*\S+\s+"((?:[^"\\]|\\.)*)"')


def accessible_name(handle_locator: Locator) -> str:
    try:
        first = handle_locator.aria_snapshot(timeout=2000).splitlines()[0]
    except Exception:  # noqa: BLE001 - detached or unsupported elements have no name to read
        return ""
    match = NAME.match(first)
    return match.group(1).replace('\\"', '"') if match else ""


def same(a: ElementHandle, b: ElementHandle) -> bool:
    return bool(a.evaluate("(x, y) => x === y", b))


def describe(page: Page, role: str, locator: Locator, peers: list[ElementHandle] | None = None):
    """Facts about the one element `locator` points at."""
    handle = locator.element_handle()
    facts = handle.evaluate(DESCRIBE_JS)
    peers = peers if peers is not None else page.get_by_role(role).element_handles()
    page_index = next((i for i, peer in enumerate(peers) if same(peer, handle)), -1)
    in_landmark = [p for p in peers if p.evaluate(DESCRIBE_JS)["landmark"] == facts["landmark"]]
    landmark_index = next((i for i, peer in enumerate(in_landmark) if same(peer, handle)), -1)
    return {
        "role": role,
        "name": accessible_name(locator),
        **facts,
        "index_on_page": page_index,
        "index_in_landmark": landmark_index,
    }


def fingerprint(locator: Locator, step: dict | None = None) -> dict:
    """Fingerprint of the element a compiled step's locator resolves to."""
    page = locator.page
    recorded = (step or {}).get("locator") or {}
    role = recorded.get("role") or locator.evaluate("el => el.getAttribute('role') || ''")
    print_ = describe(page, role, locator.first)
    print_["within"] = recorded.get("within")
    print_["role_only"] = bool(recorded.get("role_only") or not recorded.get("name"))
    print_["has_text_container"] = bool((recorded.get("within") or {}).get("has_text"))
    return print_
