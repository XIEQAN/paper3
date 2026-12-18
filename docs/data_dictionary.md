# 数据字典

> **2026-12-17 更新。** 唐山[预处理已完成](数据处理滚动说明.md#2026-12-17-唐山数据预处理阶段完成)，见[数据集登记](#数据集登记)和[公共数据读取模块设计](工作流.md#公共数据读取模块)。三事件均保留原始工作簿。唐山首批的抽取口径见[评价对象抽取的两层记录](#评价对象抽取的两层记录)。表间对照保留此前观察，早期责任归因字段另列为草案。

## 原始数据索引

当前有 9 个工作簿、13 张工作表。表中行列数为 Excel 声明范围，包含表头，也可能包含空白行列。实际有效行、独立内容和可识别根评论数随新一轮来源核验记录。

| 事件 | 来源文件 | 工作表 | 声明最大行号 | 声明最大列号 |
| --- | --- | --- | ---: | ---: |
| 唐山 | [tangshan_zhuihu_question_table.xlsx](../data/raw/ts/tangshan_zhuihu_question_table.xlsx) | `tangshan_zhuihu_question_table` | 35,523 | 14 |
| 唐山 | [tangshanzhihu_comment_table.xlsx](../data/raw/ts/tangshanzhihu_comment_table.xlsx) | `tangshanzhihu_comment_table` | 163,945 | 22 |
| 唐山 | [tangshanzhihu_comment_table_article_video.xlsx](../data/raw/ts/tangshanzhihu_comment_table_article_video.xlsx) | `ts_all_cmt` | 181,407 | 22 |
| 西安 | [xian_zhuihu_question_table.xlsx](../data/raw/xa/xian_zhuihu_question_table.xlsx) | `xian_zhuihu_question_table` | 4,745 | 14 |
| 西安 | 同上 | `copy` | 4,745 | 16 |
| 西安 | 同上 | `Q` | 2 | 4 |
| 西安 | [xian_zhihu_comment_table.xlsx](../data/raw/xa/xian_zhihu_comment_table.xlsx) | `xian_zhihu_comment_table` | 94,309 | 22 |
| 西安 | [xian_zhihu_comment_table_article_video.xlsx](../data/raw/xa/xian_zhihu_comment_table_article_video.xlsx) | `xian_zhihu_comment_table` | 5,752 | 22 |
| 徐州 | [xvzhou_zhuihu_question_table.xlsx](../data/raw/xz/xvzhou_zhuihu_question_table.xlsx) | `xvzhou_zhuihu_question_table` | 12,072 | 14 |
| 徐州 | [xvzhouzhihu_comment_table.xlsx](../data/raw/xz/xvzhouzhihu_comment_table.xlsx) | `xz_full_cmt` | 64,705 | 26 |
| 徐州 | 同上 | `xvzhouzhihu_comment_table` | 62,302 | 22 |
| 徐州 | 同上 | `added` | 2,403 | 22 |
| 徐州 | [xvzhouzhihu_comment_table_article_video.xlsx](../data/raw/xz/xvzhouzhihu_comment_table_article_video.xlsx) | `xvzhouzhihu_comment_table` | 2,403 | 22 |

以文件路径和工作表名共同定位来源。西安两份评论工作簿使用同一表名。

## 三类原始工作簿怎么配合

| 文件名中的标记 | 存放内容 | 在数据整理中的用法 |
| --- | --- | --- |
| `question_table` | 内容清单。一行对应一条回答、文章或视频。回答行同时带有所属问题的标题和编号。 | 先按 `type` 区分内容类型，再确定每行的内容 ID。 |
| `comment_table` | 根评论及其下面的回复记录。源表一行可同时记录根评论和一条回复。 | 用 `contentId` 接回内容表，再用 `comment_id` 在内容内归组。同一根评论随多条回复出现在多行。 |
| `article_video` | 与 `comment_table` 共用评论字段的另一份导出。各事件实际覆盖不同。 | 作为同一层的评论来源，与其他评论表对账，登记完全重复、额外出现和字段版本差异。 |

### 内容和评论如何连接

- **回答。** 内容表中 `type = answer` 时，`title` 是问题标题，`id` 是问题编号，`answerId` 是回答编号，`content` 是回答正文。一个问题可以有多条回答，所以同一 `title` 和 `id` 可重复。评论表通过 `contentId = answerId` 找到具体回答，再从回答行的 `id` 找到所属问题。
- **文章和视频。** 内容表中 `type = article` 或 `zvideo` 时，`id` 是文章或视频自身的编号。通过 `contentId = id` 连接评论。该行的 `answerId` 可指向相关回答，作为另一项关联信息登记。
- **评论层级。** 直接发在回答、文章或视频下的留言称为根评论，正文在 `comment_content`。`child_content` 是同一根讨论下的回复正文。唐山本批从根向下计层，根的直接下级称为一级评论（一级回复）。同根的其他回复可能更深。原始 `comment_id` 标识根评论。
- **回复对象。** `child_reply_to_author_id` 记录被回复作者。用户确认唐山已识别回复中，空值表示直接回复根评论，有值表示回复同根内的另一条回复。按[唯一匹配规则](#唐山标注上下文摸底)推定具体父评论。`child_author_id` 是回复者本人，不用于触发这条规则。全部回复字段为空的行只记根节点。

### 三个事件的来源差异

| 事件 | `article_video` 与主评论工作簿的关系 | 后续对账入口 |
| --- | --- | --- |
| 唐山 | `article_video` 里的 `ts_all_cmt` 是汇总表，含回答下 147,679 行、文章下 32,163 行、视频下 1,564 行。它完整包含另一份评论表的 163,944 行，另有 17,462 行。 | 可从 `ts_all_cmt` 开始，另一份评论表用于来源核对。 |
| 西安 | `article_video` 只收录文章和视频下的评论，共 5,751 行，其中 5,554 行属于文章、197 行属于视频。与主评论表有 5,745 行完全匹配，另有 1 次同值记录多出现和 5 行作者展示名差异。 | 从主评论表开始，另表用于核对文章和视频评论。6 处差异保留为来源差异。内容元数据从主内容表取，`copy` 和 `Q` 作对照。 |
| 徐州 | `article_video` 与主评论工作簿里的 `added` 完全一致，共 2,402 行，其中文章下 2,338 行、视频下 64 行。该批记录有 2,391 行也能在原评论表匹配。`xz_full_cmt` 已收录原评论表与 `added`，汇总表第 62,303 行为重复表头。 | 从 `xz_full_cmt` 查看总体覆盖，按原评论表和 `added` 追溯重复。汇总表内仍有重复记录，独立回复身份待核。 |

表中的数量是此前摸底的来源行数。类型按 `contentId` 连接主内容表后确定，重叠按共同字段逐值对账并保留记录出现次数。整理时保留文件、工作表和原始行号，分别报告来源行、可识别根评论和回复记录。见[当批摸底记录](数据处理滚动说明.md#2026-11-07-三事件原始数据摸底执行)。

### 西安的两个核对例子

- **一条回答与多条评论。** 内容表第 763 行是回答 `2096356798`，属于问题 `483871366`。主评论表按 `contentId` 提取到 16 行，按 `comment_id` 分出 8 条根评论和 14 条回复记录。其中根评论 `4692753659` 对应 7 个来源行。该回答在西安 `article_video` 没有匹配行。见[当批连接核验记录](数据处理滚动说明.md#2026-11-07-西安单条回答的评论连接演示)。
- **同一条文章评论出现在两张表。** 内容表第 4,434 行是文章《简评西安地铁事件》，`id = 405980692`。主评论表第 89,222 行与 `article_video` 第 2 行都记录了这篇文章下 `comment_id = 4694135954` 的同一条记录，22 个字段完全一致。见[三份工作簿核对记录](数据处理滚动说明.md#2026-11-07-西安三份原始工作簿的对应关系举例)。

## 原始字段说明

以下记录此前通过原表对照确认的用法，以及按表头解释的含义。实际空值与单元格类型随新一轮来源核验记录。

### 内容表

| 原始字段 | 本轮解释与用法 |
| --- | --- |
| `type` | 内容类型。实际值为 `answer`（回答）、`article`（文章）、`zvideo`（视频）。 |
| `id` | 回答行中的问题标识。文章和视频行中分别是该文章和视频的标识。 |
| `answerId` | 回答行中的回答标识。文章和视频行也可用它关联内容表中的回答。该关联的采集规则待确认。 |
| `title`、`content` | 回答行的 `title` 是问题标题，`content` 是回答正文。文章和视频行按对应的内容类型读取标题和正文。 |
| `voteup_count`、`comment_count` | 原内容行记录的赞同量与评论量。此次评论计数使用实际导出的评论记录。 |
| `created_time` | 内容表记录的发布时间。时区未获确认。 |
| `author_id`、`author_name`、`author_headline` | 来源记录中的作者标识、展示名、个人简介。 |
| `author_gender`、`author_follower_count` | 来源记录中的性别字段与关注者数，性别编码含义待确认。 |
| `img_url` | 图片链接字段，具体采集范围待确认。 |

### 评论表

| 原始字段 | 本轮解释与用法 |
| --- | --- |
| `contentId` | 评论所属的内容标识。可连接回答的 `answerId`，或文章、视频的 `id`。 |
| `comment_id` | 根评论标识。本轮与 `contentId` 配对计数，同一对标识可随多条回复出现。 |
| `comment_content`、`created_time`、`like_count` | 根评论正文、记录的发布时间、点赞数。 |
| `comment_author_id`、`comment_author_name`、`comment_author_headline` | 根评论作者标识、展示名、个人简介。 |
| `comment_author_gender`、`comment_author_ip` | 根评论作者性别字段及平台或导出提供的 IP 相关字段，具体编码与粒度待确认。 |
| `comment_author_hot` | 按列名归属根评论侧，定义待确认。 |
| `child_content`、`child_created_time`、`child_like_count` | 回复正文、记录的发布时间、点赞数。 |
| `child_author_id`、`child_author_name`、`child_author_headline` | 回复作者标识、展示名、个人简介。 |
| `child_author_gender`、`child_author_ip`、`child_hot` | 回复作者性别、IP 相关字段及热度相关字段，定义和编码待确认。 |
| `child_reply_to_author_name`、`child_reply_to_author_id` | 被回复作者的展示名、标识。唐山回复按[父评论候选规则](#唐山标注上下文摸底)解释空与非空 ID，保留原始值。 |

原表没有单列提供子评论 ID 或精确父评论 ID。回复记录有正文、时间、作者 ID 或展示名中的至少一项。独立回复总量目前无法确认。时间字段的极值反映原表中可读的日期时间，实际采集起止与覆盖另核。

西安 `copy` 的第 9 列为从 `created_time` 拆出的时分秒，第 10 列为空。按对象标识与主表对齐后，拆出的日期与时间可还原 4,744 条主表时间戳，部分作者字段和图片链接有差异。后续内容元数据以主表为工作来源，`copy` 保留作对照。`Q` 只有一条缺少对象标识的辅助记录。徐州 `xz_full_cmt` 第 23 至 26 列全空。

## 数据集登记

| 数据集／产物 | 规划目录 | 来源／版本 | 获取或生成日期 | 许可／限制 | 状态／负责人 |
| --- | --- | --- | --- | --- | --- |
| 唐山原始来源表 | `data/raw/ts/` | 3 个 XLSX、3 张工作表。平台为知乎，已由用户确认 | 工作区到位 2026-10-10 | 许可、采集时点与覆盖待核 | 已登记 |
| 西安原始来源表 | `data/raw/xa/` | 3 个 XLSX、5 张工作表。文件名含知乎字样，采集细节待核 | 工作区登记 2026-11-07 | 许可、采集时点与覆盖待核 | 已登记 |
| 徐州原始来源表 | `data/raw/xz/` | 3 个 XLSX、5 张工作表。文件名含知乎字样，采集细节待核 | 工作区登记 2026-11-07 | 许可、采集时点与覆盖待核 | 已登记 |
| 外部背景与辅助资料（如使用） | `data/external/` | 事件新信息、原帖背景等来源待核对 | 待登记 | 待登记 | 是否使用待定 |
| 唐山规范化评论与关系记录 | `data/processed/ts/`、`data/interim/ts/` | [清洗正文](#唐山焦点评论正文清洗)、[参与资格](#唐山占位记录参与范围)、[基础树](#唐山完整评论树)及[最终修订](#唐山-d-类同秒唯一候选)，按[批次交接](工作流.md#批次交接)读取 | 2026-12-13 至 2026-12-17 | 继承来源限制 | 已完成并复检 |
| 徐州、西安规范化评论与关系记录 | `data/interim/`、`data/processed/` | 各事件来源与适用规则待核 | 待生成 | 继承来源限制 | 本轮未开展 |
| 人工参考标注与 LLM 输出 | `data/interim/` | 样本、规则、模型与提示词版本待定 | 待生成 | 正文、引用与作者信息使用范围待明确 | 未生成 |
| 评论级标签与树级分析数据 | `data/processed/` | 经验证标注与已确定聚合规则 | 待生成 | 继承来源及标注使用限制 | 未生成 |

每批原始数据还需登记平台、事件、采样方式、时间覆盖、数据量、来源文件及校验信息、删除或截断说明。除明确标为已到位或已生成的项外，表中其余目录均为规划用途。

三组评论工作表可见 `comment_*` 和 `child_*` 两类列。首轮摸底确认了内容连接、根评论组合键和表间重叠。回复身份及精确父评论关系待核，回复对象作者 ID 单独登记。

## 评价对象抽取的两层记录

首批唐山语料同时纳入回答、文章、视频下的根评论和回复。源表一行可能同时含根评论和回复，两者各自作为焦点评论。保留原文、清洗正文、文本型记录 ID、原帖类型、原帖 ID、根讨论 ID、关系状态及来源坐标。源表 `comment_id` 标识根评论，不能用作回复自身 ID。回复中间表按[全行同值规则](#唐山回复全行同值合并)生成。

同一批次内，用焦点评论记录 ID 和评论内的对象序号，关联[每个对象的两层结果](评价对象抽取技术设计.md#评价对象抽取的两个层面)。以下列出信息含义，具体字段名、取值与存储结构随 Codebook 确定。

| 层面 | 要记录的信息 | 核验方式 |
| --- | --- | --- |
| 语言层生成式抽取 | 对象提及原文、与其配对的评价原文、作者立场。每个片段分别记录正文版本和起止位置。 | 在焦点评论指定版本中逐字回查，位置按从 0 开始的 Unicode 码点半开区间计算。省略对象时可缺提及片段，仍须有评价证据并标注推断与复核状态。 |
| 语义层归类与标签化 | 对象实际指向与范围、类别或属性标签、指涉和分类依据、所用语境来源及复核状态。 | 逐对象回查对应语言证据和语境。归一化描述单独保留，不覆盖原词。指向或类别证据不足时保留疑点，不能将其记为无对象。 |

下文早期责任归因分析的 `object_type`、四类归责和 A／B 比较组均不作为本轮标签。不文明与不宽容另按表达性质的编码规则判断。

### 唐山根评论按组合键整理

以文本型 `contentId` 和 `comment_id` 共同标识一条根评论，不依据正文相似程度或回复内容合并。展示值来自 `ts_all_cmt` 同组首次出现的整行根侧字段，即原始表前 11 列。两表其余行均与此行逐字段比较。展示值只为便于回查，不代表对字段真实性或时效性的判断。

| 中间表 | 字段 | 含义 |
| --- | --- | --- |
| `roots.parquet` | `record_id`、原始根侧 11 列、`representative_row` | `ts:root:<汇总表首次出现行号>` 只在本输入版本内定位。组合键保留为两列文本，根评论正文为 `comment_content`。 |
| `roots.parquet` | `primary_count`、`reference_count`、`difference_count`、`reply_record_count` | 依次为汇总表来源行数、另一表来源行数、两表合计有差异的单元格次数、指定批次同根的回复记录数。来源行数不代表回复数量。 |
| `root_sources.parquet` | `record_id`、`source_file`、`sheet`、`excel_row`、`is_representative`、`difference_count` | 每个原始来源坐标及所属根评论，是否为展示行及该行与展示行不同的根侧单元格数。行号从 1 起算且包含表头。 |
| `root_differences.parquet` | `record_id`、来源坐标、`field`、`representative_value`、`source_value` | 一条差异对应一个源单元格。文本原值保留，空值用 null，时间差异按 ISO 8601 记录，不推定时区。 |
| `reply_roots.parquet` | `reply_record_id`、`root_record_id`、`contentId`、`comment_id` | 分别连接指定批次的回复记录与本批根评论，保留同根组合键，直接父评论须另外核验。 |

### 唐山回复全行同值合并

唐山两张评论表中，回复正文、时间、作者 ID 或展示名任一有值的行计为回复来源。用 `ts_all_cmt` 的 22 列原始单元格值共同分组，包含原帖、根评论及回复侧字段。保留同组最小行号处的记录，空白、换行、时间或任何其他字段的差异均保留。另一张表只附加来源坐标，不增加出现次数。

| 中间表 | 字段 | 含义 |
| --- | --- | --- |
| 两表 | `record_id` | 文本型 `ts:reply:<汇总表首次出现行号>`，只在本输入版本内定位，不代表知乎原生回复 ID。 |
| `replies.parquet` | 原始 22 列、`occurrence_count`、`duplicate_count` | 保留字段原值。出现次数只计汇总表，额外重复次数为出现次数减 1。 |
| `reply_sources.parquet` | `source_file`、`sheet`、`excel_row`、`counted` | 项目相对路径、工作表名、从 1 开始的 Excel 行号、是否计入出现次数。每个回复来源坐标一行。 |

### 唐山焦点评论原文摸底

[`text_features.parquet` 的生成入口](../scripts/README.md#唐山焦点评论原文摸底)固定两批版本。用 `level` 选择来源，再按文本型 `record_id` 一对一回查原文、一对多回查来源坐标。根评论（`root`）取 `roots.comment_content` 和 `root_sources`，回复（`reply`）取 `replies.child_content` 和 `reply_sources`。按焦点记录计数，不在来源表展开后统计。

| 字段 | 说明 |
| --- | --- |
| `raw_len`、`nonspace_len`、`han_len` | 原文 Unicode 码点数、非空白码点数、跳过本批方括号表情候选与 `[图片]` 后的汉字数。缺失值长度按 0 计，缺失状态另列。只作计数，均不生成清洗正文或证据坐标。 |
| `shape` | 每条原文仅归入一种形态。缺失、空串、纯空白、占位词、图片标记、纯表情、数字标点符号等分列。形态不决定有无评价对象。 |
| 布尔字段 | 可重叠。含 `short`（非空白长度 1–5）、`tag_han`（含方括号表情候选且标记外有汉字）、`url_space`（网址前缀后有空白）等。全部释义见[统计代码](../src/opinion_morality/ts_text_profile.py)中的 `FLAGS` 和 `SHAPES`。 |

同文统计按未改动的非缺失原文比较，组内全部记录含首次出现。合计跨根评论与回复重新分组。表情词表是本批探索口径，引用、@ 与回复格式只是字面线索。清洗、删减和语义判定均未由这些特征决定。

### 唐山焦点评论正文清洗

[`ts_clean_v1` 的生成入口](../scripts/README.md#唐山焦点评论正文清洗)以单条焦点评论为单位。对 `comments.parquet` 使用下列口径。

| 字段 | 含义 |
| --- | --- |
| `record_id`、`level` | 批次内唯一文本 ID 与层级。用 ID 一对一回连该层级的原表，按[摸底时的来源映射](#唐山焦点评论原文摸底)回查全部来源坐标。批次路径和哈希由阶段清单固定。 |
| `contentId`、`content_type`、`comment_id`、`root_record_id` | 原帖 ID、原帖类型、原始根评论 ID 和根记录 ID。根评论关联自身，回复仅关联同根讨论。 |
| `author_id`、`reply_to_author_id` | 焦点作者 ID 和来源所记被回复作者 ID。原值不回填，唐山回复按下文规则另存已确认的父记录 ID。 |
| `raw_text`、`clean_text` | 焦点原文与单独的清洗正文。空文填“无意义文本”，不得覆盖原文。 |
| `is_placeholder`、`placeholder_reason` | 是否由程序填入占位符及原因。`image_only` 为纯图片，`deleted` 为删除占位语，`url_only` 为移除网址等后为空，`empty` 为其他清洗后空文。无占位时原因为 null。该标记独立于语义层编码。 |
| `raw_offsets` | 按清洗正文顺序记录每个保留字符在原文中的位置，按从 0 开始的 Unicode 码点计。占位时为空列表。提取清洗正文区间 `[a,b)` 时取 `raw_offsets[a:b]`，连续位置可合成原文片段，遇间断须分段保存。 |

`text_edits.parquet` 的 `record_id` 回连焦点记录，`raw_start`、`raw_end` 记录原文半开区间，`reason` 取 `url`、`entity`、`space`、`punctuation`、`image_only`、`deleted` 或 `blank`。网址内部的实体和空格一并记入网址，区间无重叠。原文未改动的记录无需生成删除区间。

### 唐山占位记录参与范围

[`eligibility.parquet` 生成入口](../scripts/README.md#唐山占位记录参与范围)保留清洗表的 `record_id`、`level`、`root_record_id`、`is_placeholder` 和 `placeholder_reason`。按焦点记录自身的 `is_placeholder` 取反得到 `embedding_eligible`、`clustering_eligible`、`target_model_eligible`，依次对应文本向量化、语义聚类、评价对象模型调用的占位检查。根节点占位不影响其回复的资格。作者原文恰为“无意义文本”不能据此排除。

`eligible_ids.parquet` 按 `record_id` 一对一关联阶段清单固定的清洗表。唐山首批[不划分测试集](数据处理滚动说明.md#唐山人工标注选样目标)，清单中的记录均可参与选样，实际入选情况另记。2026-12-14 已取消人工选样中的向量化和聚类，原资格列仅保留历史口径。后续组织评论树和回填结果时保留全量节点。占位记录不提供评价证据，不编码为无评价对象，也不记为模型失败。

### 唐山完整评论树

[正式建树](../scripts/README.md#唐山完整评论树)读取 `context_nearest_20261216`，以 `trees_complete_20261216` 保存基础关系。使用最终结果时按 `root_record_id` 整树替换[最终修订批次](#唐山-d-类同秒唯一候选)覆盖的 667 棵树。原帖映射沿用上游 `post_coverage.parquet` 的 `contentId`、类型、工作表和行号。树以 `root_record_id` 为键，可用 `contentId` 和 `comment_id` 组合复核。以下四表均在基础批次的 [processed 目录](../data/processed/ts/trees_complete_20261216/)。

| 表 | 单位与字段 |
| --- | --- |
| `tree_index.parquet` | 每个根讨论一行。 `replies` 为合并前的回复数，`nodes` 含根和暂未接通的节点，`baseline_unplaced` 和 `unplaced` 为迭代前后未定层回复数。 `max_known_depth` 取已接通发言的最大层级。 |
| `all_links.parquet` | 全量发言，每个 `record_id` 一行。保留原有 `state`、候选和时间诊断。正式关系使用本表的 `node_id`、`parent_node_id`、`tree_method`、`parent_member_ids`、`parent_has_placeholder`、`tree_depth`。字段含义见下方[上下文摸底](#唐山标注上下文摸底)。节点成员变化可能使节点 ID 更新，跨批只按记录 ID 关联。 |
| `complete_nodes.parquet` | 完整树内每个逻辑节点一行。 `node_order` 为树内从 1 开始的先序编号，兄弟节点按首条发言时间再按记录 ID 排列。 `path_node_ids` 从根到当前节点并含两端，`member_ids` 列出该节点全部发言 ID。 |
| `complete_comments.parquet` | 完整树内每条发言一行，顺序同节点表展开成员。完整保留清洗表的原文、清洗文、字符映射、作者及被回复作者 ID、占位状态，附本批关系字段。语境只按每条焦点的 `parent_member_ids` 读取，跳过占位正文。 |

- `tree_status` 中 `complete` 表示有回复且全部能回根，`partial` 表示仅部分能回根，`unlinked` 表示有回复但全部不能回根，`root_only` 表示没有已收录回复。未定层的发言仍保留根归属和已有的直接父节点。
- `link_round` 和 `depth_round` 分别记录采用父节点与首次可定层的轮次。0 为输入批次已知，空值表示对应关系或层级未建立。根的层级为 0，父节点及关联轮次留空。
- `created_time` 为发言本身的时间。 `source_file`、`sheet`、`excel_row` 指根的代表行或回复在主表的第一处记录。所有出现位置仍按 `record_id` 回查清单固定的 `root_sources.parquet`、`reply_sources.parquet`。合并与排序只用于结构和展示。完整度不衡量平台原始回复关系的正确率。

### 唐山已审单树补入推定节点

批次 `review_a_41589_20261216` 是[单树审阅结果](../scripts/README.md#唐山已审单树补入推定节点)。只覆盖 `ts:root:41589`，与基础批次按根记录 ID 对照。汇总时以该树替换原树的相应关系，不重复追加真实发言，单列有推定节点的树。

- `reviewed_nodes.parquet` 沿用节点表字段。X 的 `is_inferred_missing=true`，`author_id` 来自被回复作者 ID，`supporting_record_ids` 指向提供线索的两条真实回复，`member_ids` 为空。X 仅作结构节点，没有发言 ID、原文、清洗文、时间或原文坐标。节点排列不代表 X 的实际发言时间。
- `reviewed_comments.parquet` 仅含真实发言。 `tree_status=reviewed_with_missing`，`base_tree_depth` 和 `base_tree_status` 记录基础批次层级和状态，`depends_on_missing` 标识路径经过 X 的发言。C2、C3 的 `tree_method=reviewed_missing_parent`，父节点指向 X，`parent_member_ids` 仍为空。候选、`state` 和轮次字段保留基础批次诊断，不用指向 X 的回复替代 X 的正文。

### 唐山缺失作者结构占位

[批次 `missing_authors_20261216`](../scripts/README.md#唐山缺失作者结构占位)只覆盖 `trees_complete_20261216` 的 667 棵未完整树。按 `root_record_id` 替换这部分关系。已审单树已含在内，禁止重复追加。每个缺失节点按同根及非空被回复作者 ID 确定，暂列在根下，深度 1。节点不对应可核实的单条发言，原文、时间、条数、实际层级和原因均未知。

| 表 | 字段与用法 |
| --- | --- |
| `tree_index.parquet` | 每根一行，`base_nodes`、`base_unplaced`、`base_tree_status` 保存基础批次值。`nodes` 含占位，`inferred_nodes` 为其中占位数。`direct`、`downstream` 为直接接入及沿已有父链新增定层的回复数。`merge_review`、`deferred` 分别为待审合并和因树内作者 ID 缺漏暂缓的回复数。 |
| `comments.parquet` | 每条真实发言一行。保留原文、清洗文、证据映射、来源和原诊断字段。以 `base_parent_node_id`、`base_tree_method`、`base_tree_depth`、`base_tree_status` 回查旧值。新接入的 `tree_method=inferred_missing_parent`，`parent_member_ids` 为空。`depends_on_missing` 标记路径经过占位，`merge_review` 标记同一作者多次回复同一缺失作者，原节点仍分别保留。 |
| `nodes.parquet` | `is_inferred_missing=true` 时 `display_label` 为「【缺失评论】」，`author_id` 来自被回复者，`member_ids` 为空，`supporting_record_ids` 回连提供该指向的真实回复。占位排在根下已知分支之前仅为展示。仍未接通的节点保留局部父关系，路径、顺序和深度为空。 |

- `tree_status` 取 `linked_with_missing`、`partial_with_missing`、`reviewed_with_missing`，分别表示本次占位后全部接通、仍有断点、沿用已审单树。其他树保留 `partial` 或 `unlinked`。
- `missing_action` 只标记原先未选父节点的 `no_match` 回复。`attached` 为本次新接入，`reviewed` 为已审接入，`author_present` 表示全树含该作者，`incomplete_authors` 表示未见目标但有作者 ID 缺漏。表内清洗文本占位标志 `is_placeholder` 与结构占位分开。结构占位不参与评论计数、语义标注或父正文取证。

### 唐山 A1 根作者缺失回复

[批次 `root_author_20261216`](../scripts/README.md#唐山-a1-根作者缺失回复)基于 `missing_authors_20261216`。按根替换基础建树的 667 棵原未完整树，旧占位及已审例都已包含在内。原始 `state`、`base_*` 及候选信息仍取前述基础建树口径。使用当前的 `parent_node_id`、`tree_depth` 和 `tree_status` 判断是否已接通。常规完整树及无回复根仍取基础批次。

- A1 限尚未定层、无父且 `state=no_match` 的真实回复，非空目标 ID 仅匹配同树根作者。以每条回复 C3 自身的时间选同树严格更早的最近真实发言，不要求前序作者与 C3 相同。先查发言，再取其所在节点。树内时间缺失、与 C3 同刻、最近时间并列或无前序时暂不处理。
- `comments.parquet` 新增文本字段 `a1_anchor_record_id`，指向所选前序真实发言。C3 的 `missing_action=root_author`、`tree_method=inferred_root_author_nearest`，其直接父节点为根作者的结构占位，`parent_member_ids` 为空。前序真实发言与 C3 之间隔着占位，不能拿前序正文代替缺失正文。其他发言新字段为空。沿占位回根的真实发言均标记 `depends_on_missing`。
- `nodes.parquet` 每条处理的 C3 对应一个 `missing-root:` 开头的结构节点，作者 ID 为根作者，`supporting_record_ids` 只含该 C3，真实成员为空。其父节点取前序发言的 `node_id`。此前序也可能是另一条 A1，逐条接入会增加推定深度。占位数不代表实际删除或缺失条数。
- `tree_index.parquet` 的 `inferred_nodes`、`direct` 和 `downstream` 分别为各轮累计占位、直接接入占位和沿父链定层的数量。`deferred` 沿用上批作者信息不完整的口径。本轮增量单列在[运行清单](../outputs/runs/ts/root_author_20261216/00_prepare/root_author.json)，[调阅表](../outputs/runs/ts/root_author_20261216/00_prepare/root_author.md)列出前序与 C3 的主表行号和时间。

### 唐山 A2 自身缺失发言

[批次 `self_reply_20261216`](../scripts/README.md#唐山-a2-自身缺失发言)读取 `root_author_20261216` 并沿用三表结构。用本批完整替换原未完整的 667 棵树，其他根仍取基础批次。仅处理未定层、无父、`state=no_match`、作者与目标 ID 相同且非空、同根仅有这一条该作者真实发言的回复。

- `comments.parquet` 中 A2 的 `missing_action=self_reply`、`tree_method=inferred_self_under_root`、`depends_on_missing=true`，`parent_member_ids` 为空。原始目标 ID 和诊断保留，`a1_anchor_record_id` 仍为空。既有 A1 的时间选择不变。
- `nodes.parquet` 的路径为根（深度 0）→ 本人【缺失评论】（深度 1）→ 本人真实回复（深度 2）。占位 ID 以 `missing-self:` 开头，`is_inferred_missing=true`，`member_ids` 为空，`supporting_record_ids` 仅含该回复 ID。不赋予占位正文或时间。位置是研究推定，无法核实原始发言及删除原因。
- `tree_index.parquet` 仍按累计口径计数。`unplaced` 保留其他断点。见[逐条主表行号和剩余数量](../outputs/runs/ts/self_reply_20261216/00_prepare/self_reply.md)。

### 唐山 A3 缺失目标占位

[批次 `a3_under_root_20261217`](../scripts/README.md#唐山-a3-缺失目标占位)读取 `self_reply_20261216`，整体替代其 667 棵树。其他根仍取基础建树结果，各批重叠的根不能重复追加。只处理无父、未定层、`state=no_match` 且上批 `missing_action=incomplete_authors` 的真实回复。要求目标 ID 非空、全树已知作者中无该 ID 且同根存在作者 ID 缺漏。

- `nodes.parquet` 按 `root_record_id` 和 `reply_to_author_id` 分组，每组在根下建立一个 `missing-a3:` 开头的结构节点。其 `author_id` 取组内目标 ID，`is_inferred_missing=true`，`supporting_record_ids` 列出直接接入的真实回复，`member_ids` 为空。占位无正文、时间或真实发言成员。不推断匿名用户身份，也不改变原作者字段。
- `comments.parquet` 直接接入的回复记 `missing_action=a3_under_root` 和 `tree_method=inferred_a3_under_root`，深度为 2，`parent_member_ids` 为空。新增布尔列 `depends_on_a3` 标识从根至该发言的路径经过 A3 占位，包含下游发言。下游保留原直接父节点和依据。保留基础诊断 `state`，按当前 `parent_node_id`、`tree_depth` 判定是否已接通。
- `tree_index.parquet` 的 `inferred_nodes` 按结构节点计数，`direct` 按接入占位的真实回复计数，`downstream` 按沿已有关系定层的真实回复计数，三者均为累计数。`deferred` 记录仍因作者 ID 缺漏暂缓的回复数。[逐组报告](../outputs/runs/ts/a3_under_root_20261217/00_prepare/a3_under_root.md)列出同根更早的缺 ID 发言。其与目标是否相同未知，分析树深和分支数量时注意可能重复表示同一发言。

### 唐山 B 类单例补入缺失评论

[批次 `b_review_95641_20261217`](../scripts/README.md#唐山-b-类单例补入缺失评论)完整替换 A3 批次的 667 棵树。仅对 `ts:root:95641` 下的 `ts:reply:95641` 补入一个根下占位。其被回复作者在本树有更晚的真实发言，原发言与占位分别保留。该位置由本例审阅决定，不能确认缺失发言的内容、时间、实际父节点或删除原因。

- `nodes.parquet` 中新增的 `missing-b:` 节点以被回复作者 ID 作为 `author_id`，`is_inferred_missing=true`，`member_ids` 为空，`supporting_record_ids` 仅含焦点回复 ID。它只参与结构，不作为文本或真实发言计数。
- `comments.parquet` 的焦点保留 `state=later_only`，记 `missing_action=b_reviewed`、`tree_method=reviewed_later_only_under_root`，`parent_member_ids` 为空。焦点和沿原父链定层的两条真实回复均标 `depends_on_missing=true`。统计剩余 B 类时筛选 `state=later_only` 且 `parent_node_id` 与 `tree_depth` 均为空的回复。
- `tree_index.parquet` 计数沿用 A3 口径。`linked_with_missing` 表示借助结构占位后所有发言均可回根。见[本例逐层结果](../outputs/runs/ts/b_review_95641_20261217/00_prepare/b_reviewed.md)。

### 唐山 B 类缺失评论统一接根

[批次 `b_under_root_20261217`](../scripts/README.md#唐山-b-类缺失评论统一接根)完整替换首例批次的 667 棵原未完整树，已审首例仍保留一次。B 类按 `state=later_only` 且当前无父、未定层筛选。候选仅比较同根目标作者的其他真实回复，排除根与焦点本身，因此目标也可能是根作者或焦点本人。

- `nodes.parquet` 每个 `(root_record_id, reply_to_author_id)` 组合共用一个 `missing-b:` 结构节点，直接接在根下，深度 1。其作者 ID 取被回复作者，`supporting_record_ids` 回指本组所有直接回复，`member_ids` 为空。同一作者在不同树中分别处理。占位不与后发真实节点合并，无正文、时间或标注资格。共用占位和接根均为结构假设，不能推断实际缺失条数及原因。
- `comments.parquet` 本轮直接接入标记 `missing_action=b_under_root`、`tree_method=inferred_later_only_under_root`，深度 2，`parent_member_ids` 为空。首例保留 `b_reviewed`。已有下游不重选父节点，路径经过占位的真实发言统一标记 `depends_on_missing`。基于同一已知作者多次回复同一占位的情况，沿用 `merge_review` 标记，各条真实发言仍分别保留。基础诊断与当前接通状态分开使用。
- `tree_index.parquet` 的 `direct`、`downstream`、`inferred_nodes` 和 `merge_review` 均为累计数。[逐组报告](../outputs/runs/ts/b_under_root_20261217/00_prepare/b_under_root.md)仅列本次新增占位，按根汇总时每棵树的剩余未定层数只计一次。

### 唐山 C 类沿用时间就近

[批次 `c_nearest_20261217`](../scripts/README.md#唐山-c-类沿用时间就近)以 `b_under_root_20261217` 为输入，覆盖原未完整的 667 棵树。按根替换，其他根仍取 `trees_complete_20261216`。基础诊断 `state=multiple` 包含已经接通的发言。统计剩余 C 类时还要同时限定 `parent_node_id` 和 `tree_depth` 为空。

- 每轮以轮初节点、层级为准。同一根内，仅比较指定作者严格早于焦点的真实回复，排除根和焦点自身。多个节点的层级均已知时，取各节点合格成员中的最后发言时间，唯一最近者记 `tree_method=inferred_nearest_known`，跨节点并列暂缓。候选已归入同一节点时记 `inferred_same_parent`。不读正文做选择，不把结构占位当作发言。每轮后按原规则更新同一真实父节点下同一已知作者的分组与层级，直到无新增关系。
- `comments.parquet` 新增 `c_link_round` 和 `c_depth_round`，从 1 起分别记录本批首次选定父节点和首次可回根的轮次，未在本批新增的对应项为空。只有后者有值的发言为本批沿既有父链定层的下游。原 `link_round`、`depth_round` 和 `base_*` 沿用历史记录。已有 `parent_member_ids` 不变，新选父节点只取决定当轮合格的更早成员，不补入后发成员。路径依赖标记 `depends_on_missing`、`depends_on_a3` 按当前路径更新。
- `nodes.parquet` 保留所有真实记录的成员归属，普通同父分组可能改变节点 ID 和父节点 ID。跨批对照用 `record_id` 及 `parent_member_ids`。原占位的支持记录不变，直接回复同一占位的待审节点仍独立。节点数减少不代表删除评论。
- `tree_index.parquet` 按本批更新 `nodes`、`unplaced`、`max_known_depth`、`tree_status`。其中 `direct` 和 `downstream` 仍记录先前 A/B 占位阶段的累计数。C 类增量单列在[运行清单](../outputs/runs/ts/c_nearest_20261217/00_prepare/c_nearest.json)和[轮次与来源明细](../outputs/runs/ts/c_nearest_20261217/00_prepare/c_nearest.md)。

### 唐山 D 类同秒唯一候选

[批次 `d_same_time_20261217`](../scripts/README.md#唐山-d-类同秒唯一候选)承接 C 批次，按根整体替换原未完整的 667 棵树。保留 `tree_index.parquet`、`comments.parquet`、`nodes.parquet` 三表。其他根仍读 `trees_complete_20261216`。

- 仅 `ts:root:102678` 下的 `ts:reply:102694` 使用 `tree_method=inferred_unique_same_time`。非空目标作者在同根其他回复中没有严格更早或时间未知的发言，唯一同秒回复 `ts:reply:102692` 已有层级。将其作为唯一 `parent_member_ids` 成员，父节点取该成员所在节点。行号用于定位，时间原值完全保留。该关系为人工确认使用的结构推定，实际先后未知。
- `state=uncertain_time`、`earlier_ids=[]`、`same_time=1` 保留原始诊断。以当前 `parent_node_id`、`tree_depth` 判断是否已接入。若需识别路径是否经过同秒推定，可检查节点的 `path_node_ids` 是否包含该焦点的 `node_id`。
- 发言表新增 `d_link_round` 和 `d_depth_round`，分别记录本批新增父关系、首次确定层级的轮次，未发生的项目为空。第 1 轮包括同秒关系及已有父链定层，后续仅在该树内继续 C 类严格更早候选、同父归组和层级传递。原有轮次、占位与诊断列保留。树索引的 `direct`、`downstream` 仍为 A/B 阶段口径，本次增量见[运行清单](../outputs/runs/ts/d_same_time_20261217/00_prepare/d_same_time.json)。

### 唐山标注上下文摸底

[生成入口](../scripts/README.md#唐山标注上下文摸底)当前采用 `context_nearest_20261216`。`context_same_parent_20261216` 只执行到同父合并。 `context_branch_20261215` 只执行到同层分支匹配。`context.parquet` 含全量节点，按 `record_id` 回查清洗表、分层原文及来源坐标，按 `contentId` 连 `post_coverage.parquet`。所有关系 ID 只适用于这组输入版本。`context_first_20261215` 只执行到一级优先。`context_parent_20261215` 保留直接父记录推定，`context_reply_20261215` 只列唯一候选，未写入研究采用的父记录列。旧 `context_root_20261214` 允许非空 ID 匹配根评论。更早的 `context_20261214` 没有确定父记录列，曾将空被回复作者 ID 作为中断条件。

| 字段 | 含义 |
| --- | --- |
| `post_coverage` 的 `sheet`、`post_row`、`content_type` | 唐山原帖工作表、Excel 原行号和类型。回答的标题来自问题，正文来自对应回答。视频的文字字段不能代表完整视听内容。 |
| `title_chars`、`body_chars`、`has_title`、`has_body` | 未清洗字段的码点长度与非空白标记。`has_url`、`has_entity`、`has_tag` 为格式线索，`at_excel_limit` 仅表示长度达到 32,767。 |
| `root_record_id`、`root_placeholder`、`is_placeholder` | 所属根记录、根是否占位和焦点是否占位。只限制焦点时仍保留全部节点作为关系证据。 |
| `author_missing`、`time_missing`、`has_target_name`、`target_relation` | 焦点作者 ID 或时间缺失、被回复者有无展示名、被回复作者与根作者的 ID 对比。无被回复作者 ID 优先单列。 |
| `only_root_before` | 时间可比较且焦点为唯一最早回复，根严格早于它。只代表库内时序，不证明直接关系。 |
| `earlier_ids`、`same_time`、`unknown_time`、`later` | 被回复作者 ID 非空时，统计同根中该作者严格更早的回复 ID 列表、同刻数、时间无法比较数和后发数。四项均排除根评论和焦点自身，保留根作者的其他回复。不按昵称、行序或时间远近删减候选。 |
| `state`、`confirmed_parent_id` | 仅 `level=reply` 且 `reply_to_author_id` 为空时记 `direct_root`，确定父 ID 为 `root_record_id`。`target_relation=missing_target` 记录来源字段为空，关系已确定。其余确定父 ID 留空。根为 `root`。非空 ID 有多个更早候选时记 `multiple`，否则依次区分同刻或时间不明（`uncertain_time`）、唯一推断候选（`single_reply`）、仅后发（`later_only`）、无匹配（`no_match`）。`single_root` 只在历史批次出现。 |
| `parent_record_id`、`parent_method` | 研究采用的直接父记录文本 ID 和依据。空 ID 的一级回复取根记录，记 `direct_root`。非空 ID 仅在 `state=single_reply` 时取唯一更早的其他回复，记 `inferred_unique_reply`。按父记录 ID 连接清洗表的 `record_id`。上游中断时仍采用已识别的直接父记录。根和未识别父评论的回复两列均为空，可按 `state` 区分原因。 |
| `parent_placeholder` | 直接父记录正文是否占位。父记录未指定时为空。占位时保留关系，不用占位词作证据。 |
| `upstream_ids`、`stop`、`upstream_placeholder` | 按研究采用的父记录由近及远回溯，记录路径、终止状态及任一上游节点有无占位。仅在回复范围内统计 `stop=root`。一级回复直接到根，其他到根路径均含推断。不能把路径长度直接当成已证实层级。 |
| `node_id` | 树节点 ID。一级评论按同一根记录和已知发言作者分组，使用 `first:` 加两者组成的 JSON 数组的 SHA-256。一级以下直接父节点相同且作者 ID 相同的多条发言用 `branch:` 加直接父节点 ID 与作者 ID 数组的同类摘要。未分组的记录沿用记录 ID。合并只改变树上的节点归属。 |
| `parent_node_id`、`tree_method` | 树上直接父节点及依据。沿用 `direct_root` 和 `inferred_unique_reply`，新增 `inferred_first_level` 表示 `multiple` 中优先取该作者严格更早的一级节点。`inferred_nearest_branch` 表示一级优先后，候选层级均已知且相同，在不同父节点下按时间就近选定。`inferred_same_parent` 表示分支匹配后全部严格更早候选归入一个节点，即使上游中断也保留这一步关联。`inferred_nearest_known` 表示同父合并后在层级均已知的多个节点中按时间推定。原始 `state`、`parent_record_id` 和 `upstream_ids` 等列保留合并前的记录关系。 |
| `parent_member_ids`、`parent_has_placeholder` | 本次直接父节点的可用成员记录 ID，及其中是否含占位。直接到根时为根 ID 列表。推定父节点时只列严格早于焦点的成员，按时间排序，同刻成员按记录 ID 稳定展示。依次回查正文并跳过占位，不补入同节点的后发成员。无父节点时为空列表和空值。 |
| `branch_count`、`branch_last_time` | 本轮参与比较的不同分支数，以及各分支严格早于焦点的最后发言时间中的最大值。跨分支并列时保留这两列，父节点和判定方式留空。同分支并列保留所有成员。未比较的两列为空。本轮仅按一级优先后当时已知的层级选择一次。 |
| `tree_depth` | 按树关系可到根时的推定层级，根为 0，一级为 1。上游中断留空。精确父评论及树深度均无平台原生字段。 |
| `same_parent_reconnected` | 原已有父节点、上游中断的回复因本轮同父合并接通至根时为真。新增直接关联由 `tree_method` 单独标记。 |
| `nearest_node_count`、`nearest_last_time`、`nearest_cross_depth` | 同父合并后参与统一时间比较的不同候选节点数、严格早于焦点的最近发言时间、是否跨层。比较时以合并完成时的层级为准。最近时间跨节点并列时保留比较字段，父节点留空。未参与本次比较时三列均空。 |
| `nearest_reconnected` | 统一时间比较前已有父节点但层级未知，本轮因上游接通而恢复层级时为真。 |

## 字段草案与映射规则

下表中的字段名为便于讨论的建议。类型是建议形式；`null`／空值的实际存储方式待定，但语义上必须区分“未出现”“无法判断”“未标注”“不适用”和“结果不可观测”。原始字段名与原始值应保留，不能用草案覆盖来源信息。

### 原始评论与回复结构所需信息

| 建议字段 | 建议类型 | 含义与来源 | 缺失与核验规则 |
| --- | --- | --- | --- |
| `event_id` | 字符串 | 所属事件；来源登记或明确映射 | 未知则记录，不能根据模型判断随意补全 |
| `platform` | 字符串 | 数据平台；当前唐山批次为 `zhihu` | 用户已于2026-10-20确认；后续其他来源单独登记 |
| `post_id` | 字符串 | 所属原帖标识 | 缺失影响原帖内依赖与树嵌套的识别 |
| `comment_id` | 字符串 | 当前评论标识 | 核验唯一性及是否需与平台／原帖组合使用 |
| `parent_comment_id` | 字符串或空值 | 直接父评论；来源回复字段 | 区分根节点、父节点缺失及无回复关系信息 |
| `root_comment_id` | 字符串或空值 | 所属根评论；来源或经核验路径推导 | 记录来源，不能把未知父节点当作根节点 |
| `author_id` | 字符串或空值 | 稳定作者标识，用于重复作者与跨树依赖 | 不据昵称或文本推断真实身份；发布映射方式待定 |
| `created_at` | 带时区时间 | 评论发布时间 | 记录原格式、时区与精度；不能无说明猜测时区或次序 |
| `text` | 文本 | 当前评论原文 | 区分空文本、已删除和未获取；保留原始版本 |
| `quoted_text`／`quoted_comment_id` | 文本／字符串或空值 | 引用、转述内容及其来源（如有） | 区分作者正文与引用；无法定位来源时记录 |
| `relation_type` | 类别或空值 | 原始回复／转发／引用关系（如有） | 不把转发自动视为直接回复 |
| `source_record` | 字符串或结构化记录 | 原始文件、记录位置及来源版本 | 支持回溯；实际命名与格式待定 |
| `availability_status` | 类别或结构化记录 | 删除、未获取、缺字段、截断等来源状态（如可知） | 不把不可得文本解释为无归责或无不宽容 |

### 回复关系核验与派生信息

| 建议字段 | 建议类型 | 含义／计算依据 | 待确认边界 |
| --- | --- | --- | --- |
| `tree_id` | 字符串或空值 | 根据可核验根评论和回复路径建立的树标识 | 仅同原帖、时间接近或内容相似不足以建树 |
| `depth` | 整数或空值 | 沿已核验父子关系相对根评论的深度 | 不完整路径不强填层级 |
| `relation_status` | 类别／原因记录 | 回复关系是否可核验及缺失原因 | 树边界、缺失节点和异常关系处理待定 |
| `observation_status` | 类别／原因记录 | 观察起止、无后续回复、数据截断等状态 | 不同状态不能合并为零不宽容 |

### 逐对象／逐责任判断标注

一条评论可有多条记录；不因汇总为 B 就删除个体或类别中的任一判断。

| 建议字段 | 建议类型 | 含义／取值方向 | 缺失与边界 |
| --- | --- | --- | --- |
| `comment_id`／`claim_id` | 字符串 | 当前评论与责任判断的关联标识 | 主张划分规则及标识生成待定 |
| `object_text` | 文本 | 原文中被归责对象 | 仅出现名称不足以证明归责 |
| `resolved_object` | 文本或空值 | 指代解析后的对象及范围 | 上文不足则无法判断，不能自行补全 |
| `evidence_text` | 文本／列表 | 支撑当前判断的证据原句 | 须能在记录文本中定位；定位成功不等于语义正确 |
| `evidence_source` | 标识／结构化记录 | 证据位于当前评论或哪项上下文 | 区分归责主张与用于理解指代的上文 |
| `author_stance` | 类别 | 认可、否认、转述未认可、无法判断等 | 标签细则待定；引用／反讽不能自动当作认可 |
| `object_type` | 类别或未知 | 个体、关系／组织、身份类别、社会／结构 | 多对象逐项记录；共同出现不强制选一个最高类 |
| `individual_role` | 类别或空值 | 施害者、受害者、旁观者等 | 角色集合待试标；非个体不适用 |
| `responsibility_basis` | 文本或轻量标签 | 直接实施、促成、知情、不作为、义务、类别成员身份等依据 | 候选粒度待定，不推断文本未表达的依据 |
| `responsibility_function` | 文本或轻量标签 | 造成、道德责备、补救／预防等辅助辨析 | 纳入边界待定，不构成三套平行核心变量 |
| `uncertainty_reason` | 文本或空值 | 指代、立场、类别或证据不足的原因 | 与已判定“未出现”分开 |

### 评论级标签与比较组

| 建议字段 | 建议类型／取值 | 含义／计算规则 | 边界 |
| --- | --- | --- | --- |
| `r_individual` | 1／0／无法判断 | 当前作者认可的个体归责是否出现 | 区分个体角色，不能默认都是施害者 |
| `r_relational_organizational` | 1／0／无法判断 | 关系／组织群体归责是否出现 | 不能与身份类别混合 |
| `r_identity_category` | 1／0／无法判断 | 身份类别归责是否出现 | 必须检查是否超出具体涉事者 |
| `r_social_structural` | 1／0／无法判断 | 社会／结构指向是否出现 | 与组织及类别指向可共现 |
| `G` | 1／0／无法判断 | 至少一项作者认可的身份类别归责为 1；没有表达认可为 0 | 与类别标签采用一致纳入规则；不表示责备强度 |
| `comparison_group` | A／B／其他／无法判断 | 按完整四标签顺序计算；A＝（1，0，0，0），B＝（1，0，1，0） | 仅类别或同时含组织／结构不并入 B；不能唯一判组时不强填 |
| `responsibility_states` | 状态记录，形式待定 | 另存无责任判断、明确反对类别归责、转述未认可等情况 | G=0 不能替代这些信息；一评论可包含多种立场记录 |
| `intolerance_present` | 候选为 1／0／无法判断 | 当前作者是否认可不宽容表达 | 形式及中文规则待定；不从 G 或粗鲁语气推导 |
| `intolerance_subtypes` | 候选多标签 | 伤害、歧视、排斥、权利否认、威胁等 | 最终子类需核验，不视为已确定枚举 |
| `intolerance_targets`／`intolerance_evidence` | 对象与证据记录 | 攻击对象、身份维度、作者立场及证据 | 具体拆分方式待定；保留引用与否认边界 |

四标签的 0 只表示未出现作者认可的该类归责，不表示作者否认其责任。G=1 不等于 B；标签允许共现，不取最大值、不相加为等级分数。已识别类别归责时 G 可为 1，但其他信息缺失仍可能使 A／B 配置无法判断。

### 标注来源与运行追踪

建议关联保存 `annotation_run_id`、`annotation_context`、编码规范版本、模型与提示词版本、示例版本、参数、原始输出、解析状态、人工参考标签及复核记录。这些是可复现所需信息方向，不要求全部作为评论表的平铺列。

前期 R 标注的上下文不得含后续回复或其 I 标签。无法判断、调用失败、格式错误、未标注和人工复核后修正应分开记录，不能统一填 0。具体运行元信息见[可复现性约定](reproducibility.md)。

## 树级分析记录草案

主分析记录原则上对应一棵评论树，但具体前后方案和字段尚待确定。下列是应能解释的信息，不是已经采用的固定数据模式。

| 信息／建议字段 | 工作含义 | 尚待确定 |
| --- | --- | --- |
| `tree_id`、`event_id`、`post_id` | 树标识及上层嵌套关系 | 最终树边界与标识生成 |
| `early_scope`／`late_scope` | 前后范围、时间与纳入评论列表 | 根评论或早期集合、后期范围及观察时长 |
| `X_early` | 已确认 A／B 主比较的树级实现 | 根评论分组还是配置比例；不能直接混用 |
| 四类 R、G 与 A／B 的数量／比例 | 指定前期内的出现与共现信息 | 分母、未知标签、其他配置及权重规则 |
| `I_early`／`I_late` | 前期已有不宽容与后期不宽容结果 | 标签、子类、计数或比例等数值形式 |
| 各指标分子、分母与无法判断数 | 使汇总可重算并说明覆盖 | 不预先把全部评论或仅责任评论固定为分母 |
| 评论数、作者数、深度、观察时长 | 样本覆盖与依赖诊断 | 不默认作为前置控制或同一种权重 |
| 无回复、关系缺失、删除与截断状态 | 区分结果为零和结果不可观测 | 纳入、排除和敏感性方案 |
| 前置共同影响因素 | 事件／原帖背景等经论证可用信息 | 可观测性、时间位置及是否属于机制或结果 |

类别归责出现率每条评论只计一次，多标签不重复计数；各类 R 比例之和不必为 100%。前后文本不重叠，没有可观测后续回复时不把 `I_late` 设为 0。动态出现率上升和路径 A→B 变化若开展，另行定义记录，不与基础 A／B 比较混为一个字段。

## 数据处理记录

2026-12-13 回到原始数据。下表是可供新一轮安排参考的阶段清单，实施范围和顺序随批次确认。

| 规划步骤 | 输入 | 规划输出 | 执行脚本 | 当前状态 |
| --- | --- | --- | --- | --- |
| 来源登记 | `data/raw/` 三事件 XLSX | 文件、哈希、工作表及表头清单 | 待设计 | 原始工作簿已到位 |
| 记录单位与来源关系核验 | 原始评论及关系字段 | 有效来源行、原帖与评论识别、跨表关系、缺失与冲突记录 | 待设计 | 待开展 |
| 规范化与回复结构核验 | 已核验的来源字段和记录单位 | 可追溯评论记录和回复关系 | 待设计 | 待开展 |
| 试标与人工参考标签 | 小样本正文及必要上文 | `data/interim/` 试标和参考记录 | 未实现 | 抽样与编码规则待定 |
| LLM 标注与测量验证 | 规则、样本、模型及提示词 | 原始输出、对象记录、质量评估 | 未实现 | 模型及通过标准待定 |
| 评论标签汇总 | 经验证的对象／主张记录 | `data/processed/` 评论多标签、G、配置和 I | 未实现 | I 规则待定 |
| 树级聚合与分析 | 评论标签、树结构与观察范围 | `data/processed/` 树级记录及 `outputs/` 分析产物 | 未实现 | 窗口、分母、模型与识别待定 |
