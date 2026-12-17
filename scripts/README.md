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
| `uv run --locked python scripts/targets/profile_ts_texts.py --run-id <新批次名> --root-run-id <根评论批次名> --reply-run-id <回复批次名>` | 只读统计唐山两批焦点评论原文，自动初始化新批次，核对两批清单及其关联。 |
| `uv run --locked python scripts/targets/clean_ts_texts.py --run-id <新批次名> --profile-run-id <已核验摸底批次名>` | 原文保留，单列清洗正文、占位标记、字符回查位置和删除记录。每条根评论与回复均保留。 |
| `uv run --locked python scripts/targets/prepare_ts_eligibility.py --run-id <新批次名> --clean-run-id <已核验清洗批次名>` | 准备非占位 ID 清单。保留全量节点及历史资格列，不执行模型或抽样。 |
| `uv run --locked python scripts/targets/profile_ts_context.py --run-id <新批次名> --eligibility-run-id eligibility_20261213 --empty-target-is-root --nonempty-target-replies-only --use-unique-reply-parent --prefer-first-level --nearest-same-depth --merge-same-parent --nearest-known-depth` | [唐山标注上下文摸底](#唐山标注上下文摸底)。空 ID 直接到根，非空 ID 推定唯一匹配，多候选优先一级节点，同层不同分支按时间就近，各层同父合并后，对层级全部已知的剩余多节点候选统一按时间就近。 |
| `uv run --locked python scripts/targets/build_ts_trees.py --run-id <新批次名> --context-run-id context_nearest_20261216` | [唐山完整评论树](#唐山完整评论树)。迭代到无新增，交付完整树和全量关系。 |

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

## 唐山焦点评论原文摸底

本轮使用 `--root-run-id root_key_20261213 --reply-run-id reply_exact_20261213`。复跑时只替换输出批次名。输入的回复批次必须与根评论整理时绑定的批次一致。每条焦点记录计一次，不修改正文或另行去重。

- `data/interim/ts/<新批次名>/text_features.parquet` 每条记录一行，按[字段说明](../docs/data_dictionary.md#唐山焦点评论原文摸底)回连原文、作者与来源。统计规则见[实现](../src/opinion_morality/ts_text_profile.py)。
- `outputs/runs/ts/<新批次名>/00_prepare/text_profile.md` 列出根评论、回复与合计的分布。`text_profile.json` 保留原始计数、统计口径、版本、哈希和核验状态，日志在同批 `logs/text_profile.json`。回读明细并核对前后输入后写入 `verified`。长度、表情、引用等特征仅供后续讨论。

## 唐山焦点评论正文清洗

使用 `--profile-run-id text_profile_20261213` 从已核验清单定位根评论、回复、同根关联、来源表和原文特征。用唐山原帖表的内容 ID 连接原帖类型。运行前后核验前批哈希和原件。复跑时使用全新输出批次名，由脚本初始化。

- `data/processed/ts/<新批次名>/comments.parquet` 包含各焦点评论的原文、清洗正文、占位状态及原文位置映射。`text_edits.parquet` 逐段登记删除原因。按[字段说明](../docs/data_dictionary.md#唐山焦点评论正文清洗)回查来源与证据。读取占位状态用 `is_placeholder`。
- [清洗实现](../src/opinion_morality/ts_text_cleaning.py)先识别完整链接，再移除实体与半角空格，合并相邻相同标点。零长度文本不删行。链接匹配考虑本批导出的断空格，复用到其他语料前须复核边界。
- `outputs/runs/ts/<新批次名>/00_prepare/text_cleaning.json` 登记参数、输入输出哈希、处理数量和回读结果，同批日志位于 `logs/text_cleaning.json`。核对 `status` 为 `verified`，`verified_records` 等于两类记录总数，`excluded` 为 0。

## 唐山占位记录参与范围

本轮指定 `--clean-run-id text_clean_20261213`。脚本校验清洗、摸底和前批清单，自动初始化新批次。复跑使用新的输出批次名。

- `data/processed/ts/<新批次名>/eligibility.parquet` 保留全部焦点记录的 ID、关联根 ID、层级、占位原因和三个环节的资格。`eligible_ids.parquet` 只含通过占位检查的记录 ID。[字段说明](../docs/data_dictionary.md#唐山占位记录参与范围)列出回连方式。
- `outputs/runs/ts/<新批次名>/00_prepare/eligibility.json` 记录输入输出版本、哈希、各层级数量与排除原因。运行日志在同批 `logs/eligibility.json`。核对 `status` 为 `verified` 及各层级 `eligible + excluded = retained`。清单不决定抽样、留出或实际模型调用。

## 唐山标注上下文摸底

当前执行 `uv run --locked python scripts/targets/profile_ts_context.py --run-id context_nearest_20261216 --eligibility-run-id eligibility_20261213 --empty-target-is-root --nonempty-target-replies-only --use-unique-reply-parent --prefer-first-level --nearest-same-depth --merge-same-parent --nearest-known-depth`。复跑更换 `--run-id`。脚本自行初始化，拒绝覆盖。上游清单固定非占位 ID、清洗正文、根评论、回复、来源及唐山原帖表。前后均校验原件与上游哈希。

前两项规则分别处理空值直接到根和非空时排除根评论。`--use-unique-reply-parent` 采用无时间歧义的唯一更早回复。`--prefer-first-level` 依赖前三项，将同根同一已知作者的一级回复合为一个节点。多候选中优先取该作者的一级节点，用 `parent_member_ids` 回查该焦点之前的发言。单条原始记录、候选及其判定字段仍保留。

`--nearest-same-depth` 依赖前四项。在一级优先后的候选集合中，只比较层级均已知、同层且分属不同直接父节点的候选。同一作者同父的候选作为一个节点，以严格早于焦点的最后发言时间比较。跨分支并列时不选。只选择一轮，已连通的下游路径重新计算层级。

`--merge-same-parent` 依赖前五项。按各讨论中的时间顺序处理，将同一已知作者在同一非空直接父节点下的发言归为一组。所有严格更早候选归于同一组时推定该组为父节点，沿既有父链恢复下游层级，不追加分支时间匹配。保留上游中断的直接关系，按 `tree_depth` 统计最终层级。

`--nearest-known-depth` 依赖前六项。保留此前的选择。对合并后仍有多个候选节点且所有候选层级已知的回复，无论同层、跨层或既往互动如何，取焦点前最后发言时间唯一最近的节点。最近时间跨节点并列留空。仅对本轮开始时符合条件的回复选择一次，刷新同父分组和已有路径，不对新接通的候选再次选父。

省略 `--nearest-known-depth` 可复现 `context_same_parent_20261216`。再省略 `--merge-same-parent` 可复现 `context_branch_20261215`。再省略 `--nearest-same-depth` 可复现 `context_first_20261215`。再省略 `--prefer-first-level` 可复现 `context_parent_20261215`。再省略 `--use-unique-reply-parent` 可复现 `context_reply_20261215`，仅用 `--empty-target-is-root` 可复现 `context_root_20261214`，七项均省略可复现 `context_20261214`。

- `data/interim/ts/<新批次名>/context.parquet` 保留每个焦点的讨论归属、候选列表和中断原因。`post_coverage.parquet` 每个匹配原帖一行。按[数据字典](../docs/data_dictionary.md#唐山标注上下文摸底)回查。
- `outputs/runs/ts/<新批次名>/00_prepare/` 内 `context.md` 为汇总，`context.json` 记录实际参数、哈希与数量，同批 `logs/context.json` 记录状态。核对 `verified`，`all` 和 `eligible` 下的 `state` 与 `relation` 分别加总到各自的 `replies`。不把候选路径当作已恢复的评论树。

## 唐山完整评论树

```powershell
uv run --locked python scripts/targets/build_ts_trees.py --run-id trees_complete_20261216 --context-run-id context_nearest_20261216
```

复跑更换 `--run-id`。输入必须是完成上面七项规则且核验通过的上下文批次。入口检查原件、上游清单、正文和来源映射的哈希。各根讨论独立处理，每轮只对仍未选父的多候选发言重试。按轮初的同父分组和层级选择，再刷新节点和上下游路径，直到无新增。只在整棵树所有回复能回根时进入完整树表。

- [建树入口](targets/build_ts_trees.py)调用[匹配规则](../src/opinion_morality/ts_context.py)和[整树核验与输出](../src/opinion_morality/comment_trees.py)。输入路径、代表行和主表约定适用于唐山。其他事件需先核实列、根键、来源坐标和时间字段。
- `data/processed/ts/<新批次名>/` 下 `tree_index.parquet`、`all_links.parquet` 保留所有根和发言。 `complete_nodes.parquet` 与 `complete_comments.parquet` 只含完整树。见[字段和连接方式](../docs/data_dictionary.md#唐山完整评论树)。
- `outputs/runs/ts/<新批次名>/00_prepare/` 下 `trees.md` 为逐轮对账，`trees.json` 为含哈希的运行清单，`trees.html` 支持离线搜索完整树和查看原文，仅用于本地审阅。状态日志在同批 `logs/trees.json`。

## 唐山已审单树补入推定节点

本例运行命令如下，复跑须换用新批次名。

```powershell
uv run --locked python scripts/targets/review_missing_parent.py --run-id review_a_41589_20261216 --tree-run-id trees_complete_20261216 --root-id ts:root:41589 --reply-ids ts:reply:41589 ts:reply:41590
```

[处理入口](targets/review_missing_parent.py)读取已核验的树批次及其清洗表。[单树处理逻辑](../src/opinion_morality/reviewed_tree.py)仅应用明确列出的已审决定，限定同一根、同一非空目标作者且该作者在树内无发言。未列出的断点、需再合并的节点或原有层级冲突会中止本例输出。此入口不批量推定其他根讨论。

在 `data/processed/ts/<新批次名>/` 输出[该树发言与节点](../docs/data_dictionary.md#唐山已审单树补入推定节点)，同批 `00_prepare/review.md` 列出节点和路径，`review.json` 保存参数、数量和哈希，`logs/review.json` 保存状态。

## 唐山缺失作者结构占位

```powershell
uv run --locked python scripts/targets/place_missing_authors.py --run-id missing_authors_20261216 --tree-run-id trees_complete_20261216 --review-run-id review_a_41589_20261216 --example-root ts:root:136532
```

[批量入口](targets/place_missing_authors.py)校验原件、基础建树和已审树的清单及哈希。复跑更换 `--run-id`。示例根须有结构占位，所选根的原文只写入本地报告。按[占位逻辑](../src/opinion_morality/missing_authors.py)为同根同一缺席作者建立一个无真实发言成员的节点，保留现有节点和已选父链。作者字段缺漏的讨论不新增推定。已审树的全部原字段需与已审结果一致。

在 `data/processed/ts/<新批次名>/` 写入 [索引、发言和节点](../docs/data_dictionary.md#唐山缺失作者结构占位)。只覆盖基础索引中 `unplaced > 0` 的根，后续按根替换这些讨论。其余根和常规完整树的浏览页仍取基础批次。核验 `outputs/runs/ts/<新批次名>/00_prepare/placeholders.json` 和同批 `logs/placeholders.json` 的状态与输出指纹，见[本地实例](../outputs/runs/ts/missing_authors_20261216/00_prepare/placeholders.md)。

## 唐山 A1 根作者缺失回复

```powershell
uv run --locked python scripts/targets/place_root_author.py --run-id root_author_20261216 --placeholder-run-id missing_authors_20261216
```

[入口](targets/place_root_author.py)核对原始文件和上批 `00_prepare/placeholders.json` 的输入、输出及哈希。复跑须另取新 `--run-id`。[处理逻辑](../src/opinion_morality/root_author.py)仅对目标作者 ID 只见于根评论的 A1 添加占位，按焦点发言时间选择同根最近前序真实发言的节点作为占位上级。

`data/processed/ts/<新批次名>/` 的[三张表](../docs/data_dictionary.md#唐山-a1-根作者缺失回复)完整替代上次占位批次。按根替换，不追加。核对同批 `outputs/runs/ts/<新批次名>/00_prepare/root_author.json`、`logs/root_author.json` 和[逐条时间及主表行号](../outputs/runs/ts/root_author_20261216/00_prepare/root_author.md)。

## 唐山 A2 自身缺失发言

```powershell
uv run --locked python scripts/targets/place_root_author.py --run-id self_reply_20261216 --root-author-run-id root_author_20261216
```

[同一入口](targets/place_root_author.py)通过 `--root-author-run-id` 读取已核验的 A1 批次，仅执行[本人缺失发言接根](../src/opinion_morality/root_author.py)。与 A1 使用的 `--placeholder-run-id` 互斥。复跑须另取新 `--run-id`。结果为新批次的[索引、发言和节点](../docs/data_dictionary.md#唐山-a2-自身缺失发言)，完整替代上批对应数据。核对同批 `00_prepare/self_reply.json`、`logs/self_reply.json` 及[四条接入结果](../outputs/runs/ts/self_reply_20261216/00_prepare/self_reply.md)。

## 唐山 A3 缺失目标占位

```powershell
uv run --locked python scripts/targets/place_root_author.py --run-id a3_under_root_20261217 --self-reply-run-id self_reply_20261216
```

[入口](targets/place_root_author.py)通过 `--self-reply-run-id` 读取已核验的 A2 批次。A1、A2、A3 的输入参数互斥。复跑时另取新 `--run-id`。[A3 处理逻辑](../src/opinion_morality/root_author.py)只对上次因作者 ID 缺漏暂缓的回复按同根、同被回复作者 ID 分组，保留匿名发言和既有父链。内部 Python 调用使用 `step=Step.A1`、`step=Step.A2` 或 `step=Step.A3`，此前的 `self_reply=True` 对应 `step=Step.A2`。

新批次的[三张表](../docs/data_dictionary.md#唐山-a3-缺失目标占位)整体替换 A2 结果。核对同批 `00_prepare/a3_under_root.json`、`logs/a3_under_root.json` 以及[主表来源和可能重复表示的路径](../outputs/runs/ts/a3_under_root_20261217/00_prepare/a3_under_root.md)。

## 唐山 B 类单例补入缺失评论

```powershell
uv run --locked python scripts/targets/place_root_author.py --run-id b_review_95641_20261217 --a3-run-id a3_under_root_20261217 --reviewed-case ts:root:95641 ts:reply:95641
```

[入口](targets/place_root_author.py)通过 `--a3-run-id` 读取已核验的 A3 批次，须用 `--reviewed-case` 指定一对已审的根和回复 ID。复跑更换 `--run-id`。本例仅在根下补一个缺失节点，目标作者后来的发言保留原关系。没有为其他 B 类指定接入位置。

用 `data/processed/ts/b_review_95641_20261217/` 下的[三表](../docs/data_dictionary.md#唐山-b-类单例补入缺失评论)整体替换 A3 结果。核对同批 `00_prepare/b_reviewed.json`、`logs/b_reviewed.json` 和[逐层结果](../outputs/runs/ts/b_review_95641_20261217/00_prepare/b_reviewed.md)。

## 唐山 B 类缺失评论统一接根

```powershell
uv run --locked python scripts/targets/place_root_author.py --run-id b_under_root_20261217 --b-reviewed-run-id b_review_95641_20261217
```

[入口](targets/place_root_author.py)通过 `--b-reviewed-run-id` 读取已核验的 B 类首例批次。保留首例，处理剩余无父、未定层的 `later_only`。先核对同根目标作者的其他回复均晚于焦点，再按根与目标作者共用一个根下占位。已有父关系和真实发言成员保持不变。复跑更换 `--run-id`。

用 `data/processed/ts/b_under_root_20261217/` 下的[三表](../docs/data_dictionary.md#唐山-b-类缺失评论统一接根)整体替换上批。核对 `00_prepare/b_under_root.json`、`logs/b_under_root.json` 及[逐组主表行号和下游](../outputs/runs/ts/b_under_root_20261217/00_prepare/b_under_root.md)。

## 唐山 C 类沿用时间就近

```powershell
uv run --locked python scripts/targets/place_root_author.py --run-id c_nearest_20261217 --b-under-root-run-id b_under_root_20261217
```

[入口](targets/place_root_author.py)通过 `--b-under-root-run-id` 读取已核验的 B 类全批，复跑需更换 `--run-id`。在[占位处理后的树上](../src/opinion_morality/c_nearest.py)调用[原有多轮建树逻辑](../src/opinion_morality/ts_context.py)，按轮初分组和已知层级判断未决多候选。保留已选父关系的发言证据，继续普通同父同作者归组。直接接到缺失占位的待审发言仍独立。

用 `data/processed/ts/c_nearest_20261217/` 下的[三表](../docs/data_dictionary.md#唐山-c-类沿用时间就近)整体替换 B 类批次。核对同批 `00_prepare/c_nearest.json`、`logs/c_nearest.json` 及[各轮增量和逐条父成员行号](../outputs/runs/ts/c_nearest_20261217/00_prepare/c_nearest.md)。

## 唐山 D 类同秒唯一候选

```powershell
uv run --locked python scripts/targets/place_root_author.py --run-id d_same_time_20261217 --c-nearest-run-id c_nearest_20261217 --same-time-case ts:root:102678 ts:reply:102694 ts:reply:102692
```

[入口](targets/place_root_author.py)从已核验的 C 类批次读取三表。`--same-time-case` 依次指定审阅过的根、焦点回复和候选回复的记录 ID，仅允许一组。复跑需更换 `--run-id`。[候选检查](../src/opinion_morality/c_nearest.py)通过后，第 1 轮接入该对并传递层级，随后在该树内恢复[多轮严格时间就近](../src/opinion_morality/ts_context.py)。已选父成员保持原样。

结果见 `data/processed/ts/d_same_time_20261217/` 下的[三表](../docs/data_dictionary.md#唐山-d-类同秒唯一候选)。同批 [运行清单](../outputs/runs/ts/d_same_time_20261217/00_prepare/d_same_time.json)、[逐轮及逐条明细](../outputs/runs/ts/d_same_time_20261217/00_prepare/d_same_time.md)和[日志](../outputs/runs/ts/d_same_time_20261217/logs/d_same_time.json)记录参数、指纹和增量。
