import pytest

from fle.eval.inspect.integration import eval_set as integration_eval_set
from fle.eval.inspect.sandbox import sandbox_eval_set
from fle.eval.tasks.task_definitions.lab_play.throughput_tasks import (
    THROUGHPUT_TASKS,
)


@pytest.mark.parametrize(
    "module",
    [integration_eval_set, sandbox_eval_set],
    ids=["integration", "sandbox"],
)
def test_every_throughput_task_has_an_inspect_definition(module) -> None:
    missing = [name for name in THROUGHPUT_TASKS if not hasattr(module, name)]

    assert missing == []


@pytest.mark.parametrize(
    "module",
    [integration_eval_set, sandbox_eval_set],
    ids=["integration", "sandbox"],
)
def test_throughput_task_targets_match_configured_quotas(module) -> None:
    for name, task_config in THROUGHPUT_TASKS.items():
        inspect_task = getattr(module, name)()
        sample = inspect_task.dataset[0]

        assert sample.target == str(task_config.quota), (
            f"{module.__name__}.{name} target {sample.target!r} != quota {task_config.quota}"
        )
        assert sample.metadata["expected_production_score"] == float(task_config.quota)
