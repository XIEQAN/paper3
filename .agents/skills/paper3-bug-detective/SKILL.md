---
name: paper3-bug-detective
description: 排查 paper3 脚本异常、静默丢行、ID 失真、语境错连、模型返回解析或恢复运行问题时使用。
license: MIT (see docs/third_party/claude-scholar-LICENSE.txt)
---

# 评论处理排错

1. 从失败批次的参数、输入指纹、状态表及最小报错开始。只读诊断时不重跑任务。日志摘录去除原文、作者和凭据。
2. 分开统计来源行、根评论、回复记录和对象证据。沿读取、连接、清洗、筛选、标注、导出逐段比较主键集合及出现次数，找到首次分歧。检查 Excel 数字精度、空值、重复表头、跨表重复、连接倍增和同根误作父评论。
3. 模型故障按记录 ID、条件、尝试序号关联原始返回、解析和最终状态，分清调用失败、输出无效和有效空结果。先用已留存的脱敏响应或模拟响应复现。
4. 用最小合成用例锁定原因，按授权修复并复跑定向测试。核对修复前后受影响集合与重复项，说明旧产物是否需要补跑。

适配自 [claude-scholar 的 bug-detective](https://github.com/Galaxy-Dawn/claude-scholar/blob/b672e80951a2348dd6136316d096603bf2dc5b83/skills/bug-detective/SKILL.md)，见[许可](../../../docs/third_party/claude-scholar-LICENSE.txt)。
