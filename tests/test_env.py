"""Tests for hsync_common.env."""

import os

import pytest
from pydantic import BaseModel, ValidationError, field_validator, model_validator

from hsync_common.env import describe_settings_error, load_env_file


class TestLoadEnvFileMissing:
    def test_raises_file_not_found(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_env_file(tmp_path / "nonexistent.env")


class TestLoadEnvFileBasic:
    def test_loads_key_value(self, tmp_path, monkeypatch):
        env_file = tmp_path / "test.env"
        env_file.write_text("TEST_VAR_UNIQUE=hello123\n")
        monkeypatch.delenv("TEST_VAR_UNIQUE", raising=False)
        load_env_file(env_file)
        assert os.environ.get("TEST_VAR_UNIQUE") == "hello123"
        monkeypatch.delenv("TEST_VAR_UNIQUE", raising=False)

    def test_ignores_comments(self, tmp_path, monkeypatch):
        env_file = tmp_path / "test.env"
        env_file.write_text("# This is a comment\nVAR_NO_COMMENT=yes\n")
        monkeypatch.delenv("VAR_NO_COMMENT", raising=False)
        load_env_file(env_file)
        assert os.environ.get("VAR_NO_COMMENT") == "yes"
        monkeypatch.delenv("VAR_NO_COMMENT", raising=False)

    def test_does_not_override_existing_env(self, tmp_path, monkeypatch):
        env_file = tmp_path / "test.env"
        env_file.write_text("EXISTING_VAR=from_file\n")
        monkeypatch.setenv("EXISTING_VAR", "from_env")
        load_env_file(env_file)
        assert os.environ.get("EXISTING_VAR") == "from_env"
        # monkeypatch ripristinerà automaticamente EXISTING_VAR al valore originale

    def test_accepts_path_object(self, tmp_path, monkeypatch):
        env_file = tmp_path / "test.env"
        env_file.write_text("PATH_OBJ_VAR=works\n")
        monkeypatch.delenv("PATH_OBJ_VAR", raising=False)
        load_env_file(env_file)
        assert os.environ.get("PATH_OBJ_VAR") == "works"
        monkeypatch.delenv("PATH_OBJ_VAR", raising=False)

    def test_accepts_string_path(self, tmp_path, monkeypatch):
        env_file = tmp_path / "test.env"
        env_file.write_text("STR_PATH_VAR=ok\n")
        monkeypatch.delenv("STR_PATH_VAR", raising=False)
        load_env_file(str(env_file))
        assert os.environ.get("STR_PATH_VAR") == "ok"
        monkeypatch.delenv("STR_PATH_VAR", raising=False)


class TestLoadEnvFileCallback:
    def test_on_loaded_callback_called(self, tmp_path, monkeypatch):
        env_file = tmp_path / "test.env"
        env_file.write_text("X=1\n")
        monkeypatch.delenv("X", raising=False)
        called = []
        load_env_file(env_file, on_loaded=lambda: called.append(True))
        assert called == [True]
        monkeypatch.delenv("X", raising=False)

    def test_on_loaded_not_called_when_none(self, tmp_path, monkeypatch):
        env_file = tmp_path / "test.env"
        env_file.write_text("Y=2\n")
        monkeypatch.delenv("Y", raising=False)
        load_env_file(env_file, on_loaded=None)
        assert os.environ.get("Y") == "2"

    def test_on_loaded_not_called_on_file_not_found(self, tmp_path):
        called = []
        with pytest.raises(FileNotFoundError):
            load_env_file(tmp_path / "missing.env", on_loaded=lambda: called.append(True))
        assert called == []


class TestLoadEnvFileEdgeCases:
    def test_empty_file(self, tmp_path, monkeypatch):
        env_file = tmp_path / "empty.env"
        env_file.write_text("")
        monkeypatch.setenv("EMPTY_FILE_KEEP", "unchanged")
        assert load_env_file(env_file) is None
        assert os.environ.get("EMPTY_FILE_KEEP") == "unchanged"

    def test_quoted_values(self, tmp_path, monkeypatch):
        env_file = tmp_path / "test.env"
        env_file.write_text('QUOTED_VAR="hello world"\n')
        monkeypatch.delenv("QUOTED_VAR", raising=False)
        load_env_file(env_file)
        assert os.environ.get("QUOTED_VAR") == "hello world"
        monkeypatch.delenv("QUOTED_VAR", raising=False)


class _Settings(BaseModel):
    port: int = 0
    limit: int | str = 0
    low: int = 0

    @field_validator("low")
    @classmethod
    def _check_low(cls, value: int) -> int:
        if value < 0:
            raise ValueError("HSYNC_LOW must not be negative")
        return value

    @model_validator(mode="after")
    def _check_relation(self):
        if self.port == 1:
            raise ValueError("HSYNC_PORT must exceed HSYNC_LOW")
        return self


def _settings_error(**values) -> ValidationError:
    with pytest.raises(ValidationError) as caught:
        _Settings(**values)
    return caught.value


class TestDescribeSettingsError:
    def test_every_invalid_variable_is_named_without_its_value(self):
        text = describe_settings_error(_settings_error(port="Zq7KEY", low="Wv8KEY"), "_Settings")
        assert text is not None
        reasons = text.split("; ")
        assert [reason.split(":")[0] for reason in reasons] == ["HSYNC_PORT", "HSYNC_LOW"]
        assert "KEY" not in text

    def test_a_union_member_is_not_part_of_the_variable_name(self):
        text = describe_settings_error(_settings_error(limit=[]), "_Settings")
        assert text is not None
        assert {reason.split(":")[0] for reason in text.split("; ")} == {"HSYNC_LIMIT"}

    def test_a_reason_that_names_its_variable_gets_no_prefix(self):
        error = _settings_error(low=-1)
        assert describe_settings_error(error, "_Settings") == "HSYNC_LOW must not be negative"
        error = _settings_error(port=1)
        assert describe_settings_error(error, "_Settings") == "HSYNC_PORT must exceed HSYNC_LOW"

    def test_other_errors_are_not_settings_errors(self):
        assert describe_settings_error(ValueError("x"), "_Settings") is None
        assert describe_settings_error(_settings_error(port="x"), "Settings") is None
