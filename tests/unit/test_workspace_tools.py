from pathlib import Path

import pytest

from kama_claude.core.tools.builtin.bash import BashTool
from kama_claude.core.tools.builtin.list_dir import ListDirTool
from kama_claude.core.tools.builtin.read_file import ReadFileTool
from kama_claude.core.tools.builtin.write_file import WriteFileTool


# 功能：验证绑定工作区的文件工具可以读取区内相对路径
# 设计：在临时工作区创建文件，仅传入相对路径以覆盖正常安全路径
async def test_read_file_inside_workspace(tmp_path: Path) -> None:
    (tmp_path / "hello.txt").write_text("hello", encoding="utf-8")

    result = await ReadFileTool(tmp_path).invoke({"path": "hello.txt"})

    assert result.content == "hello"


# 功能：验证工作区文件工具拒绝绝对路径
# 设计：即使绝对路径指向工作区内文件也必须拒绝，强制 Agent 使用相对路径
async def test_workspace_rejects_absolute_path(tmp_path: Path) -> None:
    target = tmp_path / "hello.txt"
    target.write_text("hello", encoding="utf-8")

    with pytest.raises(PermissionError):
        await ReadFileTool(tmp_path).invoke({"path": str(target)})


# 功能：验证读取、写入和列目录工具都拒绝父目录逃逸
# 设计：对三种工具使用同一 `../` 输入，验证共享安全解析器覆盖所有 IO 入口
async def test_all_file_tools_reject_workspace_escape(tmp_path: Path) -> None:
    with pytest.raises(PermissionError):
        await ReadFileTool(tmp_path).invoke({"path": "../secret.txt"})
    with pytest.raises(PermissionError):
        await WriteFileTool(tmp_path).invoke({"path": "../secret.txt", "content": "x"})
    with pytest.raises(PermissionError):
        await ListDirTool(tmp_path).invoke({"path": "../"})


# 功能：验证列目录不会沿工作区内的符号链接读取外部目录
# 设计：外部目录包含 secret 文件，列表只能展示链接本身，不能递归泄露目标内容
async def test_list_dir_does_not_follow_external_directory_symlink(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    (workspace / "external").symlink_to(outside, target_is_directory=True)

    result = await ListDirTool(workspace).invoke({"path": ".", "max_depth": 4})

    assert "external@" in result.content
    assert "secret.txt" not in result.content


# 功能：验证 Bash 子进程使用 session 工作区作为 cwd
# 设计：执行 pwd 并与已解析的临时目录比较，不依赖外部项目结构
async def test_bash_runs_in_workspace(tmp_path: Path) -> None:
    result = await BashTool(tmp_path).invoke({"command": "pwd"})

    assert result.content.strip() == str(tmp_path.resolve())
