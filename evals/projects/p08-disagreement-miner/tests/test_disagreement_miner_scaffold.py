from disagreement_miner import PROJECT
from disagreement_miner.cli import main


def test_project_registered() -> None:
    assert PROJECT.number == 8
    assert PROJECT.package == "disagreement_miner"


def test_cli_info(capsys) -> None:  # type: ignore[no-untyped-def]
    assert main(["info"]) == 0
    assert "disagreement_miner" in capsys.readouterr().out
