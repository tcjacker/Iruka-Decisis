#!/bin/sh
# 一次性安装：git hook。Claude Code hook / MCP 已随 repo 提交，clone 即生效。
set -e
ROOT=$(git rev-parse --show-toplevel)
ln -sf ../../tools/hooks/commit-msg "$ROOT/.git/hooks/commit-msg"
echo "已安装 commit-msg hook"
echo
echo "Codex:  MCP 需在 ~/.codex/config.toml 加："
echo '  [mcp_servers.decision-ledger]'
echo '  command = "python3"'
echo "  args = [\"$ROOT/tools/mcp_server.py\"]"
echo
echo "Cursor: .cursor/rules 已随 repo 生效；MCP 见 .mcp.json 或 Cursor 设置里手动加同样的 command/args"
echo
python3 "$ROOT/tools/decisis.py" check
