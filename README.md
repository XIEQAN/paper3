# Paper 3：智能体模拟与舆论道德

本工作空间负责已抓取知乎中文评论的预处理、清洗和文本标注。以单条评论为工作单位，识别、提取和标注评价对象，并识别不文明表达、不宽容表达及其他表达。主要职责是评估具体工作流，拉取和验证标注模型，以及编写、运行和维护处理与标注代码。AI 协作和批次执行指引见 [AGENTS.md](AGENTS.md)。

论文研究关注公共话语中的责任归因指向与后续不宽容表达，优先以评论树为分析单位，使用 LLM 标注责任归因，主比较为“仅个体归责”与“个体＋身份类别归责”。评论级特征可为后续评论树研究提供输入，树级建模和统计分析按具体任务开展。智能体模拟保留为可能的平行研究，论文正文在其他设备维护。

## 项目文档与当前进度

**2026-12-13 回退至原始数据。** 唐山、西安、徐州各保留 3 份原始工作簿，共 9 份、13 张工作表。原始文件的位置和字段说明见[数据字典](docs/data_dictionary.md)。回退情况和既有批次的执行经过见[数据处理滚动说明](docs/数据处理滚动说明.md#2026-12-13-回退至原始数据)。新一轮预处理、评论树梳理、抽样与标注按[AGENTS.md](AGENTS.md)和当批确认的安排开展。

| 文档 | 用途 |
| --- | --- |
| [AI 协作指引](AGENTS.md) | 工作范围、两条评论级标注主线及执行分工 |
| [数据字典](docs/data_dictionary.md) | 原始文件用途、连接字段、表间重叠、实例和标准字段草案 |
| [可复现性约定](docs/reproducibility.md) | 数据、标注与分析的版本和运行记录要求 |
| [大规模中文文本处理操作指南](docs/large_scale_text_workflow.md) | 从 Python 基础到来源检查、格式转换、中文文本准备、批量标注和树级分析 |
| [数据处理滚动说明](docs/数据处理滚动说明.md) | 每一步执行计划、实际结果与检查，持续更新 |

当前目录缺少 `docs/项目研究说明.md` 与 `docs/数据分析与处理规划.md`。以往批次的决定可在滚动说明回查。

## 环境初始化

要求 Python 3.11 或更高版本。Windows PowerShell：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev,analysis]"
pytest
```

macOS / Linux：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev,analysis]"
pytest
```

## 目录结构

```text
paper3_智能体模拟与舆论道德/
├─ .github/workflows/       # 持续集成
├─ configs/                 # 项目与实验配置模板
├─ data/
│  ├─ raw/                  # 原始数据（只读）
│  ├─ external/             # 外部来源数据
│  ├─ interim/              # 中间数据
│  └─ processed/            # 可供分析的数据
├─ docs/                    # 研究计划、数据字典、复现约定
├─ notebooks/               # 探索性分析
├─ outputs/
│  ├─ runs/                 # 实验运行产物
│  ├─ figures/              # 模型与分析图件
│  ├─ tables/               # 模型与分析表格
│  └─ logs/                 # 日志
├─ scripts/                 # 可重复执行的任务脚本
├─ src/opinion_morality/    # 正式、可复用的 Python 源码
├─ tests/                   # 自动化测试
└─ pyproject.toml           # 包、依赖和工具配置
```

## 使用约定

1. 原始数据只放在 `data/raw/`，后续代码不得原地修改它。
2. 临时探索放在 `notebooks/`，稳定逻辑移入 `src/opinion_morality/`。
3. 每项可复现实验在 `configs/experiments/` 使用独立配置文件。
4. 生成物分别写入 `outputs/runs/`、`figures/`、`tables/` 或 `logs/`。
5. 正式源码修改应同步添加到 `tests/`，研究口径同步记录到 `docs/`。
6. 数据和批量输出默认不进入版本控制，目录通过 `.gitkeep` 保留。

## 开发检查

```bash
ruff check .
ruff format --check .
mypy src
pytest --cov=opinion_morality --cov-report=term-missing
```

开始实现前，从滚动说明和数据字典核对当前批次的来源、清洗规则、对象与表达性质编码及验证计划。运行入口随新批次登记在[脚本说明](scripts/README.md)。共享配置 `configs/base.yaml` 为项目模板，实际运行参数随批次记录。确定许可证后补充 `LICENSE` 文件。
