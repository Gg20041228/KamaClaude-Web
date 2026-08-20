from __future__ import annotations

from pathlib import Path

import pytest

from kama_claude.core.config import get_config


def _write_env(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")


# 功能：验证 .env 文件中的值被正确加载并覆盖内建默认值
# 设计：写 .env 到临时目录并 chdir 进去，清除同名系统环境变量排除干扰，确认 .env 加载路径有效
def test_dotenv_base_loaded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    _write_env(env_file, "KAMA_PORT=9999\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("KAMA_PORT", raising=False)

    cfg = get_config()

    assert cfg.port == 9999


# 功能：验证系统环境变量的优先级高于 .env 文件中的值
# 设计：.env 写 9999，系统环境变量写 8888，确认最终值为 8888，对应四级优先链的顶层约束
def test_system_env_overrides_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    _write_env(env_file, "KAMA_PORT=9999\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KAMA_PORT", "8888")

    cfg = get_config()

    assert cfg.port == 8888


# 功能：验证 .env 文件不存在时静默跳过，使用内建默认值（不抛异常）
# 设计：chdir 到空目录，清除系统环境变量，确认 get_config() 不因 .env 缺失而崩溃，默认端口为 7437
def test_missing_env_file_silent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("KAMA_PORT", raising=False)

    cfg = get_config()

    assert cfg.port == 7437


# 功能：验证 .env 中设置的 KAMA_CONFIG 能正确影响 TOML 配置文件的加载路径
# 设计：.env 指向自定义 TOML 文件，TOML 中写入不同端口，确认 .env 在 TOML 加载前被读取（优先级链的正确顺序）
def test_dotenv_before_toml_kama_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    toml_path = tmp_path / "custom.toml"
    toml_path.write_bytes(b"[core]\nport = 5555\n")

    env_file = tmp_path / ".env"
    _write_env(env_file, f"KAMA_CONFIG={toml_path}\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("KAMA_CONFIG", raising=False)
    monkeypatch.delenv("KAMA_PORT", raising=False)

    cfg = get_config()

    assert cfg.port == 5555


# 功能：验证同一变量经过完整四级优先链后，最终值为最高优先级来源（系统环境变量）
# 设计：同时设置默认值(7437)/TOML(6000)/.env(7000)/系统环境变量(8000)，确认最终值为 8000，是优先级链的综合正确性验证
def test_priority_chain_full(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 默认值：7437
    # TOML：6000
    # .env：7000
    # 系统环境变量：8000（最高）
    toml_path = tmp_path / "kama.toml"
    toml_path.write_bytes(b"[core]\nport = 6000\n")

    env_file = tmp_path / ".env"
    _write_env(env_file, "KAMA_PORT=7000\n")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KAMA_CONFIG", str(toml_path))
    monkeypatch.setenv("KAMA_PORT", "8000")

    cfg = get_config()

    assert cfg.port == 8000


def test_database_url_loaded_from_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(
        "KAMA_DATABASE_URL",
        "postgresql+asyncpg://kama:secret@localhost/kamacloud",
    )

    cfg = get_config()

    assert cfg.database.url == "postgresql+asyncpg://kama:secret@localhost/kamacloud"


def test_database_url_loaded_from_toml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    toml_path = tmp_path / "kama.toml"
    toml_path.write_bytes(
        b'[database]\nurl = "postgresql+asyncpg://kama:secret@localhost/kamacloud"\n'
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KAMA_CONFIG", str(toml_path))
    monkeypatch.delenv("KAMA_DATABASE_URL", raising=False)

    cfg = get_config()

    assert cfg.database.url == "postgresql+asyncpg://kama:secret@localhost/kamacloud"


def test_deepseek_provider_selects_current_default_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KAMA_LLM_PROVIDER", "deepseek")
    monkeypatch.delenv("KAMA_LLM_DEFAULT_MODEL", raising=False)

    cfg = get_config()

    assert cfg.llm.provider == "deepseek"
    assert cfg.llm.default_model == "deepseek-v4-flash"


# 功能：验证 restricted 模式在未指定工具列表时使用只读安全默认值
# 设计：仅设置模式和固定工作区，确认配置不会静默退回全部工具
def test_restricted_deployment_uses_safe_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KAMA_DEPLOYMENT_MODE", "restricted")
    monkeypatch.setenv("KAMA_FIXED_WORKSPACE", "/workspace")
    monkeypatch.delenv("KAMA_ALLOWED_TOOLS", raising=False)

    cfg = get_config()

    assert cfg.deployment.mode == "restricted"
    assert cfg.deployment.fixed_workspace == "/workspace"
    assert cfg.deployment.allowed_tools == ["read_file", "list_dir"]


# 功能：验证 restricted 模式缺少固定工作区时拒绝加载配置
# 设计：安全配置必须 fail closed，不能静默使用 Core 当前工作目录
def test_restricted_deployment_requires_fixed_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KAMA_DEPLOYMENT_MODE", "restricted")
    monkeypatch.delenv("KAMA_FIXED_WORKSPACE", raising=False)

    with pytest.raises(SystemExit, match="KAMA_FIXED_WORKSPACE"):
        get_config()


# 功能：验证逗号分隔工具白名单会过滤空项并去除空格
# 设计：输入包含空格和尾部空项，确认最终 Registry 配置得到规范名称
def test_restricted_allowed_tools_loaded_from_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KAMA_DEPLOYMENT_MODE", "restricted")
    monkeypatch.setenv("KAMA_FIXED_WORKSPACE", "/workspace")
    monkeypatch.setenv("KAMA_ALLOWED_TOOLS", "read_file, list_dir, ,")

    cfg = get_config()

    assert cfg.deployment.allowed_tools == ["read_file", "list_dir"]


# 功能：验证 TOML 可以声明 restricted 模式、固定工作区和工具白名单
# 设计：使用完整 deployment 表，覆盖环境变量之外的持久化配置入口
def test_restricted_deployment_loaded_from_toml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    toml_path = tmp_path / "kama.toml"
    toml_path.write_text(
        "[deployment]\n"
        'mode = "restricted"\n'
        f'fixed_workspace = "{workspace}"\n'
        'allowed_tools = ["read_file"]\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KAMA_CONFIG", str(toml_path))
    monkeypatch.delenv("KAMA_DEPLOYMENT_MODE", raising=False)
    monkeypatch.delenv("KAMA_FIXED_WORKSPACE", raising=False)
    monkeypatch.delenv("KAMA_ALLOWED_TOOLS", raising=False)

    cfg = get_config()

    assert cfg.deployment.mode == "restricted"
    assert cfg.deployment.allowed_tools == ["read_file"]
    assert cfg.deployment.fixed_workspace == str(workspace)


# 功能：验证 restricted 模式拒绝可写文件或 Shell 工具，即使运维配置显式放行
# 设计：受限模式的名称必须对应强制安全边界，不能仅依赖部署者正确填写白名单
def test_restricted_deployment_rejects_unsafe_tools(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("KAMA_DEPLOYMENT_MODE", "restricted")
    monkeypatch.setenv("KAMA_FIXED_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("KAMA_ALLOWED_TOOLS", "read_file,bash")

    with pytest.raises(SystemExit, match="only allows read_file and list_dir"):
        get_config()
