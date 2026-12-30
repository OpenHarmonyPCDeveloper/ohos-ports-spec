# ohos-ports-spec

[![CI](https://github.com/OpenHarmonyPCDeveloper/ohos-ports-spec/actions/workflows/ci.yml/badge.svg)](https://github.com/OpenHarmonyPCDeveloper/ohos-ports-spec/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**适配仓库的规范：元数据的格式、目录的组织方式、流程要遵守的规则。**

## 概述

OHPCD 社区为鸿蒙 PC 建设各语言三方库的适配仓库，第一个是 Python 的 ohos-pypi-ports，后续还有 Rust、Go、C/C++。这些仓库使用同一套元数据格式，本仓库是这套规范的来源：

- 规定七种元数据文件的格式（JSON Schema，draft 2020-12）、目录的组织方式，以及适配流程要遵守的规则；
- 提供校验工具 `tools/validate`，检查一个适配仓库是否符合规范；
- 提供分类工具 `tools/classify`，按分类词表重现 package.json 的分类并推导四个维度；
- 只定义规范和格式，**不包含任何生态的具体构建方法**，也没有任务单（task）的格式；
- 目前提供 Python 一个生态的扩展。生态用 `schema/ecosystems/<生态名>.schema.json` 登记，增加其他生态的方法见 [`schema/ecosystems/README.md`](schema/ecosystems/README.md)。

| 文件 | `kind` | 作用 |
|---|---|---|
| package.json | `package` | 软件级元数据，跨版本共用 |
| port.json | `port` | 需要适配的包：怎样取源码、打补丁、构建、测试 |
| compat.json | `compat` | 验证过无需适配的包：怎样安装、测试 |
| 构建记录 | `build-record` | 一次构建的结果，由 CI 生成 |
| 验证记录 | `verify-record` | 一次验证的结果，由 CI 生成 |
| 运行时登记文件 | `runtimes` | 可用的运行时和工具链 |
| 额外输入声明 | `inputs` | 主源码之外、构建前要固定并组装的输入，放在版本目录的 build/ 下 |

对外发布的状态有两种，对所有生态通用：`adapted`（已适配，对应 port.json 和构建记录）和 `compatible`（已验证兼容，对应 compat.json 和验证记录）。状态不写在文件里，由使用方根据记录推导，规则见[流程规则](docs/流程规则.md)。

## 目录结构

```
ohos-ports-spec/
├── README.md                 本文件
├── CHANGELOG.md              每个版本的改动，注明是否兼容
├── CONTRIBUTING.md           贡献指南
├── CODE_OF_CONDUCT.md        行为准则
├── SECURITY.md               安全策略和漏洞报告方式
├── LICENSE
├── .github/
│   ├── CODEOWNERS            代码所有者
│   └── workflows/ci.yml      持续集成
├── docs/
│   ├── 字段说明.md            由 Schema 生成，不要手工修改
│   ├── 目录规范.md
│   ├── 流程规则.md
│   ├── 分类词表.md
│   └── 权限与安全.md
├── schema/
│   ├── common/               各文件共用的定义
│   │   ├── basics.schema.json  哈希、时间、地址、矩阵、迁移、when 等
│   │   ├── patch.schema.json
│   │   ├── requirements.schema.json
│   │   ├── test.schema.json
│   │   └── inputs.schema.json  额外输入声明
│   ├── package.schema.json   软件级元数据
│   ├── port.schema.json      需要适配的包
│   ├── compat.schema.json    验证兼容的包
│   ├── build-record.schema.json
│   ├── verify-record.schema.json
│   ├── runtimes.schema.json  运行时和工具链的登记文件
│   └── ecosystems/
│       ├── README.md         怎样增加一个生态的扩展格式
│       └── python.schema.json
├── taxonomy.json             分类词表（由 tools/gen-taxonomy 生成）
├── tools/
│   ├── validate              校验工具（只依赖标准库）
│   ├── gen-field-docs        从 Schema 和分类词表生成 docs/字段说明.md
│   ├── gen-taxonomy          生成分类词表 taxonomy.json
│   ├── gen-fixtures          生成校验工具的测试样例
│   ├── classify              按分类词表重现 package.json 的分类，推导四个维度
│   ├── fixtures/             校验工具的测试样例（由 gen-fixtures 生成）
│   └── tests/                工具的测试
├── templates/                三种文件的最小骨架
└── examples/packages/        一个示例包的完整目录
```

## 文档

| 文档 | 内容 |
|---|---|
| [字段说明](docs/字段说明.md) | 每个字段的类型、是否必填和含义，以及分类词表的取值。由 Schema 生成 |
| [目录规范](docs/目录规范.md) | 适配仓库的目录布局、文件命名，以及校验工具对目录的检查 |
| [流程规则](docs/流程规则.md) | 状态、版本号与重新发布、流水线环节、构建矩阵与适用条件 `when`、记录编号 |
| [分类词表](docs/分类词表.md) | 分类词表的结构、自动分类规则、四个维度的推导规则、重现分类的工具 |
| [权限与安全](docs/权限与安全.md) | 令牌、外部贡献者的代码、制品的完整性 |
| [怎样增加一个生态](schema/ecosystems/README.md) | 生态扩展格式的组织方式和步骤 |

## 在流水线中使用

在生态仓库的流水线里，按版本标签检出本仓库，然后用校验工具检查生态仓库自己：

```sh
git clone --depth 1 --branch v0.1.0 https://github.com/OpenHarmonyPCDeveloper/ohos-ports-spec spec
python3 spec/tools/validate --repo .          # 退出码非零表示有错误
python3 spec/tools/validate --repo . --json   # 机器可读的结果
```

其他仓库按版本标签引用本仓库的 Schema、分类词表和校验工具，不保存副本。

Schema 文件的 `$ref` 用的是相对路径，可以直接交给支持 draft 2020-12 的校验器。以 `x-` 开头的关键字是本仓库的扩展，其他校验器会忽略它们。`format` 在 `tools/validate` 里是断言，在别的校验器里默认只是说明。`pattern` 里行尾的 `$` 按 ECMA-262 的语义执行，只匹配字符串的真正末尾，末尾带换行符的值不通过。构建记录、验证记录和运行时登记文件里的生态名是否已登记，以及构建记录快照的词表版本、记录编号，这些规则只由 `tools/validate` 检查，单独使用 Schema 的第三方校验器检查不到。

## 校验工具 tools/validate

需要 Python 3.12 或更高版本，只依赖标准库。持续集成在 Python 3.12 到 3.15 上运行测试。

### 用法

```sh
python3 tools/validate --repo .                              # 整个仓库
python3 tools/validate packages/m/moonkite-fib               # 一个包目录
python3 tools/validate packages/m/moonkite-fib/1.2.0         # 一个版本目录
python3 tools/validate path/to/port.json                     # 单个文件
python3 tools/validate builders/runtimes.json                # 运行时登记文件
```

不给路径时校验当前目录。工具根据目录的内容判断它是仓库、包目录还是版本目录。

### 检查什么

1. **JSON 本身**：必须是严格 JSON（RFC 8259）、UTF-8 编码，没有重复的键、注释、尾逗号和 BOM。违反时报告错误 `json/syntax`、`json/encoding`、`json/duplicate-key`、`json/bom`。排版与约定不一致是警告：`format/layout`（不是两个空格缩进，或者把非 ASCII 字符写成了转义）、`format/eof-newline`（文件末尾不是恰好一个换行）、`format/line-ending`（换行符不是 LF）。
2. **按 Schema 校验**：七种文件各自对照 `schema/` 下的 Schema，包括生态扩展部分，问题代码是 `schema/<关键字>`。没有通过 Schema 校验时不做交叉检查，并给出警告 `cross/skipped`。
3. **交叉检查**：目录名与文件里的包名、版本是否一致，包目录下有没有 package.json，版本目录里 port.json 和 compat.json 是否只有一个，补丁文件是否存在、sha256 是否一致、编号是否连续，`when` 表达式是否合法、是否在构建矩阵上成立，分类和各维度的取值是否在分类词表里，`category_source` 是 `auto` 的包是否具备重现分类的依据（`upstream` 里的 `keywords`、`requires`），一级分类和二级主题是否与按分类词表的规则重现的结果一致，构建记录快照记的词表版本是否与当前词表一致，脚本里有没有写死的本机路径，记录的 `record_id` 是否正确等。完整的清单见[目录规范](docs/目录规范.md)和[流程规则](docs/流程规则.md)末尾的表。
4. **其他**：模板里没有替换的占位符（`template/placeholder`，错误）；路径不存在（`io/not-found`）或读取失败（`io/read`）；给出的目录里没有可校验的内容（`target/unknown`、`repo/no-packages`）。

### 选项

| 选项 | 作用 |
|---|---|
| `--repo ROOT` | 校验整个仓库（有 `packages/` 的根目录） |
| `--runtimes FILE` | 运行时登记文件。不给时在仓库里找：先找仓库根目录的 `runtimes.json`、`builders/runtimes.json`，都没有时在 `packages/` 之外搜索名为 `runtimes.json` 的文件，相对仓库根目录的路径不超过四段（即最多在三层目录之下）。校验单个文件时，仓库根目录是它所在的、含 `packages/` 的最近一级目录。找不到时与构建矩阵有关的检查不做，并给出警告 `matrix/no-registry` |
| `--taxonomy FILE` | 分类词表，默认用本仓库的 `taxonomy.json` |
| `--forbid-path PREFIX` | 额外禁止写死的路径前缀，可以重复。默认禁止 `/storage/Users/` 和 `/data/service/` |
| `--json` | 输出机器可读的 JSON |
| `--strict` | 有警告时退出码也非零 |
| `--lenient` | 忽略 Schema 里没有定义的字段 |
| `--version` | 显示版本 |

### 报告和退出码

```
$ python3 tools/validate --repo tools/fixtures/repo/matrix-note/repo
运行时登记文件：tools/fixtures/repo/matrix-note/repo/builders/runtimes.json
通过  tools/fixtures/repo/matrix-note/repo/builders/runtimes.json（runtimes）
…
tools/fixtures/repo/matrix-note/repo/packages/m/moonkite-fib/1.2.0/port.json（port）
  错误   构建矩阵没有包含默认矩阵（python-3.12、python-3.13、python-3.14、python-3.15）里的全部运行时，缺少 python-3.13、python-3.14、python-3.15，必须用 matrix_note 写明原因  [matrix/note-required]
  警告 /test/known_failures/0/when  在构建矩阵的所有单元（python-3.12）上都不成立  [when/never-true]
…
合计：检查了 7 项，6 项通过，1 个错误，1 个警告
```

每条问题前面是级别（错误或警告）和位置：文件内的 JSON pointer，或者脚本的“文件:行号”；后面方括号里是代码，形如 `类别/具体问题`，便于在流水线里按代码处理。

退出码：`0` 没有错误；`1` 有错误（加了 `--strict` 时，有警告也算）；`2` 用法错误、规范文件自身有问题或工具自身出错。

`--json` 输出一个对象：`tool_version`（工具的版本）、`ok`、`items_checked`、`error_count`、`warning_count`、`runtimes_file`，以及 `files` 数组（每项有 `path`、`kind` 和 `issues`；每个问题有 `severity`、`code`、`path`、`location`、`message`）。

`ok` 与退出码同口径：没有错误时为 true；加了 `--strict` 时还要没有警告。

退出码是 `2` 时没有检查结果。加了 `--json`，标准输出仍是一个对象，只有三项：`tool_version`、`ok`（此时是 false）和 `error`。`error` 有 `kind` 和 `message`，`kind` 是 `usage`（用法错误）、`spec`（规范文件自身有问题，例如 Schema 或分类词表读不出来）或 `tool`（工具自身出错），`message` 是错误的说明。说明错误的文字同时写在标准错误里。

### 测试

```sh
python3 -m unittest discover -s tools/tests
```

测试覆盖 `when` 表达式的解析和版本比较、全部测试样例、示例包、模板替换后的校验、命令行行为、仓库里所有 JSON 文件的排版约定，以及字段说明、分类词表和测试样例是否与生成结果一致；分类规则的匹配与合并、四个维度的推导和 `tools/classify` 的行为也在其中。样例的说明见 [`tools/fixtures/README.md`](tools/fixtures/README.md)。

## 自动分类 tools/classify

`tools/classify` 按分类词表的规则重现 package.json 的一级分类和二级主题，并推导四个维度（`role`、`interface`、`audience`、`languages`）。依据是 `upstream` 里的 `classifiers`、`keywords`、`requires`，由采集工具写入；有了这三项，任何人用同一个版本的词表都能得到相同的结果。只依赖标准库，离线运行。

```sh
python3 tools/classify --ecosystem python --repo .                 # 显示结果，不写入
python3 tools/classify --ecosystem python --repo . --write         # 写入
python3 tools/classify --ecosystem python --repo . --json          # 机器可读的结果
```

`--ecosystem` 指定按哪个生态的规则分类，package.json 本身没有生态字段。`--write` 写入重现的一级分类、二级主题、`category_source`（`auto`）和当前的 `taxonomy_version`；`category_source` 是 `manual` 的包，这几个字段不动。四个维度只填缺失或为空的，加 `--overwrite-facets` 才覆盖已有的值。退出码：`0` 成功；`1` 有文件处理不了，例如 `upstream` 里没有 `keywords` 或 `requires`；`2` 用法错误、规范文件自身有问题或工具自身出错。加了 `--json`，退出码是 `2` 时标准输出也是一个对象（`tool_version`、`ok`、`error`），与校验工具相同。

校验工具对 `category_source` 是 `auto` 的包做同样的核对：`upstream` 里没有 `keywords` 或 `requires` 时报告错误 `taxonomy/basis-missing`，分类与重现的结果不一致时报告错误 `taxonomy/auto-mismatch`。规则、`--json` 的结构、各选项的细节和 Python 生态里 `keywords`、`requires` 的写法见[分类词表](docs/分类词表.md#重现分类)。

## 生成的文件

下面三样内容由工具生成，不要手工修改；改了来源之后重新生成。测试会检查它们与生成结果逐字节一致。

| 内容 | 生成工具 | 来源 |
|---|---|---|
| [docs/字段说明.md](docs/字段说明.md) | `tools/gen-field-docs` | `schema/` 下的 Schema 和 `taxonomy.json` |
| `taxonomy.json` | `tools/gen-taxonomy` | 工具里写的一级分类、二级主题、四个维度的取值和自动分类规则，见[分类词表](docs/分类词表.md) |
| `tools/fixtures/files/`、`tools/fixtures/repo/` | `tools/gen-fixtures` | 工具里写的样例定义和 `examples/` 里的示例包，见[测试样例的说明](tools/fixtures/README.md) |

```sh
python3 tools/gen-field-docs --output docs/字段说明.md     # 重新生成字段说明
python3 tools/gen-taxonomy                                  # 重新生成分类词表
python3 tools/gen-fixtures                                  # 重新生成测试样例；只替换 files/ 和 repo/，不动 tools/fixtures/README.md
python3 tools/gen-field-docs --check docs/字段说明.md       # 只检查是否最新
python3 tools/gen-taxonomy --check
python3 tools/gen-fixtures --check
```

三个工具的 `--check` 都不修改仓库，与生成结果不一致时退出码为 1；`gen-taxonomy` 和 `gen-fixtures` 会列出不一致的文件。

字段的含义只写在 Schema 的 `description` 里，`docs/字段说明.md` 由 `tools/gen-field-docs` 从 Schema 和分类词表生成，其他文档不重复抄写字段表。

## 模板和示例

`templates/` 下的三个文件是最小骨架，目前是 Python 生态的模板：只含必填字段，`templates/port.json` 另含可选的 `provides`。把占位符换成实际值之后，文件必须能通过校验；校验工具会发现没有替换的占位符。之后按需添加可选字段。

| 占位符 | 含义 | 出现在 |
|---|---|---|
| `__NAME__` | 包名，与包目录名一致 | 三个模板 |
| `__VERSION__` | 上游版本号，与版本目录名一致 | port.json、compat.json |
| `__MODULE__` | 安装后必须能导入的模块名，即 `provides` | port.json、compat.json |
| `__SHA256__` | 文件的 sha256：port.json 里是源码包的，compat.json 里是 wheel 的 | port.json、compat.json |
| `__SDIST_URL__` | 源码包的下载地址 | port.json |
| `__WHEEL_FILENAME__` | 上游 wheel 的文件名 | compat.json |
| `__CATEGORY__` | 一级分类的 id | package.json |
| `__NOTES__` | 备注；人工分类时写明原因 | package.json |
| `__REGISTRY_URL__` | 上游仓库中的项目地址 | package.json |
| `__SOURCE_REPO__` | 上游代码仓库的地址 | package.json |
| `__SUMMARY__` | 上游的一句话简介 | package.json |
| `__LICENSE__` | SPDX 许可证表达式 | package.json |
| `__TIMESTAMP__` | 采集上游信息的时间（UTC） | package.json |

其他生态目前没有模板，新增生态时按需参照这三个文件编写，见[怎样增加一个生态](schema/ecosystems/README.md)。

`examples/packages/m/moonkite-fib/` 是一个完整的示例包。同一个包里，`1.2.0` 是需要适配的版本（带有两个补丁、适用条件、已知失败和测试脚本），`1.1.0` 是验证兼容的版本：

```sh
python3 tools/validate examples/packages/m/moonkite-fib
python3 tools/validate examples/packages/m/moonkite-fib \
    --runtimes tools/fixtures/repo/ok/repo/builders/runtimes.json   # 连构建矩阵有关的检查一起做
```

示例包自身的名称、地址和哈希是虚构的；示例、模板和测试样例里的地址一律用 `example.invalid`。依赖项和分类词表的示例包引用真实软件的名称（例如 `pytest`、`scikit-learn`），只用来演示写法。示例里的运行时登记信息（运行时键、系统 API 版本、内核版本、运行时的版本号）只用来演示格式，真实取值以各生态仓库的登记文件为准。

## 版本

- 版本用语义化版本号的标签（`v主版本.次版本.修订号`）。每个版本的改动和兼容性见 [CHANGELOG](CHANGELOG.md)。
- 兼容规则：
  - “大版本”指仓库标签的主版本号；v0.x 阶段同样遵守这套规则。
  - 同一个大版本内只增加字段，不删除、不改名。每个文件有 `schema_version`（整数，从 1 开始）。
  - 删除或改名一个字段时，该文件的 `schema_version` 加 1，同时发布一个新的次版本，也就是标签的次版本号加 1；旧字段保留到下一个主版本。
  - 读取方必须忽略不认识的字段。`--lenient` 让旧标签的校验工具忽略它不认识的新增字段；字段改名或删除使 `schema_version` 加 1 之后，要用新标签的校验工具检查按新写法写的文件。
- 分类词表有自己的 `taxonomy_version`，升级时的处理见[分类词表](docs/分类词表.md#修改词表)。
- 生态仓库引用哪个标签，就以那个标签下的 Schema、分类词表和校验工具为准。

## 参与贡献

报告问题、提交改动的方法和修改规范时的约定见[贡献指南](CONTRIBUTING.md)。所有参与本项目社区的人都要遵守[行为准则](CODE_OF_CONDUCT.md)；仓库的代码所有者列在 [.github/CODEOWNERS](.github/CODEOWNERS)。

## 支持与联系

- **问题和缺陷**：[GitHub Issues](https://github.com/OpenHarmonyPCDeveloper/ohos-ports-spec/issues)
- **使用上的疑问和讨论**：[GitHub Discussions](https://github.com/OpenHarmonyPCDeveloper/ohos-ports-spec/discussions)
- **邮件**：goblinrs@foxmail.com
- **安全问题**：不要公开提交，报告方式见 [SECURITY.md](SECURITY.md)

## 许可证

[MIT](LICENSE)
