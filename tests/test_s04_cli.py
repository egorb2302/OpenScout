import json

import pytest

from scout import reindex as reindex_module
from tests.support import make_settings


def test_reindex_cli_dry_run_and_argument_errors(
    test_url: str,
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    settings = make_settings(test_url, storage_dir=tmp_path / "storage")
    monkeypatch.setattr(reindex_module, "Settings", lambda: settings)
    code = reindex_module.main(["--all", "--dry-run"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["dry_run"] is True
    assert payload["counts"] == {}
    assert payload["items"] == []
    with pytest.raises(SystemExit):
        reindex_module.main([])
    with pytest.raises(SystemExit):
        reindex_module.main(["--all", "--workspace", "270e6512-9585-5ca6-8403-da3ff8cf5ef9"])
