from framework_teardown import PROJECT
from framework_teardown.cli import main


def test_project_registered() -> None:
    assert PROJECT.number == 12
    assert PROJECT.package == "framework_teardown"


def test_cli_info(capsys) -> None:  # type: ignore[no-untyped-def]
    assert main(["info"]) == 0
    assert "framework_teardown" in capsys.readouterr().out
