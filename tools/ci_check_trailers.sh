#!/bin/sh
# 校验一段提交范围内每条 commit 都带 Decision-ID trailer。
# 用法: ci_check_trailers.sh <base-ref-or-sha> [tip-ref-or-sha]
#
# tip 默认 HEAD。在 GitHub 的 pull_request 事件里必须显式传 PR 的真实 head sha ——
# 该事件检出的是一个合成 merge commit（"Merge <head> into <base>"），
# 它不会落到任何人的历史里，却没有 trailer，不排除会误报。
#
# 注意：CI 只是补充手段。真正防住「直接 push 绕过」的是仓库的分支保护
# （要求 PR + 必须通过 status check）。没有分支保护时本脚本拦不住强推。
set -e
ZERO=0000000000000000000000000000000000000000
BASE="$1"
TIP="${2:-HEAD}"

if [ -z "$BASE" ] || [ "$BASE" = "$ZERO" ] || ! git cat-file -e "$BASE^{commit}" 2>/dev/null; then
  # 新分支 / force push / base 不可达：退化为只校验 HEAD
  if git rev-parse "$TIP~1" >/dev/null 2>&1; then
    RANGE="$TIP~1..$TIP"
  else
    RANGE="$TIP"
  fi
  echo "warn: base '$BASE' 不可用，退化为校验 $RANGE（分支保护才是主控制面）"
else
  RANGE="$BASE..$TIP"
fi

# 不跳过 merge commit：冲突解决的改动只存在于 merge commit 本身，
# 跳过它等于给绕过闸门留了一条门缝。
SHAS=$(git log --format=%H $RANGE)
[ -z "$SHAS" ] && { echo "范围内没有提交，跳过"; exit 0; }

# 模板必须带 X —— GNU coreutils 的 mktemp -t 不接受无 X 的名字（BSD 接受）
MSGFILE=$(mktemp "${TMPDIR:-/tmp}/decisis-msg.XXXXXX")
trap 'rm -f "$MSGFILE"' EXIT
FAIL=0
for sha in $SHAS; do
  git log -1 --format=%B "$sha" > "$MSGFILE"
  if ! python3 "$(git rev-parse --show-toplevel)/tools/decisis.py" commit-msg "$MSGFILE"; then
    echo "  ↑ 提交 $(git log -1 --format='%h %s' $sha)"
    if [ "$(git rev-list --parents -n1 $sha | wc -w)" -gt 2 ]; then
      echo "     这是一个 merge commit。两种解法："
      echo "       a) 改用线性历史（squash / rebase merge），仓库层面开启 required_linear_history"
      echo "       b) 合并时手写 message 并带上 Decision-ID（无设计决策写 none）"
    fi
    FAIL=1
  fi
done
exit $FAIL
