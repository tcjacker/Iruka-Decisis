#!/bin/sh
# 一次性安装：git hook。Claude Code hook / MCP 已随 repo 提交，clone 即生效。
set -e
ROOT=$(git rev-parse --show-toplevel)

# 先确认有可用解释器，否则后面每一步都会以难懂的 traceback 失败
if ! "$ROOT/tools/dcs" --help >/dev/null 2>&1; then
  "$ROOT/tools/dcs" --help
  exit 1
fi
ln -sf ../../tools/hooks/commit-msg "$ROOT/.git/hooks/commit-msg"
echo "已安装 commit-msg hook"

# 把 dcs 链接进 PATH —— 文档通篇用 dcs，不链接的话 agent 会拿到 command not found
for D in /usr/local/bin "$HOME/.local/bin"; do
  if [ -d "$D" ] && [ -w "$D" ]; then
    ln -sf "$ROOT/tools/dcs" "$D/dcs" && echo "已链接 dcs → $D/dcs" && LINKED=1
    case ":$PATH:" in *":$D:"*) ;; *) echo "  注意：$D 不在 PATH 上，需自行加入" ;; esac
    [ -n "$LINKED" ] && break
  fi
done
[ -z "$LINKED" ] && echo "未能自动链接 dcs（无可写目录）。手动执行：
  ln -s \"$ROOT/tools/dcs\" /usr/local/bin/dcs
或直接用 python3 $ROOT/tools/decisis.py <命令>"
echo
echo "Codex:  MCP 需在 ~/.codex/config.toml 加："
echo '  [mcp_servers.decisis]'
echo '  command = "python3"'
echo "  args = [\"$ROOT/tools/mcp_server.py\"]"
echo
echo "Cursor: .cursor/rules 已随 repo 生效；MCP 见 .mcp.json 或 Cursor 设置里手动加同样的 command/args"
echo
"$ROOT/tools/dcs" check
