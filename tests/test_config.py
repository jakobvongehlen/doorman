"""doorman.yaml is checked when it is loaded: a key Doorman doesn't know (a typo) or a value of the wrong
shape stops it with the name of the key, since running on would quietly drop the setting. A misspelled
`owner_allow_cidrs` would otherwise leave the owner app open to the agent's network."""

import re
from pathlib import Path

import pytest
from doorman import admin, config
from doorman.admin import EXAMPLE


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "doorman.yaml"
    path.write_text("data_dir: ./data\n" + text)
    return path


def test_a_misspelled_setting_stops_doorman_and_names_the_one_it_takes_it_for(tmp_path):
    path = _write(tmp_path, "owner_allow_cidr: [127.0.0.0/8]\n")
    with pytest.raises(config.ConfigError, match="owner_allow_cidr") as exc:
        config.load(path)
    assert "owner_allow_cidrs" in str(exc.value)  # did you mean
    with pytest.raises(SystemExit, match="refusing to start: .*owner_allow_cidr"):
        admin.main(["--config", str(path), "plugins"])


def test_every_unknown_setting_is_named_at_once(tmp_path):
    path = _write(tmp_path, "honeytoken: [CANARY-1]\nplugin_sandbox_override: {uu: false}\n")
    with pytest.raises(config.ConfigError) as exc:
        config.load(path)
    assert "honeytoken" in str(exc.value) and "plugin_sandbox_override" in str(exc.value)


def test_a_misspelled_setting_inside_a_section_stops_doorman_too(tmp_path):
    path = _write(tmp_path, "backup:\n  dir: /backups\n  copy_comand: rclone copy {path} offsite\n")
    with pytest.raises(config.ConfigError, match=r"backup\.copy_comand") as exc:
        config.load(path)
    assert "copy_command" in str(exc.value)


def test_a_setting_of_the_wrong_shape_stops_doorman(tmp_path):
    # a network written without the brackets is a string, which would be read one character at a time
    with pytest.raises(config.ConfigError, match="owner_allow_cidrs.*list"):
        config.load(_write(tmp_path, "owner_allow_cidrs: 127.0.0.0/8\n"))
    with pytest.raises(config.ConfigError, match="owner_allow_cidrs.*not-a-network"):
        config.load(_write(tmp_path, "owner_allow_cidrs: [not-a-network]\n"))
    with pytest.raises(config.ConfigError, match="backup.*section"):
        config.load(_write(tmp_path, "backup: /backups\n"))
    with pytest.raises(config.ConfigError, match="isn't valid YAML"):
        config.load(_write(tmp_path, "backup: {dir: /backups\n"))


def test_no_setting_the_example_config_shows_is_taken_for_a_typo(tmp_path):
    """The example file is the documentation of the settings: none of the ones it shows, commented out or
    not, may stop Doorman."""
    text = EXAMPLE.read_text()
    config.load(_write(tmp_path, text.replace("data_dir: ./data", "", 1)))
    commented = set(re.findall(r"^# ([a-z_]+):", text, re.M))
    assert {"guard", "spotlight", "pseudonymize", "semantic", "trust", "health", "agent_setup",
            "plugin_paths", "plugin_sandbox_overrides"} <= commented
    config.load(_write(tmp_path, "".join(f"{key}:\n" for key in sorted(commented))))  # each one, left empty


def test_settings_the_code_reads_without_a_default_pass(tmp_path):
    config.load(_write(tmp_path, "search_index: {upkeep_seconds: 30}\nsemantic: {enabled: false}\n"
                                 "agent_setup: false\nguard: {threshold: 0.4}\n"))


def test_the_removed_network_watchs_section_is_skipped_with_a_warning(tmp_path, caplog):
    """A doorman.yaml copied from an older example file still has `egress:`: Doorman starts without it."""
    path = _write(tmp_path, "egress:\n  match_hours: 24\n  categories: {exfil_upload: true}\nhoneytokens: [CANARY-1]\n")
    loaded = config.load(path)
    assert "egress" not in loaded and loaded["honeytokens"] == ["CANARY-1"]
    assert "`egress` is skipped" in caplog.text
