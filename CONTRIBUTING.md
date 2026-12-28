# 贡献指南

本仓库是各生态适配仓库的规范来源，改动会影响所有使用它的仓库，所以提交改动之前请先了解下面的约定。

## 报告问题

- 规范的歧义、文档的错误、校验工具的缺陷，请提交 [Issue](https://github.com/OpenHarmonyPCDeveloper/ohos-ports-spec/issues)。说明涉及的文件和字段、期望的行为、实际的行为；校验工具的问题请附上能复现的输入和命令输出。
- 使用上的疑问和新想法，请在 [Discussions](https://github.com/OpenHarmonyPCDeveloper/ohos-ports-spec/discussions) 发起讨论。
- 安全问题不要公开提交，报告方式见 [SECURITY.md](SECURITY.md)。

## 提交改动

1. 先在 Issue 或 Discussion 里说明要改什么。会改变文件格式或校验行为的改动，确认方向之后再动手。
2. Fork 仓库，新建一个分支，在一个 Pull Request 里只做一件事。
3. 在本地运行检查（见下一节），全部通过再提交。
4. Pull Request 的说明里写清楚改了什么、为什么改、是否影响兼容性。
5. 改动由 [.github/CODEOWNERS](.github/CODEOWNERS) 列出的维护者评审后合并。

提交改动即表示你声明：这些内容是你自己创作或有权提交的，并且同意它以 [MIT 许可证](LICENSE)发布。本仓库不要求签署 CLA 或 DCO。

参与本项目社区时，请遵守[行为准则](CODE_OF_CONDUCT.md)。

## 本地检查

只需要 Python 3.12 或更高版本，不依赖任何第三方包。在仓库根目录运行：

```sh
python3 -m unittest discover -s tools/tests                # 运行全部测试
python3 tools/gen-field-docs --check docs/字段说明.md      # 检查字段说明是否与 Schema 一致
python3 tools/gen-taxonomy --check                         # 检查分类词表是否与生成结果一致
python3 tools/gen-fixtures --check                         # 检查测试样例是否与生成结果一致
python3 tools/validate examples/packages/m/moonkite-fib \
    --runtimes tools/fixtures/repo/ok/repo/builders/runtimes.json --strict    # 校验示例包
```

[持续集成](.github/workflows/ci.yml)在每次推送和 Pull Request 时运行同样的检查。其中“与参照实现核对”的测试（`TestReferenceAgreement`）用第三方的 `jsonschema` 库核对本仓库自带的 Schema 校验实现，没有安装这个库时整个测试类自动跳过，不是依赖。测试还会检查字段说明、`taxonomy.json` 和测试样例是否与生成结果逐字节一致，生成的文件见 [README](README.md#生成的文件)。

## 修改规范时的约定

- 字段的含义只写在 Schema 的 `description` 里，字段说明文档由工具生成。改了 `schema/` 下的任何文件或 `taxonomy.json`，运行 `python3 tools/gen-field-docs --output docs/字段说明.md` 重新生成，不要手工修改 `docs/字段说明.md`。
- `taxonomy.json` 由 `tools/gen-taxonomy` 生成，不要手工修改。改分类词表是改这个工具里的数据，然后运行 `python3 tools/gen-taxonomy` 重新生成，步骤和注意事项见[分类词表](docs/分类词表.md#修改词表)。
- package.json 的分类和四个维度由 `tools/classify` 按分类词表填写：采集工具写入 `upstream`（含 `keywords`、`requires`）之后运行它；改了分类规则或维度的推导规则之后，示例包和测试样例里 `category_source` 是 `auto` 的条目要跟着重新分类。用法和写入的规则见[分类词表](docs/分类词表.md#重现分类)。要采用与规则不同的分类，把 `category_source` 改成 `manual` 并在 `notes` 里写明原因，不要在 `auto` 的条目里手工改分类。
- 兼容性：“大版本”指仓库标签的主版本号，v0.x 阶段同样遵守这套规则。同一个大版本内只增加字段，不删除、不改名。删除或改名一个字段时，相关文件的 `schema_version` 加 1，同时发布一个新的次版本（标签的次版本号加 1），旧字段保留到下一个主版本。`--lenient` 让旧标签的校验工具忽略它不认识的新增字段；字段改名或删除使 `schema_version` 加 1 之后，要用新标签的校验工具检查按新写法写的文件。改动分类词表的取值或规则、且会让已有包的分类结果发生变化时，`taxonomy_version` 加 1。详见 [README](README.md#版本)。
- 版本号：兼容的新增让次版本号加 1，不兼容的改动让主版本号加 1，修正问题让修订号加 1。每个版本的改动记在 [CHANGELOG.md](CHANGELOG.md)。
- 目录规范和流程规则是所有生态共用的。新增或命名共用的概念（状态名、目录、文件种类、通用字段、`when` 变量）时，名称要对每个生态都成立；某个生态特有的写法只放在 `schema/ecosystems/` 下，增加生态的方法见 [`schema/ecosystems/README.md`](schema/ecosystems/README.md)。
- 改了校验规则，要相应地增加或修改测试样例。样例由 `tools/gen-fixtures` 生成，不要手工改样例文件：在工具里改用例的定义，然后运行 `python3 tools/gen-fixtures` 整体重新生成。写法见[那里的说明](tools/fixtures/README.md)。
- 示例包自身的名称、地址和哈希是虚构的；依赖项和分类词表的示例包可以引用真实软件的名称。新增示例时，示例包不要使用真实软件的名称和地址，地址用 `example.invalid`。
