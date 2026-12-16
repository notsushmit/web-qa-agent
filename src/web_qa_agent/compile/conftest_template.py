"""Fixtures shared by compiled tests. Written by `web-qa-agent compile`; edit the template in
web_qa_agent/compile/conftest_template.py instead of this copy."""

CONFTEST = '''"""Fixtures for compiled tests; written by web-qa-agent compile, not by hand."""

import os
from pathlib import Path

import pytest

from web_qa_agent.heal import Healer
from web_qa_agent.heal.guard import forbid_llm_calls
from web_qa_agent.worker.testdata import TestData, fresh_test_data

DEFAULT_URLS = {"buggy_shop": "http://localhost:8100", "juice_shop": "http://localhost:3000"}


@pytest.fixture(scope="session", autouse=True)
def no_llm_calls():
    """Compiled tests make no LLM calls unless HEAL_LLM=on; any attempt fails the run."""
    with forbid_llm_calls():
        yield


@pytest.fixture(scope="session")
def base_url():
    """Replaces pytest-base-url's fixture, which pytest 9 deprecates; tests use target_url."""
    return None


@pytest.fixture
def target_url(request) -> str:
    folder = Path(request.node.path).parent.name
    return os.environ.get("TARGET_URL", DEFAULT_URLS.get(folder, "")).rstrip("/")


@pytest.fixture
def data() -> TestData:
    """Fresh unique values per test run, so tests can run again without resetting the app."""
    return fresh_test_data()


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(item, call):
    report = yield
    setattr(item, f"rep_{report.when}", report)
    return report


@pytest.fixture
def h(page, request, output_path) -> Healer:
    healer = Healer.for_test(page, Path(request.node.path), Path(output_path))
    yield healer
    report = getattr(request.node, "rep_call", None)
    healer.finish(failed=report is None or report.failed)
'''
