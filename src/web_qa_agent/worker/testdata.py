"""Unique values a story may need, derived from a seed so replays send identical prompts."""

import hashlib
from dataclasses import asdict, dataclass

FIRST = ["Alex", "Jordan", "Sam", "Robin", "Morgan", "Casey", "Jamie", "Riley"]
LAST = ["Hartley", "Okafor", "Lindqvist", "Moreau", "Patel", "Kowalski", "Brennan", "Ishikawa"]


@dataclass(frozen=True)
class TestData:
    name: str
    email: str
    password: str
    address: str
    city: str
    postcode: str

    def as_dict(self) -> dict:
        return asdict(self)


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
