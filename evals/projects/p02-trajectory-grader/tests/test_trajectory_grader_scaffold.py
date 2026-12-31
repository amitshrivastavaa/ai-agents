from trajectory_grader import PROJECT
from trajectory_grader.cli import main


def test_project_registered() -> None:
    assert PROJECT.number == 2
    assert PROJECT.package == "trajectory_grader"


def test_cli_info(capsys) -> None:  # type: ignore[no-untyped-def]
    assert main(["info"]) == 0
    assert "trajectory_grader" in capsys.readouterr().out
