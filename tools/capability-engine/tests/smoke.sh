#!/usr/bin/env bash
# 三个模块的端到端冒烟测试。只用本机现成素材和 2 个测试号，输出进隔离目录，可反复跑。
# 仅在隔离的本机测试环境使用。
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
VENV="${CE_VENV:-$HOME/.local/share/capeng/venv}"
export CE_FORCE_REMOTE=0
[[ -x "$VENV/bin/python" ]] || { echo "Set CE_VENV first" >&2; exit 2; }
: "${SPORTS_VIDEO:?Set SPORTS_VIDEO to a local test clip}"
: "${FINANCE_VIDEO:?Set FINANCE_VIDEO to a local test clip}"
cd "$SRC"
export CE_OUTPUT_ROOT="$HOME/Movies/内容工厂/_smoke/$(date +%Y%m%d-%H%M%S)"
CE="$SRC/bin/ce"
PY="$VENV/bin/python"
T="$CE_OUTPUT_ROOT/_t"; mkdir -p "$T"
start=$(date +%s)
n=0
step() { n=$((n+1)); echo; echo "[$n] $*"; }

step "环境检查"
"$CE" doctor --json > "$T/doctor.json"
"$PY" -c "import json,sys; d=json.load(open('$T/doctor.json')); print('  ✓ 就绪' if d['ok'] else sys.exit('  ✗ 环境缺失'))"

step "模块 A：体育线 2 场 × 4 页 → 4 平台图卡"
"$CE" cards build --line sports --data samples/sports-20261202.yaml --note "smoke 图卡" --tag smoke --json > "$T/a1.json"
"$PY" tests/check.py cards "$T/a1.json" 2 8 1080 1350
"$PY" tests/check.py platform_pages "$T/a1.json" x 1

step "模块 A：演示线（只改配置换配色、换平台）同一份数据"
"$CE" cards build --line demo --data samples/sports-20261202.yaml --tag smoke --json > "$T/a2.json"
"$PY" tests/check.py cards "$T/a2.json" 2 8 1080 1350

step "模块 B：体育竖屏样片 → 9:16 / 4:5 / 1:1"
"$CE" video assemble --line sports --input "$SPORTS_VIDEO" --title "湖人客战鹈鹕|三核心临场待定" --note "smoke 体育视频" --tag smoke --json > "$T/b1.json"
"$PY" tests/check.py video "$T/b1.json" 1080x1920,1080x1350,1080x1080 -14 1

step "模块 B：财税服务示例口播 → 抖音/视频号 9:16"
"$CE" video assemble --line finance_talk --input "$FINANCE_VIDEO" --tag smoke --json > "$T/b2.json"
"$PY" tests/check.py video "$T/b2.json" 1080x1920 -14 1

step "模块 C：账号配置校验"
"$CE" accounts validate

step "模块 C：首次巡检（2 个测试号都到期）"
"$CE" patrol run --due --tag smoke --json > "$T/c1.json"
"$PY" tests/check.py patrol "$T/c1.json" 2
"$PY" tests/check.py no_chrome_left "$T/c1.json"

step "模块 C：人工确认后不再到期"
"$CE" patrol mark TEST-YT-01 正常可见 --note "smoke 人工确认" >/dev/null
"$CE" patrol mark TEST-TT-01 正常可见 --note "smoke 人工确认" >/dev/null
"$CE" patrol run --due --json > "$T/c2.json"
"$PY" tests/check.py patrol "$T/c2.json" 0

step "副产品索引带备注/标签，可按标签导出"
"$CE" byproducts export --tag smoke --to "$CE_OUTPUT_ROOT/导出" --json > "$T/d1.json"
"$PY" -c "import json,sys; d=json.load(open('$T/d1.json')); print(f\"  ✓ 按标签导出 {d['exported']} 个副产品\") if d['exported']>0 else sys.exit('  ✗ 没导出任何副产品')"

step "模块 D：L2 出片、改价增量、原声保护和热跑"
export PATH="/opt/homebrew/opt/ffmpeg-full/bin:/opt/homebrew/bin:$PATH"
export CE_L2_CACHE="$T/l2-cache"
ffmpeg -hide_banner -loglevel error -y \
  -f lavfi -i 'testsrc2=size=640x360:rate=30:duration=12' \
  -f lavfi -i 'sine=frequency=440:sample_rate=48000:duration=12' \
  -c:v libx264 -pix_fmt yuv420p -c:a aac "$T/l2-source.mp4"
"$PY" tests/check.py l2_fixture "$T"
"$CE" l2 build --timeline "$T/l2-original.json" > "$T/l2-original.log"
"$CE" l2 build --timeline "$T/l2-price.json" > "$T/l2-price.log"
"$CE" l2 build --timeline "$T/l2-price.json" > "$T/l2-hot.log"
"$PY" tests/check.py l2 "$T"

echo
echo "全部通过：$n 项，用时 $(( $(date +%s) - start ))s；输出在 $CE_OUTPUT_ROOT"
