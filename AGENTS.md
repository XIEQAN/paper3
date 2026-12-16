# 知乎中文评论文本特征工程协作指引

## 当前方向与依据

本工作区负责已抓取知乎评论的预处理、工作流评估、模型拉取与验证、代码编写、运行、排错和维护。当前按[评价对象抽取技术设计](docs/评价对象抽取技术设计.md)准备单事件评论级工作。先核对最新用户要求、[工作流](docs/工作流.md)、[数据字典](docs/data_dictionary.md)和[滚动说明](docs/数据处理滚动说明.md)。旧[预处理清单](docs/数据处理滚动说明.md#已确认的原始数据预处理任务清单)和唐山三类编码只适用于原批次。新批次的事件、模型、案例数、编码体系、测试划分和门槛以当批确认内容为准。

研究决定以最新用户确认及 `docs/项目研究说明.md` 为准。该文件本地缺失时查设计和滚动说明，明示未定项。保留用户 2026-10-12 的记录约定。每一步数据处理或分析前先记目标、输入、方法、流程与完成标准，结束后补记真实结果、核验、问题、产物链接和修订原因。小任务直接更新滚动说明。

## 数据与标注边界

- 原始数据只读。保留文本 ID、原文与来源坐标，清洗正文单列。核对来源行、合并、重复、缺失和排除原因。根讨论、作者指向与精确父评论分别验证。
- 以焦点评论为交付单位。逐对象关联提及、评价证据、作者立场、实际指向和判断依据。分别记录所用正文版本和字符位置。语境仅辅助消歧，代称、省略、引用及推断按证据标复核。旧试标标签不作新 Codebook 默认值。
- 评价对象与表达性质分别判断。涉及不文明、不宽容、其他时，保留焦点评论逐段证据和对象，按当批口径处理互斥、共现和汇总。无对象、未标注、调用失败和待复核分别保留。
- 先合成判例、再小量实样复核。冻结的独立测试集不得进入规则探索、调参或检索。对照使用同批样本，记录错误、复核比例、时间、资源及成本。有独立人工参考且口径明确后再报告准确率等指标。
- 拉取本地模型时记录发布来源、标识、修订、许可、权重位置和最小推理结果。API 凭据从环境读取，只发送当批授权内容。运行保留实际配置、原始响应、解析及失败状态，补跑核对已完成条目。见[复现约定](docs/reproducibility.md)。

## 开发入口

- 使用项目 uv 环境，依赖变化后检查锁文件。命令、输入和产物登记在[脚本说明](scripts/README.md)。入口放 `scripts/`，稳定逻辑放 `src/opinion_morality/`，对应测试放 `tests/`。按[输出约定](outputs/README.md)交付。
- 代码或配置修改后执行 `uv run --locked python scripts/check.py` 和相关入口的实际核验。触及真实数据时核对原件哈希及产物。复核 Git 暂存内容，不提交原始数据、明文案例、凭据或模型输出。
- 运行记录以实际执行为准。不要把初始化目录、合成测试、结构校验或尚未运行的远端 CI 当成已完成的研究结果。

## 项目技能与审查

| 任务 | 项目技能 |
| --- | --- |
| 准备候选、划分与检索隔离 | [$paper3-semantic-sampling](.agents/skills/paper3-semantic-sampling/SKILL.md) |
| 对象识别、作者立场、证据定位 | [$paper3-target-evidence](.agents/skills/paper3-target-evidence/SKILL.md) |
| 运行和数据故障定位 | [$paper3-bug-detective](.agents/skills/paper3-bug-detective/SKILL.md) |
| 代码、配置与复跑核验 | [$paper3-verification-loop](.agents/skills/paper3-verification-loop/SKILL.md) |
| 试标、条件对照与误差核验 | [$paper3-results-analysis](.agents/skills/paper3-results-analysis/SKILL.md) |
| 完整阶段报告 | [$paper3-results-report](.agents/skills/paper3-results-report/SKILL.md) |
| 用户明确要求会话交接 | [$handoff](.agents/skills/handoff/SKILL.md) |

用户明确要求独立代码审查或关键规则测试时，可使用 [paper3-code-reviewer](.codex/agents/paper3-code-reviewer.toml) 或 [paper3-tdd-guide](.codex/agents/paper3-tdd-guide.toml)。两者继承当前模型与权限。如果运行时缺少角色选择器且允许委派，可向独立子代理提供对应角色指引和限定任务，记录实际调用方式。

前两项技能为项目自编。第 3–6 项与两个角色适配自 [claude-scholar 固定提交](https://github.com/Galaxy-Dawn/claude-scholar/tree/b672e80951a2348dd6136316d096603bf2dc5b83)，[许可](docs/third_party/claude-scholar-LICENSE.txt)随项目保存。

`handoff` 来自 [Matt Pocock 的 skills 固定提交](https://github.com/mattpocock/skills/tree/dc4eb4d7e5e8c7a6720fb10d7823984ad11b49bf/skills/productivity/handoff)，沿用[原许可](.agents/skills/handoff/LICENSE)。项目只在界面配置中补充中文调用提示，保留显式调用设置。
