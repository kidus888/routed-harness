import pytest

from scripts.draw_tuning import draw, task_ids


def test_task_ids_lists_task_folders_sorted(tmp_path):
    for name in ("b__repo-2", "a__repo-1"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "task.toml").write_text("")
    (tmp_path / "not-a-task").mkdir()
    assert task_ids(tmp_path) == ["a__repo-1", "b__repo-2"]


def test_draw_is_reproducible_and_without_repeats():
    ids = [f"t{i}" for i in range(100)]
    first = draw(ids, 20261210, 20)
    assert first == draw(ids, 20261210, 20) and len(set(first)) == 20
    assert first != draw(ids, 1, 20)


def test_draw_refuses_more_than_the_listing():
    with pytest.raises(ValueError):
        draw(["a"], 1, 2)
