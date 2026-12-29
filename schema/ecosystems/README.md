# 怎样增加一个生态的扩展格式

每种格式都分“通用字段”和“生态扩展部分”。通用字段的格式在 `schema/` 下的各个 Schema 里；生态扩展部分在 `schema/ecosystems/<生态名>.schema.json` 里。文件名里的 `<生态名>` 就是生态名（小写字母、数字和连字符）：校验工具和文档生成工具都按文件名识别已登记的生态。目前只有 Python 一个生态（`python.schema.json`），它也是增加其他生态时的参考。

## 扩展部分怎样放进文件里

| 文件 | 生态扩展部分写在哪 |
|---|---|
| port.json、compat.json | 文件的 `ecosystem` 对象，其中 `name` 是生态名。各生态都有、只是写法不同的信息是**通用字段**，不放进这个对象：`requires_runtime`（上游要求的运行时版本范围）、`provides`（安装后必须能导入或加载的名称），port.json 还有 `platform_tag`、`retag_from`（产物的平台标识）。它们的写法由 `port_file`、`compat_file` 约束。`ecosystem` 对象里只放某个生态特有的字段，例如 Python 的 `backend`、`install` |
| 构建记录 | `artifact`、`audit` 两个对象由生态定义；`metadata_snapshot` 里可以有生态的字段（Python 是 `ecosystem` 对象）。`runtime` 对象是通用的 |
| 验证记录 | 只有通用字段，`identity.ecosystem` 是字符串的生态名 |
| 运行时登记文件 | 每个运行时条目里，通用字段之外可以加生态的字段；`ecosystem` 是字符串的生态名 |
| package.json | 没有生态扩展部分 |

## 生态 Schema 要提供的定义

生态 Schema 的顶层只写扩展关键字（见下文“扩展关键字”），校验用的定义都在 `$defs` 里，供通用 Schema 引用。每个字段都要写 `description`，字段说明文档是从它生成的。

| `$defs` 里的名字 | 内容 | 谁引用它 |
|---|---|---|
| `name` | 生态名的常量 | 本文件里的 `port`、`compat` |
| `port` | port.json 的 `ecosystem` 对象 | `port.schema.json` 的 `ecosystem` 属性 |
| `compat` | compat.json 的 `ecosystem` 对象 | `compat.schema.json` 的 `ecosystem` 属性 |
| `port_file`、`compat_file` | 对 port.json、compat.json **通用字段**的额外约束，例如版本号、`requires_runtime`、`platform_tag`、`provides` 必须是什么形式，依赖怎样写 | `port.schema.json`、`compat.schema.json` 的 `allOf` 里本生态那一段的 `then` |
| `build_record_file` | 对构建记录的额外约束：`identity`、`artifact`、`audit`、`metadata_snapshot` | `build-record.schema.json` 的 `allOf` 里本生态那一段的 `then` |
| `verify_record_file` | 对验证记录的额外约束（Python 的只有 `identity`） | `verify-record.schema.json` 的 `allOf` 里本生态那一段的 `then` |
| `runtime_entry` | 运行时登记条目：共用的 `runtime-entry` 定义加上本生态的字段 | `runtimes.schema.json` 的 `allOf` 里本生态那一段的 `then` |

Python 另外拆出了一些被引用的定义（例如 `normalized_name`、`pep508`、`specifier`、`platform_tag`、`module`），可以按需要增减。

字段说明文档（`tools/gen-field-docs`）按下面的名字找定义，有同名的定义就为它生成一节，没有就跳过：

| `$defs` 里的名字 | 在字段说明里生成的部分 |
|---|---|
| `port_file`、`compat_file`、`build_record_identity`、`verify_record_identity` | “`<生态名>` 生态的额外约束”各节 |
| `build_record_artifact`、`build_record_audit`、`metadata_snapshot_extension` | “`<生态名>` 生态定义的对象”一节 |
| `runtime_entry` | “运行时登记条目”一节里本生态的扩展字段 |

## 步骤

1. 新建 `schema/ecosystems/<生态名>.schema.json`，按上面的表写 `$defs`。约定：
   - 对象一律写 `"additionalProperties": false`，这样拼错的字段名会被发现；
   - 依赖、版本号这类有固定写法的字符串用 `pattern` 表达；
   - 条件必填用 `if`/`then`，并在 `if` 上写 `"x-condition": "<一句人可读的条件>"`，文档生成工具用它生成“必填”一栏；
   - 用 `not` 禁止某种取值时（例如字段不能含有换行符），在 `not` 里用 `description` 写明被禁止的是什么（例如“含有换行符”），校验工具把它放进报错信息。字段可以为 null 时，在 `not` 里同时写 `"type": "string"`，否则 null 也会被拒绝；
    - `runtime_entry` 写成 `allOf`（共用的 `runtime-entry` 定义 + 本生态的字段），并写 `"unevaluatedProperties": false`；
    - 在顶层用扩展关键字写明本生态的分类器层级分隔符、版本号后缀的比较次序和本地后缀的起始字符（`x-classifier-separator`、`x-version-order`、`x-local-version-separator`，见下文“扩展关键字”）。

2. 在通用 Schema 里登记新生态：
   - `port.schema.json`、`compat.schema.json`：把 `ecosystem` 属性里的 `$ref`（它直接引用 Python 的定义）改成 `oneOf`，列出 Python 的定义和新生态的同一个定义（`$defs.port`、`$defs.compat`）；再在 `allOf` 里仿照已有的 `if`/`then` 加一段，条件是 `ecosystem.name`，`then` 引用新生态的 `port_file`（`compat_file`）。
   - `build-record.schema.json`、`verify-record.schema.json`：在 `allOf` 里仿照已有的 `if`/`then` 加一段，条件是 `identity.ecosystem`，`then` 引用新生态的 `build_record_file`（`verify_record_file`）。
   - `runtimes.schema.json`：同样加一段，条件是 `ecosystem`，`then` 写成 `{"properties": {"runtimes": {"additionalProperties": {"$ref": "ecosystems/<生态名>.schema.json#/$defs/runtime_entry"}}}}`。
   - **把新的生态名加进“未登记的生态”那一段。** `runtimes.schema.json` 和 `build-record.schema.json` 的 `allOf` 里各有一段 `if`/`then`，条件是“生态名不在已登记的生态里”（`not` 加 `enum`），它让未登记的生态不能带扩展字段。不把新的生态名加进这段的 `enum`，新生态的文件会同时命中这一段，它的扩展字段被拒绝（报告 `schema/unevaluatedProperties`）。

3. `when` 变量在 `schema/common/basics.schema.json` 的 `"x-when-variables"` 里声明，是通用的：`runtime`（运行时键）、`runtime_name`（运行时的名字）、`runtime_version`（运行时的具体版本）、`abi_generation`、`api_level`、`arch`。运行时一律用“运行时的名字 + 运行时的具体版本”表示，不用某个生态自己的叫法，所以一般不需要增补。确有必要时，在生态 Schema 的顶层也写一个 `"x-when-variables"`，格式是 `变量名: {"type": "integer" | "string" | "version", "description": "…"}`，校验工具会把它和通用的合并。目前没有生态增补。

4. 校验工具 `tools/validate` 对所有生态通用的部分不需要改：生态名必须是已登记的生态（按 `schema/ecosystems/` 下的文件名判断，构建记录、验证记录、运行时登记文件三处，未登记的报告 `ecosystem/unknown`）；`RuntimesRegistry.cell` 从运行时登记条目取 `runtime`、`runtime_name`、`runtime_version` 等变量的值；分类器匹配用的层级分隔符、版本号比较用的后缀次序和版本目录名里本地后缀的起始字符按生态从生态 Schema 顶层的扩展关键字里读取（见“扩展关键字”），新生态在自己的 Schema 里写明即可。工具里有四处检查只针对 Python，新生态有类似规则时在括号里的位置加上：
   - 包名按 PEP 503 规范化（`_check_identity` 和 `scan_package`）；
   - 版本号里的 `!` 在目录名里换成 `_`（`_check_identity`）；
   - compat.json 的 `install` 与制品文件名的对应（`check_compat`）；
   - port.json 的 `ecosystem.script`、`ecosystem.cross_file` 引用的文件必须存在（`check_port`，字段的位置写在常量 `PYTHON_BUILD_FILE_FIELDS` 里）。

5. 运行测试。`tools/tests/test_validate.py` 里的 `TestAddingEcosystem` 用虚构的 `demo` 生态把第 1、2 步完整走了一遍，改了这些步骤或 Schema 的结构时要同步改它。再在 `tools/fixtures/` 里为新生态加合法和不合法的样例（写法见那里的 README）。

6. 运行 `python3 tools/gen-field-docs --output docs/字段说明.md` 更新字段说明。生成工具按 `schema/ecosystems/` 下的文件名识别生态，不需要修改就能生成，各文件表里的生态字段到时按需要调整：各文件的表里，`ecosystem` 对象随它的 `$ref`、`oneOf` 展开；“`<生态名>` 生态的额外约束”“`<生态名>` 生态定义的对象”为上表列出的同名定义生成；运行时登记条目一节列出各生态的扩展字段。最后更新 README 的范围说明，在 CHANGELOG 里记为兼容的新增（次版本号加 1）。

7. `templates/` 下目前是 Python 生态的模板。按需为新生态编写最小骨架，参照现有模板的写法（占位符用 `__名称__` 的形式，替换后必须能通过校验）。

## 扩展关键字

| 关键字 | 写在哪 | 写法 | 用途 |
|---|---|---|---|
| `x-condition` | `if` 上；`oneOf`、`anyOf` 的分支上 | 一句人可读的条件 | 校验工具把它附在由这条条件引起的错误后面，文档生成工具用它生成“必填”一栏 |
| `x-when-variables` | `schema/common/basics.schema.json` 的顶层；生态 Schema 的顶层也可以有 | `变量名: {"type": "integer" \| "string" \| "version", "description": "…"}` | 声明 `when` 变量及其类型。前者是通用的，后者是生态增补的 |
| `x-classifier-separator` | 生态 Schema 的顶层 | 一个不为空的字符串 | 上游分类器的层级分隔符。分类词表里按分类器匹配的规则（`rules`、`facet_rules`）用它做前缀匹配：分类器等于规则里的写法，或者以“规则里的写法 + 分隔符”开头（见 `docs/分类词表.md` 的“自动分类规则”）。每条规则用它自己的 `ecosystem` 所对应的生态的分隔符 |
| `x-version-order` | 生态 Schema 的顶层 | `{"pre": [[…], …], "post": [[…], …]}`，`pre`、`post` 都可以省略；每一组是不为空的字符串数组，只能由字母组成 | 版本号每段后缀的比较次序：`pre` 里的各组依次排在正式版（没有后缀）之前，`post` 里的各组排在正式版之后；同一组里的写法次序相同，次序相同时再按写法的文字和后面的数字比较。后缀按开头归入最先匹配的写法。`when` 表达式里的版本号按它比较（见 `docs/流程规则.md` 的“构建矩阵与适用条件”） |
| `x-local-version-separator` | 生态 Schema 的顶层 | 一个字符 | 本地版本段（本地后缀）的起始字符。版本目录名里含有它时，校验工具报告错误 `version/local-suffix`（见 `docs/目录规范.md` 的“版本目录”） |

它们都以 `x-` 开头，标准的 JSON Schema 校验器会忽略；本仓库的校验工具、分类工具和文档生成工具会用到。

Python 生态的定义（`python.schema.json`）：分类器的层级分隔符是 `" :: "`；后缀的次序按 PEP 440，`dev` < `a`/`alpha` < `b`/`beta` < `c`/`rc`/`pre`/`preview` < 正式版 < `post`/`rev`/`r`，写成 `pre` 是 `[["dev"], ["a", "alpha"], ["b", "beta"], ["c", "rc", "pre", "preview"]]`、`post` 是 `[["post", "rev", "r"]]`；单独成一段的后缀（`1.0.dev1`、`1.0.post1`）并到前一段上；本地后缀是 PEP 440 的本地版本段，起始字符是 `"+"`。

生态没有登记，或者生态的 Schema 里没有写这些关键字时，工具按下面的办法处理：

- 没有定义分隔符时，分类器只按整条相等匹配，针对上级分类器的规则不命中下级分类器。
- 没有定义次序时，版本号的每一段先比数字部分，再按后缀的文字和数字比较，所有带后缀的段都排在同一个数字的没有后缀的段之后；单独成一段的后缀不并到前一段上。
- 没有定义本地后缀的起始字符时，这个生态的版本目录名不做本地后缀的检查。

关键字的写法有问题时（例如分隔符不是不为空的字符串，次序不是字符串数组的数组，`x-version-order` 里出现了 `pre`、`post` 之外的键，本地后缀的起始字符不是一个字符），校验工具和分类工具以退出码 2 结束并说明原因：校验工具在开始校验之前读取所有已登记生态的定义；分类工具在处理文件之前读取 `--ecosystem` 所指定的生态的定义。

## 通用 Schema 用到的 draft 2020-12 关键字

校验工具 `tools/validate` 只依赖标准库，自带一个 draft 2020-12 子集的实现，支持的关键字见该文件里的 `SUPPORTED_KEYWORDS`。写 Schema 时不要用到这之外的关键字；测试 `test_schemas_use_supported_keywords` 会检查。`format` 在校验工具里是断言（不符合就算错误），在其他校验器里默认只是说明。`pattern` 里行尾的 `$` 按 ECMA-262 的语义执行，只匹配字符串的真正末尾，末尾带换行符的值不通过。
