from version import app_version, read_build


def test_app_version_no_file(tmp_path):
    assert app_version(tmp_path / "VERSION") == "2.2.dev"


def test_app_version_build(tmp_path):
    path = tmp_path / "VERSION"
    path.write_text("253\n", encoding="utf-8")
    assert app_version(path) == "2.2.253"


def test_app_version_garbage(tmp_path):
    path = tmp_path / "VERSION"
    path.write_text("abc", encoding="utf-8")
    assert read_build(path) is None
    assert app_version(path) == "2.2.dev"
