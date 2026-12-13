from golden_dataset import PROJECT
from golden_dataset.cli import main


def test_project_registered() -> None:
    assert PROJECT.number == 1
    assert PROJECT.package == "golden_dataset"


def test_cli_info(capsys) -> None:  # type: ignore[no-untyped-def]
    assert main(["info"]) == 0
    assert "golden_dataset" in capsys.readouterr().out
