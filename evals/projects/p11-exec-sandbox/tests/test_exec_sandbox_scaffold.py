from exec_sandbox import PROJECT
from exec_sandbox.cli import main


def test_project_registered() -> None:
    assert PROJECT.number == 11
    assert PROJECT.package == "exec_sandbox"


def test_cli_info(capsys) -> None:  # type: ignore[no-untyped-def]
    assert main(["info"]) == 0
    assert "exec_sandbox" in capsys.readouterr().out
