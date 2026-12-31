from redteam_fuzzer import PROJECT
from redteam_fuzzer.cli import main


def test_project_registered() -> None:
    assert PROJECT.number == 7
    assert PROJECT.package == "redteam_fuzzer"


def test_cli_info(capsys) -> None:  # type: ignore[no-untyped-def]
    assert main(["info"]) == 0
    assert "redteam_fuzzer" in capsys.readouterr().out
