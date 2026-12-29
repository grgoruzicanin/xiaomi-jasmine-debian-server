import sys

import pytest

from phonectl import cli, seed, slots, update


@pytest.mark.parametrize("error", [slots.SlotError, slots.gpt.GptError, seed.SeedError])
def test_install_errors_still_have_cli_message(monkeypatch, tmp_path, error):
    bundle = tmp_path / "test.zip"
    bundle.touch()
    monkeypatch.setattr(sys, "argv", ["phonectl", "reinstall", str(bundle)])
    monkeypatch.setattr(cli.os, "geteuid", lambda: 0)

    def reject(path, settings):
        raise error("invalid bundle")

    monkeypatch.setattr(update, "install_system", reject)
    with pytest.raises(SystemExit, match="^phonectl: invalid bundle$"):
        cli.main()
