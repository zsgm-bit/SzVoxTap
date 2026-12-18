# -*- coding: utf-8 -*-
"""CLI 引擎管理 / 自检：全部使用临时配置目录与本地文件，不联网、不连 BLE。"""
from __future__ import annotations

import json
import sys

import pytest

from voxtap_win import asr, cli, engine_config


def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("VOXTAP_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("VOX_ASR_ENGINE_MODULE", raising=False)
    monkeypatch.delenv("VOX_ASR_URL", raising=False)


def test_engine_argument_accepts_custom_and_unknown_names():
    """--engine 不再受 argparse choices 限制，运行时才由 create_engine 判断。"""
    assert cli.build_parser().parse_args(["--engine", "custom:eng_1234"]).engine \
        == "custom:eng_1234"
    assert cli.build_parser().parse_args(["--engine", "auto"]).engine == "auto"
    assert cli.build_parser().parse_args(["--engine", "my_engine"]).engine \
        == "my_engine"


def test_list_engines_cli(tmp_path, monkeypatch, capsys):
    _isolate(tmp_path, monkeypatch)
    engine_config.upsert_engine({
        "name": "自建 Whisper", "type": "openai", "url": "http://127.0.0.1:9/v1",
    })

    assert cli.main(["--list-engines"]) == 0
    out = capsys.readouterr().out
    assert "doubao_api" in out          # 内置
    assert "自建 Whisper" in out        # 自定义名称
    assert "type=openai" in out         # 类型
    assert "id=eng_" in out             # id
    assert "id=" in out


def test_engine_crud_cli_preserves_unspecified_fields(tmp_path, monkeypatch, capsys):
    _isolate(tmp_path, monkeypatch)

    assert cli.main([
        "--engine-add", "本地识别", "--engine-type", "local",
        "--command", sys.executable, "--args", "-m asr_tool {audio}",
    ]) == 0
    engines = engine_config.load_engines()
    assert len(engines) == 1
    eid = engines[0]["id"]
    assert engines[0]["args"] == ["-m", "asr_tool", "{audio}"]
    assert "已新增" in capsys.readouterr().out

    # 编辑只覆盖 model：command / args 必须保留
    assert cli.main(["--engine-edit", eid, "--model", "m1"]) == 0
    saved = engine_config.find_engine(eid)
    assert saved["model"] == "m1"
    assert saved["command"] == sys.executable
    assert saved["args"] == ["-m", "asr_tool", "{audio}"]
    assert "已更新" in capsys.readouterr().out

    assert cli.main(["--engine-delete", eid]) == 0
    assert engine_config.find_engine(eid) is None
    assert cli.main(["--engine-delete", eid]) == 1   # 重复删除报错退出 1


def test_engine_add_requires_type_and_valid_fields(tmp_path, monkeypatch, capsys):
    _isolate(tmp_path, monkeypatch)
    assert cli.main(["--engine-add", "没有类型"]) == 1
    assert "--engine-type" in capsys.readouterr().out
    assert cli.main(["--engine-add", "坏配置", "--engine-type", "openai"]) == 1
    assert "URL" in capsys.readouterr().out
    assert engine_config.load_engines() == []


def test_check_engine_cli_custom_ready_and_missing(tmp_path, monkeypatch, capsys):
    _isolate(tmp_path, monkeypatch)
    # CI / 精简环境没有 libopus：只测自检逻辑本身，不依赖本机动态库
    monkeypatch.setattr(cli, "_find_opus_readonly", lambda: (True, "opus.dll"))
    cfg = engine_config.upsert_engine({
        "name": "远端转写", "type": "openai",
        "url": "http://127.0.0.1:9/v1", "token": "secret-should-not-be-printed",
    })

    assert cli.main(["--check-engine", "--engine", "custom:" + cfg["id"]]) == 0
    out = capsys.readouterr().out
    assert "最终后端" in out and "远端转写" in out
    assert "libopus" in out and "engines.json" in out
    assert "secret-should-not-be-printed" not in out  # 不泄露密钥
    assert "就绪" in out

    assert cli.main(["--check-engine", "--engine", "custom:eng_missing"]) == 1
    assert "自定义引擎不存在" in capsys.readouterr().out


def test_check_engine_default_error_is_actionable(tmp_path, monkeypatch, capsys):
    _isolate(tmp_path, monkeypatch)
    monkeypatch.setattr(asr, "upstream_available", lambda: False)

    assert cli.main(["--check-engine", "--engine", "doubao_api"]) == 1
    out = capsys.readouterr().out
    assert "--check-engine" in out
    assert "编辑引擎" in out
    assert "未就绪" in out


def test_test_engine_cli_local_is_offline(tmp_path, monkeypatch, capsys):
    _isolate(tmp_path, monkeypatch)
    cfg = engine_config.upsert_engine({
        "name": "本地命令", "type": "local", "command": sys.executable,
    })
    assert cli.main(["--test-engine", "--engine", "custom:" + cfg["id"]]) == 0
    assert "测试：通过" in capsys.readouterr().out


def test_auto_engine_resolution(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    monkeypatch.setattr(asr, "upstream_available", lambda: False)

    # 无 GUI 选择、无上游：明确报错并给出 CLI / GUI 排查路径
    with pytest.raises(asr.AsrError) as exc:
        asr.create_engine("auto")
    assert "--check-engine" in str(exc.value)
    assert "GUI" in str(exc.value)

    # GUI 选中的自定义引擎优先
    cfg = engine_config.upsert_engine({
        "name": "GUI 选择", "type": "openai", "url": "http://127.0.0.1:9/v1",
    })
    (tmp_path / "ui.json").write_text(
        json.dumps({"engine": "custom:" + cfg["id"]}), encoding="utf-8")
    assert asr.resolve_auto_engine() == "custom:" + cfg["id"]

    # GUI 选中的已编辑内置引擎优先
    engine_config.save_builtin_config("doubao_api", {
        "protocol": "openai", "url": "http://127.0.0.1:9/v1",
    })
    (tmp_path / "ui.json").write_text(
        json.dumps({"engine": "doubao_api"}), encoding="utf-8")
    assert asr.resolve_auto_engine() == "doubao_api"

    # 没有可用选择时，上游默认引擎兜底（本地 SDK 优先于云端 API）
    (tmp_path / "ui.json").write_text(json.dumps({}), encoding="utf-8")
    monkeypatch.setattr(asr, "upstream_available", lambda: True)
    upstream = tmp_path / "upstream_app"
    upstream.mkdir()
    monkeypatch.setattr(asr, "UPSTREAM_APP", upstream)
    # CI 上没有 third_party/DoubaoVoiceIME：缺 voice_ime.py 时回退云端 API
    assert asr.resolve_auto_engine() == "doubao_api"
    # 有本地 SDK（voice_ime.py）时必须优先选它
    (upstream / "voice_ime.py").write_text("# local sdk stub\n", encoding="utf-8")
    assert asr.resolve_auto_engine() == "doubao_sdk"
