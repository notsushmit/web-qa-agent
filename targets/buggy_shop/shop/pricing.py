"""Delivery and discount rules. All amounts are in pence."""

from dataclasses import dataclass

FREE_DELIVERY_FROM = 5000
DELIVERY = {"standard": 395, "express": 795}
SAVE5_MINIMUM = 3000


@dataclass
class Totals:
    items: int
    discount: int
    delivery: int

    @property
    def total(self) -> int:
        return self.items - self.discount + self.delivery


def coupon_problem(code: str, items: int, has_ordered: bool) -> str | None:
    """Return why a code cannot be used, or None if it can."""
    if code == "WELCOME10":
        return "WELCOME10 is for first orders only." if has_ordered else None
    if code == "SAVE5":
        return None if items >= SAVE5_MINIMUM else "SAVE5 needs a basket of £30.00 or more."
    return "That code isn't recognised."


def discount_for(
    codes: str | None, lines: list[tuple[int, int]], has_ordered: bool, per_line: bool = False
) -> int:
    """codes is one code, or several joined by commas. lines is (unit price, quantity)."""
    items = sum(price * qty for price, qty in lines)
    base = sum(price for price, _ in lines) if per_line else items
    discount = 0
    for code in (codes or "").split(","):
        if code and not coupon_problem(code, items, has_ordered):
            discount += (base + 5) // 10 if code == "WELCOME10" else 500
    return discount


def delivery_for(method: str, after_discount: int) -> int:
    if method == "standard" and after_discount >= FREE_DELIVERY_FROM:
        return 0
    return DELIVERY[method]


def totals(
    code: str | None,
    lines: list[tuple[int, int]],
    method: str,
    has_ordered: bool,
    per_line: bool = False,
) -> Totals:
    items = sum(price * qty for price, qty in lines)
    discount = discount_for(code, lines, has_ordered, per_line)
    return Totals(items, discount, delivery_for(method, items - discount))
