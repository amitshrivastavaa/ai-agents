from finops_pareto import PROJECT
from finops_pareto.cli import main


def test_project_registered() -> None:
    assert PROJECT.number == 9
    assert PROJECT.package == "finops_pareto"


def test_cli_info(capsys) -> None:  # type: ignore[no-untyped-def]
    assert main(["info"]) == 0
    assert "finops_pareto" in capsys.readouterr().out
