import json

from web_qa_agent.files import read_finished, write_json


def test_truncated_or_incomplete_files_count_as_not_finished(tmp_path):
    outcome = tmp_path / "flows" / "S02-F1" / "outcome.json"
    write_json(outcome, {"flow_id": "S02-F1", "verdict": "pass", "source": "agent"})
    required = ("flow_id", "verdict", "source")
    assert read_finished(outcome, required)["verdict"] == "pass"
    assert not list(outcome.parent.glob(".*.tmp"))  # the temporary file was renamed away

    text = outcome.read_text()
    outcome.write_text(text[: len(text) // 2])  # a crash mid-write
    assert read_finished(outcome, required) is None
    outcome.write_text(json.dumps({"flow_id": "S02-F1"}))  # complete JSON, missing keys
    assert read_finished(outcome, required) is None
    assert read_finished(tmp_path / "missing.json") is None
