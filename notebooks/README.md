# Notebooks

建议编号命名，例如：

- `01_exploratory_analysis.ipynb`
- `02_parameter_sensitivity.ipynb`
- `03_main_figures.ipynb`

Notebook 只负责探索和展示；可复用的模型、指标和数据处理逻辑应放入 `src/opinion_morality/` 并由测试覆盖。运行前固定随机种子，提交前清理大型输出和敏感数据。

