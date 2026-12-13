from regression_gate import PROJECT
from regression_gate.cli import main


def test_project_registered() -> None:
    assert PROJECT.number == 6
    assert PROJECT.package == "regression_gate"


def test_cli_info(capsys) -> None:  # type: ignore[no-untyped-def]
    assert main(["info"]) == 0
    assert "regression_gate" in capsys.readouterr().out
