from __future__ import annotations

from pathlib import Path


# 将用户路径安全解析到工作区内，拒绝绝对路径和越界访问
def resolve_workspace_path(workspace: Path, user_path: str) -> Path:
    requested = Path(user_path)
    if requested.is_absolute():
        raise PermissionError(f"absolute path not allowed: {user_path}")
    root = workspace.expanduser().resolve()
    resolved = (root / requested).resolve()
    if not resolved.is_relative_to(root):
        raise PermissionError(f"path escapes workspace: {user_path}")
    return resolved
