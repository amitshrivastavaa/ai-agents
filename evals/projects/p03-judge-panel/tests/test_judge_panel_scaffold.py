from judge_panel import PROJECT
from judge_panel.cli import main


def test_project_registered() -> None:
    assert PROJECT.number == 3
    assert PROJECT.package == "judge_panel"


def test_cli_info(capsys) -> None:  # type: ignore[no-untyped-def]
    assert main(["info"]) == 0
    assert "judge_panel" in capsys.readouterr().out
