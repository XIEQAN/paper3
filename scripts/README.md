# 可运行入口

在根目录用 `uv run --locked` 调用。脚本从自身位置定位工作区。

| 命令 | 实际行为 |
| --- | --- |
| `uv run --locked python scripts/check.py` | Ruff 检查与格式核对、mypy、pre-commit 配置检查、pytest 与分支覆盖率。仅使用合成测试。 |
| `uv run --locked python scripts/workspace.py verify-raw` | 只读核对本机 XLSX 路径集合与 SHA-256，新增、缺失或内容变化会报错。 |
| `uv run --locked python scripts/workspace.py plan --event ts --run-id preview` | 仅预览批次路径。这里的 ts 是命令示例。 |
| `uv run --locked python scripts/workspace.py init --event <event> --run-id <run_id>` | 用当批实际值替换占位符。创建本地参数文件、目录及 layout.json，不启动数据处理。 |

事件代码为 `ts` 唐山、`xa` 西安、`xz` 徐州。批次名限 1–48 位小写字母、数字、下划线和短横线，以字母或数字开头，不使用系统保留名。已有路径会阻止初始化。中断后先查现存文件，保留未完成记录，再决定补跑或换编号。

后续入口及对应产物见[阶段表](../docs/工作流.md#从原始输入到交付)。实现后在本页登记可执行命令及必要参数。
