"""Unique values a story may need, derived from a seed so replays send identical prompts."""

import hashlib
import secrets
from dataclasses import asdict, dataclass

FIRST = ["Alex", "Jordan", "Sam", "Robin", "Morgan", "Casey", "Jamie", "Riley"]
LAST = ["Hartley", "Okafor", "Lindqvist", "Moreau", "Patel", "Kowalski", "Brennan", "Ishikawa"]


@dataclass(frozen=True)
class TestData:
    __test__ = False  # not a pytest test class, despite the name

    name: str
    email: str
    password: str
    address: str
    city: str
    postcode: str

    def as_dict(self) -> dict:
        return asdict(self)

    # Parts a story may use on their own. Properties, so prompts (as_dict) are unchanged.
    @property
    def first_name(self) -> str:
        return self.name.split()[0]

    @property
    def last_name(self) -> str:
        return self.name.split()[-1]

    @property
    def email_local(self) -> str:
        return self.email.split("@")[0]


# Fields whose values identify one run; addresses are fixed and stay literal.
REF_FIELDS = ("email", "name", "password", "email_local", "first_name", "last_name")


def value_template(value: str, data: TestData) -> str | None:
    """Describe a value in terms of the test data it came from, or None if it did not.

    Exact values become "{email}"; derived ones keep their literal parts, such as
    "{first_name} at home" or "{email_local}+2@example.com". Braces in the literal text are
    doubled, so the result is a valid str.format template.
    """
    parts = {field: getattr(data, field) for field in REF_FIELDS}
    template = value.replace("{", "{{").replace("}", "}}")
    found = False
    for field, text in sorted(parts.items(), key=lambda item: -len(item[1])):
        if len(text) >= 3 and text in template:
            template = template.replace(text, "{" + field + "}")
            found = True
    return template if found else None


def fresh_test_data() -> TestData:
    """Unique values for one run of a compiled test, so it can run again without a reset."""
    suffix = secrets.token_hex(4)
    first, last = FIRST[int(suffix[0], 16) % 8], LAST[int(suffix[1], 16) % 8]
    return TestData(
        name=f"{first} {last}",
        email=f"{first}.{last}.{suffix}@example.com".lower(),
        password=f"Qa-{suffix}-run-7x",
        address="12 Harbour Road",
        city="Bristol",
        postcode="BS1 4DJ",
    )


def make_test_data(story_id: str, seed: str = "0") -> TestData:
    digest = hashlib.sha256(f"{story_id}:{seed}".encode()).hexdigest()
    first, last = FIRST[int(digest[0:2], 16) % 8], LAST[int(digest[2:4], 16) % 8]
    return TestData(
        name=f"{first} {last}",
        email=f"{first}.{last}.{digest[4:10]}@example.com".lower(),
        password=f"Qa-{digest[10:18]}-7x",
        address="12 Harbour Road",
        city="Bristol",
        postcode="BS1 4DJ",
    )
