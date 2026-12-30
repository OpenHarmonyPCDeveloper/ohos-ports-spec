# 变更记录

本文件记录每个版本的改动，格式参照 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循[语义化版本](https://semver.org/lang/zh-CN/)。

兼容的规则：“大版本”指仓库标签的主版本号，v0.x 阶段同样遵守这套规则。同一个大版本内只增加字段，不删除、不改名；删除或改名一个字段时，该文件的 `schema_version` 加 1，同时发布一个新的次版本（标签的次版本号加 1），旧字段保留到下一个主版本。`--lenient` 让旧标签的校验工具忽略它不认识的新增字段；字段改名或删除使 `schema_version` 加 1 之后，要用新标签的校验工具检查按新写法写的文件。分类词表的取值或规则发生变化、且会让已有包的分类结果变化时，`taxonomy_version` 加 1。

## [Unreleased]

### Added

- **额外输入声明** 新增第七种文件 `kind = inputs`（`schema/common/inputs.schema.json`），放在版本目录的 `build/` 下，声明主源码之外、构建前必须按 sha256 固定并组装的输入：`resources` 按名称登记每个输入的 `type`（`file` 或 `archive`）、`url`、`sha256`；`prepare` 按顺序列出组装步骤，目前支持 `fetch`（只下载核对）、`copy`（把单个文件放到 `source` 或 `resources` 下）、`extract`（把压缩包解到 `source` 或 `resources` 下，可带 `strip_components`）。Python 生态的 port.json 用 `ecosystem.inputs_file` 引用它；被引用的文件必须存在（否则 `script/missing`），内容按 inputs 的 Schema 校验。校验工具新增交叉检查 `inputs/unknown-resource`（`prepare` 引用了没有登记的资源）和 `inputs/type-mismatch`（`copy` 用于压缩包，或 `extract` 用于单个文件）。没有声明的包，构建时不得获取 `source` 之外的任何网络输入。旧标签的校验工具不认识 `inputs_file`，用它检查含有该字段的文件要加 `--lenient`；旧标签的工具也不认识 `inputs` 这一种文件。
- **可复现的证据** `result.reproducibility`：可选，由构建机器在构建成功后填写，记录同一输入下多次独立构建的比较证据：输入集合的指纹 `input_fingerprint`（拼接规则见 docs/流程规则.md）、各次构建的 `builds[]`（最终件的 `sha256` 与 `size`、签名前的 `before_sign_sha256`、起止时间、`workflow_run`，至少两项，最后一项就是本记录的 `artifact`）、以及最终件和签名前产物是否逐字节一致的 `final_identical`、`pre_sign_identical`。省略表示没有做这项检查；它不改变发布状态的推导。校验工具新增交叉检查：指纹与按 `provenance`、`patches_applied` 重算的结果不一致（`record/input-fingerprint`）、最后一项与 `artifact.sha256` 不一致（`record/reproducibility-artifact`）、比较结论与摘要不一致（`result/reproducibility`、`result/reproducibility-pre-sign`）、构建失败却带有该字段（`result/reproducibility`）；各次构建的 `workflow_run` 相同时给出警告（`record/reproducibility-same-run`）。
- **就地签名的证据** Python 生态构建记录的 `artifact.signing` 与 `audit.machine_ok`：可选。签名进入产物本身时，`artifact.sha256` 是签名后的 wheel，`artifact.signature` 必须是 null；`signing` 记录 `kind`（目前只有 `in-place-elf`）、签名前的 `before_sign_sha256`、签名后是否重新检查了每个 ELF（`elf_checked_after_sign`）和签名方式的说明 `signer`。`signature` 不是 null 时报告 `artifact/signing-conflict`；签名后没有重新检查时给出警告 `artifact/signing-unchecked`。`audit.machine_ok` 记录全部 ELF 成员的位数、字节序和架构是否与平台标签一致。
- **构建记录的构建方式、`build/` 文件的来源记录和依赖制品的摘要** `provenance.build_mode`、`provenance.build_files[]`、`provenance.dependencies[].sha256`：均可选，由构建机器填写。`build_mode` 记录构建机器本身是否运行在 `runtime` 所指的运行时上（`native`）还是在其他机器上为它构建（`cross`），不参与 `record_id` 的计算；交叉构建的产物能否发布由各生态仓库决定，规范只记录事实。`build_files[]` 记录构建时实际读取的 `build/` 下文件及其 sha256，每项是 `file`（以 `build/` 开头的版本目录内路径）和 `sha256`；Python 生态的 port.json 用 `ecosystem.script`、`ecosystem.cross_file` 引用的文件都必须记在这里，缺少时报告 `provenance/build-files`，与 `patches_applied` 记录补丁的 sha256 同理。`dependencies[].sha256` 记录安装时实际使用的依赖制品的 sha256，按哈希从缓存安装时填写。旧标签的校验工具不认识这三个字段，用它检查含有它们的文件要加 `--lenient`。
- **迁移来源的固定提交号** `migration.from_commit`：可选，写在 port.json 或 compat.json 的 `migration` 里，是该条目在旧仓库里所在提交的完整提交号（40 位 SHA-1 或 64 位 SHA-256），无法确定时省略。

- **校验工具拒绝带本地后缀的版本目录名**：版本目录名含有生态定义的本地后缀起始字符时（Python 是 `+`，即 PEP 440 的本地版本段，写在 `schema/ecosystems/python.schema.json` 的 `x-local-version-separator`），报告错误 `version/local-suffix`，说明里指出目录名，并引用《目录规范》“版本目录”一节的规定（目录名里是上游版本号，不带本地后缀）。此前这样的目录名能通过校验；现在要去掉本地后缀才能通过。用 `--repo ROOT` 校验整个仓库、把版本目录或包目录作为路径参数时都检查；只校验单个文件时不检查目录名，与 `version/mismatch` 相同。生态 Schema 里没有写 `x-local-version-separator` 的生态不做这项检查。

### Changed

- **校验工具和分类工具按生态取分类器的层级分隔符、按生态比较版本号**：两个工具的共用代码里不再写死某一种生态的写法，改为从生态 Schema 顶层的扩展关键字读取：`x-classifier-separator`（上游分类器的层级分隔符，分类词表里按分类器匹配的规则用它做前缀匹配，每条规则用自己的 `ecosystem` 所对应的生态的分隔符）和 `x-version-order`（版本号每段后缀的比较次序，`when` 表达式里的版本号按文件所属生态的次序比较）。Python 生态的定义写在 `schema/ecosystems/python.schema.json` 里，与此前工具里写死的相同，Python 生态的分类结果和 `when` 表达式的求值结果都没有变化。生态没有登记、或者生态的 Schema 里没有写这两个关键字时，分类器只按整条相等匹配，版本号每一段先比数字部分、再按后缀的文字和数字比较。关键字的写法有问题时，两个工具以退出码 2 结束并说明原因（校验工具在开始校验之前读取所有已登记生态的定义，分类工具在处理文件之前读取 `--ecosystem` 所指定的生态的定义）。写法和增加生态的步骤见 `schema/ecosystems/README.md`。

### Fixed

- **分类器匹配和版本号比较的说明是生态中立的写法**：`docs/分类词表.md` 信号表里 `classifiers` 这一行不再写层级分隔符 ` :: `，`docs/流程规则.md` 里版本号比较的说明不再写后缀的次序 `dev`、`a`、`b`、`rc`、`post`，两者改为指向生态 Schema 顶层的扩展关键字（`x-classifier-separator`、`x-version-order`）。Python 的写法在 `docs/分类词表.md`、`docs/流程规则.md` 里标明 Python 的段落和 `schema/ecosystems/python.schema.json` 里。
- **`upstream.classifiers` 的说明是生态中立的写法**：Schema 里这个字段的说明、`docs/字段说明.md` 里对应的表格行和 `docs/分类词表.md` 信号表里 `classifiers` 这一行不再有只适用于 Python 的写法；PyPI 的写法在 `docs/分类词表.md` 的“Python 生态的写法”一节。字段的格式和校验工具的行为都没有变化。
- **共用的 Schema 说明和文档是生态中立的写法**：各生态共用的 Schema 文件里字段的说明（`name`、`version`、`requires_runtime`、`platform_tag`、`source.artifacts[].filename`、`artifact`、`audit`、`metadata_snapshot`、`identity.ecosystem`、运行时的 `name` 和 `abi_tag` 等），`docs/分类词表.md`、`docs/目录规范.md`、`docs/流程规则.md`、`docs/权限与安全.md`，以及 `taxonomy.json` 里适用人群维度的说明，不再有只适用于 Python 的写法；`name` 和 `version` 的说明只写所有生态共用的规则。Python 的细节移到了各文档里标明 Python 的段落和 `schema/ecosystems/python.schema.json`。字段的格式和校验工具的行为都没有变化。

## [0.3.0] - 2026-12-28

### Added

- **package.json 的上游关键词和依赖** `upstream.keywords`、`upstream.requires`：可选，数组，由采集工具写入。`keywords` 的每一项是一个关键词，`requires` 只写运行时依赖的包名。两者与 `classifiers` 一起是自动分类的依据。旧标签的校验工具不认识这两个字段，用它检查含有它们的文件要加 `--lenient`。
- **分类词表的维度推导规则** `taxonomy.json` 的 `facet_rules`：四个维度（`role`、`interface`、`audience`、`languages`）的推导规则和各生态的默认值，目前只有 Python 生态的规则。一级分类、二级主题、四个维度的取值和自动分类规则都没有变化，`taxonomy_version` 不变。旧标签的校验工具只读取它认识的键，用新的 `taxonomy.json` 照常工作。
- **分类工具** `tools/classify`：按分类词表的规则重现 package.json 的一级分类和二级主题，推导四个维度。默认只显示结果，`--write` 写入；`category_source` 是 `manual` 的包，分类字段不动；四个维度只填空的，加 `--overwrite-facets` 才覆盖已有的值。`--ecosystem` 指定按哪个生态的规则分类。只依赖标准库。用法错误时加了 `--json` 也在标准输出输出一个对象（`tool_version`、`ok`、`error`，`kind` 是 `usage`），与校验工具相同；`--json` 的结构见 `docs/分类词表.md`。
- **读取分类词表时的自检**：校验工具读取 `taxonomy.json` 时检查分类规则和维度规则的匹配条件只能写 `classifiers`、`keywords`、`requires` 三种信号（维度规则只写一种），每项写法是不为空的字符串；维度规则的取值必须在词表里。有问题时以退出码 2 结束并说明原因。`tools/gen-taxonomy` 生成前做同样的检查。
- **校验工具核对自动分类的依据**：`category_source` 是 `auto` 的包，`upstream` 里没有 `keywords` 或 `requires` 时报告错误 `taxonomy/basis-missing`（缺哪个报哪个）。对已有的 `auto` 条目：没有这两项的会报这个错误，补上之后才能通过校验。`category_source` 是 `manual` 的条目不要求这两项。
- **校验工具核对自动分类的结果**：`category_source` 是 `auto` 的包，一级分类或二级主题与按分类词表的规则重现的结果不一致时，报告错误 `taxonomy/auto-mismatch`。要采用与规则不同的结果，把 `category_source` 改成 `manual` 并在 `notes` 里写明原因。

## [0.2.0] - 2026-12-28

### Added

- **生成工具** `tools/gen-taxonomy` 和 `tools/gen-fixtures`：生成分类词表 `taxonomy.json` 和校验工具的测试样例（`tools/fixtures/files/`、`tools/fixtures/repo/`）。数据都写在工具里，只依赖标准库，运行时不需要网络。两个工具都带 `--check`：与仓库里的文件逐字节比较而不修改仓库，不一致时列出文件并以退出码 1 结束；测试会运行这项检查。

## [0.1.1] - 2026-12-28

### Fixed

- **运行时信息里的取值都是单行值**：运行时登记条目的 `abi_tag`、`kernel`，以及构建记录、验证记录里 `runtime` 对象的 `name`、`version`、`abi_tag`、`kernel`，不能含有换行符（LF 或 CR），违反时报告 `schema/not`。这些取值用来说明运行时环境，应当是单行的值。
- **校验工具以退出码 2 结束时的 `--json` 输出**：用法错误、规范文件自身有问题或工具自身出错时，加了 `--json` 也会输出一个对象（`tool_version`、`ok`、`error`），不再是空白。
- **持续集成的参照任务**把第三方的 `jsonschema` 限定在大版本 4，上游发布新的大版本后对照任务不会无故失败。

## [0.1.0] - 2026-12-26

首个版本。所有文件的 `schema_version` 是 1，分类词表的 `taxonomy_version` 是 1。

### Added

- **六种格式的 Schema**（JSON Schema draft 2020-12）：`package.json`、`port.json`、`compat.json`、构建记录、验证记录、运行时登记文件；各文件共用的定义（补丁清单、依赖声明、测试声明，以及哈希、时间、地址、构建矩阵、迁移信息、`when` 表达式、运行时信息、元数据快照）。
- **package.json 的维护者字段 `maintainers`**：可选。每一项是对象：`account`（账号名）必填，`email`（邮箱）、`url`（地址）可选。
- **Python 生态的扩展格式** `schema/ecosystems/python.schema.json`：port.json 和 compat.json 的 `ecosystem` 对象、构建记录的 `artifact` 和 `audit`、运行时登记条目的 Python 字段，以及对版本号（PEP 440）和依赖写法（PEP 508、Conan 配方）的约束。增加生态的方法见 `schema/ecosystems/README.md`。
- **分类词表** `taxonomy.json`：16 个一级分类、103 个二级主题、四个维度（角色 6 个、使用方式 5 个、适用人群 13 个、实现语言 590 个取值），以及 221 条 Python 的自动分类规则。
- **适用条件 `when`**：语法、通用的运行时变量（`runtime`、`runtime_name`、`runtime_version`、`abi_generation`、`api_level`、`arch`），版本号的比较规则。
- **记录编号 `record_id`**：构建记录和验证记录各有编号，由记录种类（`build-record` 或 `verify-record`）、生态、包名、版本、运行时五项按固定顺序拼接后计算 sha256，各项的取值不能含有换行符。相同的输入得到相同的编号，重新构建、重新验证不改变它；同一种记录对同一个包版本在同一个运行时上的编号稳定。拼接规则见 `docs/流程规则.md`。
- **构建记录的分类快照**：`metadata_snapshot` 记下构建时 package.json 的分类和当时使用的分类词表版本 `taxonomy_version`。分类词表的版本变化后，版本与之不同的构建记录作废，从记录存放处删除并重新构建，见 `docs/流程规则.md`。
- **校验工具** `tools/validate`：只依赖标准库，需要 Python 3.12 或更高版本。按 Schema 校验、交叉检查（目录结构与文件内容是否一致、补丁、`when` 表达式、分类取值、构建记录快照的词表版本、写死的本机路径、记录编号等），输出人可读的报告或 `--json` 的机器可读结果。
- **字段说明生成工具** `tools/gen-field-docs` 和生成的 `docs/字段说明.md`。
- **模板** `templates/`（三种文件的最小骨架）和**示例包** `examples/packages/m/moonkite-fib/`（含一个需要适配的版本和一个验证兼容的版本）。
- **测试样例** `tools/fixtures/` 和**测试** `tools/tests/`：60 个测试；12 个合法的单个文件、131 个不合法的单个文件样例、37 个小仓库样例。
- **文档**：`docs/目录规范.md`、`docs/流程规则.md`、`docs/权限与安全.md`、`docs/分类词表.md`。
- **开源发布所需的文件**：贡献指南 `CONTRIBUTING.md`、行为准则 `CODE_OF_CONDUCT.md`、安全策略 `SECURITY.md`、代码所有者 `.github/CODEOWNERS`；两个脚本和测试文件带 SPDX 许可证头。
- **持续集成** `.github/workflows/ci.yml`：在 Python 3.12 到 3.15 上运行测试、检查字段说明、校验示例包，并用第三方的 `jsonschema` 核对 Schema 校验的实现。

[Unreleased]: https://github.com/OpenHarmonyPCDeveloper/ohos-ports-spec/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/OpenHarmonyPCDeveloper/ohos-ports-spec/releases/tag/v0.3.0
[0.2.0]: https://github.com/OpenHarmonyPCDeveloper/ohos-ports-spec/releases/tag/v0.2.0
[0.1.1]: https://github.com/OpenHarmonyPCDeveloper/ohos-ports-spec/releases/tag/v0.1.1
[0.1.0]: https://github.com/OpenHarmonyPCDeveloper/ohos-ports-spec/releases/tag/v0.1.0
