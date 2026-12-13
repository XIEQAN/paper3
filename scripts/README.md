# 可运行入口

在根目录用 `uv run --locked` 调用。脚本从自身位置定位工作区。

| 命令 | 实际行为 |
| --- | --- |
| `uv run --locked python scripts/check.py` | Ruff 检查与格式核对、mypy、pre-commit 配置检查、pytest 与分支覆盖率。仅使用合成测试。 |
| `uv run --locked python scripts/workspace.py verify-raw` | 只读核对本机 XLSX 路径集合与 SHA-256，新增、缺失或内容变化会报错。 |
| `uv run --locked python scripts/workspace.py plan --event ts --run-id preview` | 仅预览批次路径。这里的 ts 是命令示例。 |
| `uv run --locked python scripts/workspace.py init --event <event> --run-id <run_id>` | 用当批实际值替换占位符。创建本地参数文件、目录及 layout.json，不启动数据处理。 |
| `uv run --locked python scripts/targets/deduplicate_ts_replies.py --run-id <run_id>` | 只处理唐山两张评论表中的回复。使用全新批次名，脚本自行初始化，无需先运行 `init`。按 22 列原值合并，保留所有出处并逐行回查。 |
| `uv run --locked python scripts/targets/consolidate_ts_roots.py --run-id <新批次名> --reply-run-id <已核验回复批次名>` | 自行初始化新的根评论批次。按唐山原帖 ID 和根评论 ID 组合整理、回查来源及字段差异，核对指定批次的回复与根讨论关联。 |

事件代码为 `ts` 唐山、`xa` 西安、`xz` 徐州。批次名限 1–48 位小写字母、数字、下划线和短横线，以字母或数字开头，不使用系统保留名。已有路径会阻止初始化。中断后先查现存文件，保留未完成记录，再决定补跑或换编号。

## 唐山回复全行同值合并

输入见[原始数据索引](../docs/data_dictionary.md#原始数据索引)。`ts_all_cmt` 决定出现次数，另一份评论表只核对来源。原件哈希、表头、字段类型或跨表覆盖异常时中止。[规则与列定义](../docs/data_dictionary.md#唐山回复全行同值合并)适用于当前导出版本。

- `data/interim/ts/<run_id>/replies.parquet` 每组一条，含原始 22 列、记录 ID、出现次数与额外重复次数。
- `data/interim/ts/<run_id>/reply_sources.parquet` 通过 `record_id` 关联两张表中每个回复来源的文件、工作表、Excel 行号与是否计数。仅统计 `counted=true` 的行可复算出现次数。
- `outputs/runs/ts/<run_id>/00_prepare/reply_deduplication.json` 登记配置、版本、输入与结果哈希、次数分布、回查行数及耗时。运行日志在同批 `logs/deduplication.json`。以阶段清单的 `verified` 为本步骤核验通过的标记。

这一步只生成回复中间表。完整准备和后续入口见[阶段表](../docs/工作流.md#从原始输入到交付)。

## 唐山根评论按组合键整理

使用两张唐山评论表及指定回复批次的阶段清单、回复中间表和来源表。运行前后校验原件与上批哈希。复跑时保留原批次，使用新的 `--run-id`。本次回复批次为 `reply_exact_20261213`。

四张中间表放在 `data/interim/ts/<新批次名>/`。详见[数据字典](../docs/data_dictionary.md#唐山根评论按组合键整理)。

- `roots.parquet` 每个原帖 ID 和根评论 ID 组合一条，保留根评论原值及两表来源行数、差异数、已合并的回复记录数。
- `root_sources.parquet` 每个来源坐标一行，包括无回复的根评论。
- `root_differences.parquet` 每个有差异的来源字段一行，含对照值。无差异时保留空表及列定义。
- `reply_roots.parquet` 每条回复关联一个根讨论。表中没有直接父评论推断。

阶段清单在 `outputs/runs/ts/<新批次名>/00_prepare/root_consolidation.json`。核对 `status` 为 `verified`，`verified_sources` 与 `source_rows` 相等，`reply_links` 与指定回复批次的保留记录数相等。运行日志在同批 `logs/root_consolidation.json`。
