---
name: paper3-results-analysis
description: 用于 paper3 对象抽取结果分析、不同语境条件对照、覆盖率与错误核查，尤其是有无独立参考标签的区分。
license: MIT (see docs/third_party/claude-scholar-LICENSE.txt)
---

# 标注结果核验

1. 对照 [技术设计](../../../docs/评价对象抽取技术设计.md) 和当批评估方案。核对独立测试集版本、评论集合、文本版本、Codebook、模型和唯一变化的上下文条件。开发案例与留出集先做 ID 及重复文本核查。
2. 逐条件列出输入、已完成、漏标、调用失败、解析失败、待复核和重试数，说明状态是否重叠。先核对分母和配对缺失，再比较条件，不能仅保留各自成功子集。
3. 有独立参考且已明确匹配规则后才算跨度、归一化、分类和联合指标。多对象先建立匹配，分别分析隐含对象、引用立场、个体与群体混淆和错配。没有参考时只报告可观测的覆盖、结构、回读和成本。
4. 同时记录运行时间、模型费用和缺失语境。复核请求只返回发现，要求落盘时将可复算表与误差清单写入本批 `04_evaluation/`。

适配自 [claude-scholar 的 results-analysis](https://github.com/Galaxy-Dawn/claude-scholar/blob/b672e80951a2348dd6136316d096603bf2dc5b83/skills/results-analysis/SKILL.md)，见[许可](../../../docs/third_party/claude-scholar-LICENSE.txt)。
