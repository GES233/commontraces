"""What PyPI gets: the one file, with the repository's license beside it."""
import pathlib

CLI = pathlib.Path(__file__).resolve().parent.parent


def test_the_license_in_the_package_is_the_repositorys():
    assert (CLI / "LICENSE").read_text() == (CLI.parent / "LICENSE").read_text()


def test_the_version_is_written_once():
    text = (CLI / "pyproject.toml").read_text()
    assert 'dynamic = ["version"]' in text and "\nversion =" not in text
    assert 'path = "commontraces.py"' in text
