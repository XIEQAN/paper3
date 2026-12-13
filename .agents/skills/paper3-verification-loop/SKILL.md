---
name: paper3-verification-loop
description: 用户要求验证 paper3 代码、配置、提交前检查或复核处理产物时使用。覆盖环境、测试、可复跑性和原文回查。
license: MIT (see docs/third_party/claude-scholar-LICENSE.txt)
---

# 代码与配置核验

1. 在项目根目录用 `git status --short`、`git diff` 和 `git diff --cached` 确定范围。忽略的运行产物要依据批次清单另查。确认计划、实际参数与输入版本。
2. 代码检查用 `uv run --locked python scripts/check.py`，检查 Git 暂存范围和 `git diff --check`。提交前可运行 `uv run --locked pre-commit run --all-files`，注意末尾空行钩子可改文件。涉及本机原始输入时补跑 `uv run --locked python scripts/workspace.py verify-raw`。
3. 改动入口要在临时目录用合成记录验证一次完整调用。对批次结果按工作流回读 ID、来源、正文版本、失败与排除计数，防止只检查文件存在。用最小复现核对重试是否重复入账。
4. 报告实际执行的命令、退出状态、检查了哪些产物、尚缺的输入及未执行项。未获授权时不触发联网标注。

适配自 [claude-scholar 的 verification-loop](https://github.com/Galaxy-Dawn/claude-scholar/blob/b672e80951a2348dd6136316d096603bf2dc5b83/skills/verification-loop/SKILL.md)，见[许可](../../../docs/third_party/claude-scholar-LICENSE.txt)。
