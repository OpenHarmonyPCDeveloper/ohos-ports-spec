#!/usr/bin/env bash
# 示例测试脚本：在装好包的隔离环境里运行，工作目录是版本目录。
# 路径一律取自环境变量或相对路径，不写死本机路径。
set -euo pipefail

PY="${PYTHON:-python3}"
TESTS="${TEST_DIR:-tests}"

"$PY" -c 'import moonkite_fib; assert moonkite_fib.fib(10) == 55'
"$PY" -m pytest "$TESTS" -q

export SDK="${SDK:-/storage/Users/alice/sdk}"
