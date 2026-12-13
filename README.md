# 知乎评论评价对象抽取

从一个事件开始，为每条焦点评论保留「作者评价了谁、哪句话表明了这种评价、指向能否核实」。第一项研究交付是可回查的人工标注候选清单。200–400 条是设计中的目标范围，事件、配额、模型和独立测试集方案尚待确认。

**当前进度**　已完成开发环境、批次目录管理和合成测试。原始输入保留唐山、西安、徐州各 3 份工作簿。尚未创建正式批次或执行抽样与模型标注。

| 需要做什么 | 从这里开始 |
| --- | --- |
| 理解研究边界和待定项 | [评价对象抽取技术设计](docs/评价对象抽取技术设计.md) |
| 找到每阶段的脚本、输入、交付位置 | **[工作流与文件位置](docs/工作流.md)** |
| 查看源文件和字段关系 | [数据字典](docs/data_dictionary.md) |
| 预览或初始化批次、核对原件 | [脚本入口](scripts/README.md) |
| 找到运行记录与交付物字段 | [输出约定](outputs/README.md) · [复现与验证](docs/reproducibility.md) |
| 查操作记录和历史决定 | [数据处理滚动说明](docs/数据处理滚动说明.md) |
| 用 Codex 协作、选择技能或审查角色 | [AGENTS.md](AGENTS.md) |

## 开发与运行

项目使用 uv、[Python 版本文件](.python-version) 和 [依赖锁](uv.lock)。在根目录执行以下命令。已初始化的本机可直接执行最后一行。

```powershell
uv sync --locked
uv run --locked pre-commit install
uv run --locked python scripts/check.py
```

编辑器选择 `.venv\Scripts\python.exe`。Windows 和 Linux 的检查命令相同。常规环境含 Excel、Parquet、聚类和结构验证工具。探索分析按需执行 `uv run --locked --extra analysis jupyter lab`，笔记本放在 `notebooks/`。模型权重和供应商 SDK 待选型后单独管理。

本地 Git 管理代码、工作流、模板、文档和合成测试。原始数据、批次配置、人工案例、模型输出和独立测试集须另行备份。文档中含历史来源示例，向外分享前检查可发布范围。

初学者可以参考[中文文本处理入门](docs/large_scale_text_workflow.md)。其中通用路线和旧统计设计只作背景。
