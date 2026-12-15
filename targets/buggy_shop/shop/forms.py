"""Validation for the checkout and registration forms."""

import re

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
POSTCODE = re.compile(r"^[A-Z]{1,2}\d[A-Z\d]? ?\d[A-Z]{2}$", re.IGNORECASE)


def checkout_errors(data: dict[str, str], loose_email: bool = False) -> dict[str, str]:
    required = {
        "name": "Enter your full name.",
        "email": "Enter your email address.",
        "address": "Enter your address.",
        "city": "Enter your town or city.",
        "postcode": "Enter your postcode.",
    }
    errors = {field: message for field, message in required.items() if not data[field]}
    if data["email"] and not (EMAIL.match(data["email"]) or (loose_email and "@" in data["email"])):
        errors["email"] = "Enter a valid email address, like name@example.com."
    if data["postcode"] and not POSTCODE.match(data["postcode"]):
        errors["postcode"] = "Enter a valid UK postcode, like BS1 4DJ."
    return errors


def register_errors(data: dict[str, str]) -> dict[str, str]:
    errors = {}
    if not data["name"]:
        errors["name"] = "Enter your name."
    if not EMAIL.match(data["email"]):
        errors["email"] = "Enter a valid email address, like name@example.com."
    if len(data["password"]) < 8:
        errors["password"] = "Use at least 8 characters."
    if data["password"] != data["confirm"]:
        errors["confirm"] = "The passwords don't match."
    return errors
