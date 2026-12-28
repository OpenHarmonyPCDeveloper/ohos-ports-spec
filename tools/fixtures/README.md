# 校验工具的测试样例

这里的样例由 [`tools/tests/test_validate.py`](../tests/test_validate.py) 使用，分两类：单个文件的样例（`files/`）和小仓库的样例（`repo/`）。

`files/` 和 `repo/` 由 [`tools/gen-fixtures`](../gen-fixtures) 生成，不要手工修改其中的文件；本说明是手写的。改样例的做法：改 `tools/gen-fixtures` 里用例的定义，然后在仓库根目录运行 `python3 tools/gen-fixtures`，整体重新生成这两个目录：先在临时目录里生成，成功之后才替换，生成出错时现有的样例不变。`python3 tools/gen-fixtures --check` 在临时目录里重新生成，与仓库里的样例逐字节比较，不一致时列出文件并以退出码 1 结束，不修改仓库；测试会运行这项检查。

## 单个文件：files/

- `valid/`：能通过校验、而且没有任何警告的文件。文件名是 `<种类>.json` 或 `<种类>.<情形>.json`，例如 `port.git.json` 是源码取自 git 仓库的 port.json，`build-record.failed.json` 是一次构建失败的构建记录。
- `invalid/<用例名>/`：每个用例一个目录，里面有两个文件。
  - `input.json`：被校验的文件。
  - `expect.json`：期望的结果，有 `ok`、`errors`、`warnings` 三项。`ok` 为 false 时退出码应当是 1。`errors`、`warnings` 里每一项有 `code`（报告里方括号中的代码）和 `path`（文件内的 JSON pointer，空字符串表示整个文件），可以再带一个 `message_contains`。测试要求列出的每一项都被报告到；`ok` 为 false 的用例还要求至少有一个错误。

用例名是 `<文件>-<问题>`，例如 `port-unknown-revision`、`verify-record-runtime-key-mismatch`。有两组不以 JSON 的内容为对象：

- `raw-*`：JSON 本身的错误，例如尾逗号、注释、重复的键、BOM；
- `layout-*`：排版与约定不一致，例如四个空格缩进、CRLF 换行、把非 ASCII 字符写成转义。

## 小仓库：repo/

`repo/<用例名>/` 里有两样东西：

- `repo/`：一个很小的适配仓库。`ok/` 是基准，其他用例都是在它的基础上改动一两处。它有 `builders/runtimes.json`（运行时登记文件）和三个包：
  - `packages/m/moonkite-fib/`：从 [`examples/`](../../examples/packages/m/moonkite-fib/) 复制来的，`1.2.0` 有 port.json，`1.1.0` 有 compat.json；
  - `packages/s/starlamp-fft/`：只有一个 port.json，带有阻塞项和迁移信息，构建矩阵比默认的窄，所以写了 `matrix_note`；
  - `packages/7/7lamps-util/`：只有 package.json，用来说明首字符是数字的包放在 `packages/7/` 下。
- `expect.json`：期望的结果，写法同上；每项多一个 `file`，是相对仓库根目录的路径。

测试对每个小仓库运行 `tools/validate --repo`，检查退出码，以及期望的每个问题都被报告到。期望为通过（`ok` 为 true）的用例，在没有列出任何警告时，还要求警告数是 0。

## 约定

- 样例里包自身的名称、地址都是虚构的，地址一律用 `example.invalid`；依赖项和分类词表的示例包引用真实软件的名称，只用来演示写法。
- 哈希多数是“某段说明性文字”的 sha256，没有对应的真实文件；只有补丁的哈希与 `examples/` 里实际的补丁文件对应。
- 改了 Schema、分类词表或校验规则之后，要在 `tools/gen-fixtures` 里相应地增改样例并重新生成，保持测试通过。新增一个不合法的用例时，先确认校验工具报告的代码和位置与 `expect.json` 一致——期望写错时测试会失败，并打印实际得到的结果。
