from shadow_eval import PROJECT
from shadow_eval.cli import main


def test_project_registered() -> None:
    assert PROJECT.number == 10
    assert PROJECT.package == "shadow_eval"


def test_cli_info(capsys) -> None:  # type: ignore[no-untyped-def]
    assert main(["info"]) == 0
    assert "shadow_eval" in capsys.readouterr().out
