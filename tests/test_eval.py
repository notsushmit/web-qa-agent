"""Eval harness: ground truth, campaign plan and metrics, with no browser and no model."""

from web_qa_agent.eval.truth import load_flags, steps_broken_by


def test_cosmetic_flags_list_the_compiled_steps_their_pattern_finds():
    """Keeps ground_truth.yaml honest when the compiled tests are regenerated."""
    for flag in load_flags().values():
        if flag.type == "cosmetic":
            assert steps_broken_by(flag) == flag.compiled, flag.id


def test_bugs_name_criteria_of_their_own_stories():
    flags = load_flags()
    for flag in flags.values():
        if flag.type == "bug":
            assert set(flag.criteria) == set(flag.stories), flag.id
    assert flags["B05"].matches("S02", [2]) and not flags["B05"].matches("S02", [4])
    assert flags["B09"].matches("S06", [4])  # no criteria listed: any criterion of the story
    assert not flags["B01"].matches("S04", [1])
