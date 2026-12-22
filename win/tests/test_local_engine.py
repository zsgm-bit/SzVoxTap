# -*- coding: utf-8 -*-
"""本地离线识别外挂插件宿主测试：挂载、配置读写、引擎加载、引导安装流程。"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from voxtap_win import asr, local_engine


@pytest.fixture(autouse=True)
def isolated_plugins(tmp_path, monkeypatch):
    monkeypatch.setenv("VOXTAP_PLUGIN_DIR", str(tmp_path / "plugins"))
    return tmp_path


def test_ensure_plugin_copies_template_and_is_listed(isolated_plugins):
    assert local_engine.list_plugins() == []
    pdir = local_engine.ensure_plugin("sensevoice")
    assert (pdir / "manifest.json").is_file()
    assert (pdir / "engine.py").is_file()
    infos = local_engine.list_plugins()
    assert [i.id for i in infos] == ["sensevoice"]
    assert "SenseVoice" in infos[0].name
    assert local_engine.get_plugin("plugin:SenseVoice") is not None
    assert local_engine.engine_label("sensevoice").endswith("（本地插件）")


def test_config_roundtrip_and_normalization(isolated_plugins):
    local_engine.ensure_plugin("sensevoice")
    cfg = local_engine.save_config("sensevoice", {
        "model": "models/model.int8.onnx",
        "tokens": "models/tokens.txt",
        "threads": 99,
        "language": "zh",
        "use_itn": False,
        "unknown_future": 123,
    })
    assert cfg["threads"] == 16
    assert cfg["language"] == "zh"
    assert cfg["use_itn"] is False
    loaded = local_engine.load_config("sensevoice")
    assert loaded["model"] == "models/model.int8.onnx"
    # 路径解析：相对路径落到插件目录下
    resolved = local_engine.resolved_config("sensevoice")
    assert Path(resolved["model"]) == local_engine.plugin_root() / "sensevoice" / "models" / "model.int8.onnx"
    assert Path(resolved["runtime"]) == local_engine.plugin_root() / "sensevoice" / "runtime"
    # 未知的非法语言回退 auto
    local_engine.save_config("sensevoice", {"language": "klingon"})
    assert local_engine.load_config("sensevoice")["language"] == "auto"


def test_config_problems_reports_missing_parts(isolated_plugins):
    local_engine.ensure_plugin("sensevoice")
    problems = local_engine.config_problems("sensevoice")
    assert any("模型" in p for p in problems)
    assert any("tokens" in p for p in problems)
    assert any("sherpa_onnx" in p for p in problems)
    assert not local_engine.is_ready("sensevoice")


def test_create_engine_loads_third_party_plugin_and_asr_forwards(isolated_plugins):
    # 放一个假的第三方插件，验证完全由插件目录动态加载（不经 asr_backends）
    pdir = local_engine.plugin_root() / "demo"
    pdir.mkdir(parents=True)
    (pdir / "manifest.json").write_text(json.dumps({
        "id": "demo", "name": "Demo 本地插件", "version": "0.1", "engine": "engine.py",
    }), encoding="utf-8")
    (pdir / "engine.py").write_text(
        "class E:\n"
        "    def __init__(self, cfg, lang): self.cfg = cfg; self.lang = lang\n"
        "    def warmup(self): self.ready = True\n"
        "    def new_session(self, verbose, on_text): return None\n"
        "def create_engine(cfg, lang=''): return E(cfg, lang)\n", encoding="utf-8")
    local_engine.save_config("demo", {"model": "m.onnx", "threads": 3})
    engine = local_engine.create_engine("plugin:demo", "zh")
    assert engine.cfg["threads"] == 3
    engine.warmup()
    assert engine.ready is True
    # asr 转发同一插件
    engine2 = asr.create_engine("plugin:demo", "zh")
    assert isinstance(engine2, type(engine))


def test_create_engine_missing_plugin_raises(isolated_plugins):
    with pytest.raises(RuntimeError, match="不存在"):
        local_engine.create_engine("plugin:nope")


def test_wheel_matching_rules():
    cp = "cp%d%d" % local_engine.sys.version_info[:2]
    plat = "win_amd64" if local_engine._platform_tokens() == ["win_amd64"] else None
    assert local_engine._wheel_matches("sherpa_onnx-2.0.4-cp39-cp39-win_amd64.whl", "sherpa-onnx") is False or \
        local_engine._wheel_matches("sherpa_onnx-2.0.4-cp39-cp39-win_amd64.whl", "sherpa-onnx") is (cp == "cp39")
    if plat:
        assert local_engine._wheel_matches("sherpa_onnx-2.0.4-%s-%s-win_amd64.whl" % (cp, cp), "sherpa-onnx")
        assert local_engine._wheel_matches("numpy-2.3.4-%s-%s-win_amd64.whl" % (cp, cp), "numpy")
        assert not local_engine._wheel_matches("numpy-2.3.4-%s-%s-win32.whl" % (cp, cp), "numpy")
        assert not local_engine._wheel_matches("numpy-2.3.4-%s-%s-win_amd64.whl" % (cp, cp), "sherpa-onnx")
    assert local_engine._wheel_matches("foo-1.0-py3-none-any.whl", "foo") is False


def test_install_sensevoice_downloads_and_mounts(isolated_plugins, monkeypatch):
    """引导模式：模拟镜像下载，验证运行时解压、模型落盘、config 写入与挂载成功。"""
    work = isolated_plugins
    fake_wheel_sherpa = work / "sherpa.wheel"
    with zipfile.ZipFile(fake_wheel_sherpa, "w") as zf:
        zf.writestr("sherpa_onnx/__init__.py", "# fake\n")
    fake_wheel_numpy = work / "numpy.wheel"
    with zipfile.ZipFile(fake_wheel_numpy, "w") as zf:
        zf.writestr("numpy/__init__.py", "# fake\n")
    fake_wheel_core = work / "core.wheel"
    with zipfile.ZipFile(fake_wheel_core, "w") as zf:
        zf.writestr("sherpa_onnx/lib/onnxruntime.dll", "MZ-fake")

    wheels = {"sherpa-onnx": ("https://example.invalid/sherpa.whl", "sherpa.wheel", "2.0.4"),
              "sherpa-onnx-core": ("https://example.invalid/core.whl", "core.wheel", "2.0.4"),
              "numpy": ("https://example.invalid/numpy.whl", "numpy.wheel", "2.3.4")}

    def fake_find(package):
        return wheels[package]

    tiny_spec = [{
        "key": "sensevoice-int8", "name": "tiny", "size": "1 KB", "desc": "",
        "model_file": "model.int8.onnx", "model_bytes": 5, "tokens_bytes": 4,
    }]
    monkeypatch.setattr(local_engine, "MODEL_CATALOG", tiny_spec)
    monkeypatch.setattr(local_engine, "find_wheel", fake_find)

    def fake_download(urls, dest, expected=None, label="", on_bytes=None):
        if dest.name in ("sherpa.wheel", "numpy.wheel", "core.wheel"):
            src = {"sherpa.wheel": fake_wheel_sherpa, "numpy.wheel": fake_wheel_numpy,
                   "core.wheel": fake_wheel_core}[dest.name]
            dest.write_bytes(src.read_bytes())
        else:
            dest.write_bytes(b"x" * (expected or 1))
        if on_bytes:
            on_bytes(dest.stat().st_size, dest.stat().st_size)
        return dest

    monkeypatch.setattr(local_engine, "_download", fake_download)
    events = []
    cfg = local_engine.install_sensevoice("sensevoice-int8", progress=lambda p, t: events.append((p, t)))
    assert cfg["model"] == "models/model.int8.onnx"
    assert cfg["model_key"] == "sensevoice-int8"
    pdir = local_engine.plugin_root() / "sensevoice"
    assert (pdir / "runtime" / "sherpa_onnx" / "__init__.py").is_file()
    assert (pdir / "runtime" / "sherpa_onnx" / "lib" / "onnxruntime.dll").is_file()
    assert (pdir / "runtime" / "numpy" / "__init__.py").is_file()
    assert (pdir / "models" / "model.int8.onnx").stat().st_size == 5
    assert (pdir / "models" / "tokens.txt").stat().st_size == 4
    assert local_engine.config_problems("sensevoice") == []
    assert local_engine.is_ready("sensevoice") is True
    assert events and events[-1][0] == 100
    assert any("完成" in t for _, t in events)
    # 挂载后出现在 asr 可选引擎（通过 local_engine 列表）
    assert any(i.id == "sensevoice" for i in local_engine.list_plugins())


def test_pinned_wheel_preferred_and_missing_raises(monkeypatch):
    html = (
        '<a href="../../pkgs/sherpa_onnx-2.0.3-cp313-cp313-win_amd64.whl">x</a>'
        '<a href="../../pkgs/sherpa_onnx-2.0.4-cp313-cp313-win_amd64.whl">x</a>'
        '<a href="../../pkgs/sherpa_onnx-2.0.10-cp313-cp313-win_amd64.whl">x</a>'
    )

    class _Resp:
        def __init__(self, body):
            self._body = body

        def read(self):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    arch = "win_amd64" if local_engine._platform_tokens() == ["win_amd64"] else None
    if not arch:
        pytest.skip("仅在 Windows 上验证镜像选择逻辑")
    cp = "cp%d%d" % local_engine.sys.version_info[:2]
    html = html.replace("cp313", cp)
    monkeypatch.setattr(local_engine, "_http_open", lambda url, timeout=30: _Resp(html.encode("utf-8")))
    url, fname, ver = local_engine.find_wheel("sherpa-onnx")
    assert ver == "2.0.4"  # 固定版本优先于更新的 2.0.10
    assert "cp" in fname and cp in fname
    assert url.startswith("https://mirrors.cloud.tencent.com/")
    # 索引彻底不可用时报错
    def boom(url, timeout=30):
        raise OSError("offline")
    monkeypatch.setattr(local_engine, "_http_open", boom)
    with pytest.raises(RuntimeError, match="查找"):
        local_engine.find_wheel("sherpa-onnx")
