from memory_eval import PROJECT
from memory_eval.cli import main


def test_project_registered() -> None:
    assert PROJECT.number == 5
    assert PROJECT.package == "memory_eval"


def test_cli_info(capsys) -> None:  # type: ignore[no-untyped-def]
    assert main(["info"]) == 0
    assert "memory_eval" in capsys.readouterr().out
