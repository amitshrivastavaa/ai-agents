from chaos_harness import PROJECT
from chaos_harness.cli import main


def test_project_registered() -> None:
    assert PROJECT.number == 4
    assert PROJECT.package == "chaos_harness"


def test_cli_info(capsys) -> None:  # type: ignore[no-untyped-def]
    assert main(["info"]) == 0
    assert "chaos_harness" in capsys.readouterr().out
