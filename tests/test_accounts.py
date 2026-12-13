import pytest

from imap_mcp import accounts


def test_load_reads_fields_and_defaults(config):
    accts = {a.key: a for a in accounts.all_accounts()}
    assert set(accts) == {"alpha", "gmailish", "off"}

    alpha = accts["alpha"]
    assert alpha.email == "alpha@example.com"
    assert alpha.host == "imap.example.com"
    assert alpha.port == 1993
    assert alpha.password_env == "ALPHA_PW"
    assert alpha.enabled

    # defaults: port 993, label falls back to email, enabled true
    gmailish = accts["gmailish"]
    assert gmailish.port == 993
    assert gmailish.label == "beta@gmail.com"
    assert gmailish.enabled


def test_enabled_accounts_skips_disabled(config):
    assert [a.key for a in accounts.enabled_accounts()] == ["alpha", "gmailish"]


def test_get_account_unknown_key(config):
    with pytest.raises(KeyError, match="unknown account 'nope'"):
        accounts.get_account("nope")


def test_password_from_env(config, monkeypatch):
    alpha = accounts.get_account("alpha")
    assert alpha.password() is None
    monkeypatch.setenv("ALPHA_PW", "hunter2")
    assert alpha.password() == "hunter2"
    monkeypatch.setenv("ALPHA_PW", "")
    assert alpha.password() is None  # empty counts as unset


def test_missing_config_error_mentions_example(monkeypatch, tmp_path):
    monkeypatch.setenv("IMAP_MCP_ACCOUNTS", str(tmp_path / "nope.toml"))
    accounts._load.cache_clear()
    try:
        with pytest.raises(FileNotFoundError, match="accounts.example.toml"):
            accounts.all_accounts()
    finally:
        accounts._load.cache_clear()


def test_example_config_is_loadable(monkeypatch):
    example = accounts.DEFAULT_CONFIG_PATH.parent / "accounts.example.toml"
    monkeypatch.setenv("IMAP_MCP_ACCOUNTS", str(example))
    accounts._load.cache_clear()
    try:
        accts = accounts.all_accounts()
        assert accts, "example config should define at least one account"
        assert all(a.password_env for a in accts)
    finally:
        accounts._load.cache_clear()


@pytest.fixture
def no_override(monkeypatch, tmp_path):
    """No IMAP_MCP_ACCOUNTS, an installed-style default path that does not
    exist, and a temporary home for the user config."""
    monkeypatch.delenv("IMAP_MCP_ACCOUNTS", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(
        accounts, "DEFAULT_CONFIG_PATH", tmp_path / "site-packages" / "accounts.toml"
    )
    monkeypatch.setattr(accounts.Path, "home", lambda: tmp_path / "home")
    accounts._load.cache_clear()
    yield tmp_path
    accounts._load.cache_clear()


def test_installed_falls_back_to_user_config(no_override):
    assert accounts.config_path() == no_override / "home/.config/imap-mcp/accounts.toml"


def test_xdg_config_home_is_honored(no_override, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(no_override / "xdg"))
    assert accounts.config_path() == no_override / "xdg/imap-mcp/accounts.toml"


def test_relative_xdg_config_home_is_ignored(no_override, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative/dir")
    assert accounts.config_path() == no_override / "home/.config/imap-mcp/accounts.toml"


def test_clone_config_wins_when_present(no_override):
    accounts.DEFAULT_CONFIG_PATH.parent.mkdir(parents=True)
    accounts.DEFAULT_CONFIG_PATH.write_text("")
    user = accounts.user_config_path()
    user.parent.mkdir(parents=True)
    user.write_text("")
    assert accounts.config_path() == accounts.DEFAULT_CONFIG_PATH


def test_user_config_is_loaded(no_override):
    user = accounts.user_config_path()
    user.parent.mkdir(parents=True)
    user.write_text(
        '[[account]]\nkey = "home"\nemail = "me@example.com"\n'
        'host = "imap.example.com"\npassword_env = "HOME_PW"\n'
    )
    assert [a.key for a in accounts.all_accounts()] == ["home"]


def test_override_expands_home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("IMAP_MCP_ACCOUNTS", "~/accounts.toml")
    assert accounts.config_path() == tmp_path / "accounts.toml"


def test_missing_config_names_every_place_looked(no_override):
    with pytest.raises(FileNotFoundError) as err:
        accounts.all_accounts()
    msg = str(err.value)
    assert str(accounts.DEFAULT_CONFIG_PATH) in msg
    assert str(accounts.user_config_path()) in msg
    assert "IMAP_MCP_ACCOUNTS" in msg


def test_missing_override_says_which_variable(monkeypatch, tmp_path):
    monkeypatch.setenv("IMAP_MCP_ACCOUNTS", str(tmp_path / "nope.toml"))
    accounts._load.cache_clear()
    try:
        with pytest.raises(FileNotFoundError, match="IMAP_MCP_ACCOUNTS points at"):
            accounts.all_accounts()
    finally:
        accounts._load.cache_clear()
