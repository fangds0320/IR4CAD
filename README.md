# IR4CAD

WHUCAD 序列 → 通用 CAD 中间表示 → CadQuery / FreeCAD 重构 → 几何评价。面向本科毕设的有限操作集原型，无需训练或微调。

## 当前范围

- 支持 WHUCAD 33 列序列，直线、圆弧、圆草图，限定拉伸、布尔与旋转。无法解释的高级特征保留为 unresolved，完整重构会明确失败。
- IR 可生成独立 CadQuery Python 脚本和 FreeCAD 宏；支持几何选边的圆角、倒角。FreeCAD 导出可编辑 `.FCStd`，两后端均输出 STEP/STL。
- 可选 LLM/双角色流程提出依赖合法的步骤重排或几何选边。维度、布尔语义等受保护。候选通过体积、面积、包围盒、实体有效性、实体数及 STEP 对称差验收后，其实际产物成为最终输出；否则记录原因并回退到规则后端。
- 默认规则模式零 API 调用。模拟 API 测试不代表真实模型效果；系统没有解决全部 WHUCAD 原生拓扑索引。
- STEP 逆向属于实验扩展，仅识别单个无孔、全平面的棱柱，并回建验证源坐标下几何。不能恢复原始特征历史。
- SolidWorks/Inventor COM 适配尚未实现，不列为支持平台。

## 快速运行（PowerShell）

```powershell
cd 'D:\PyCharm IDE\Python_Projects\IR4CAD'
.\.venv\Scripts\python.exe -m ir4cad doctor
.\.venv\Scripts\python.exe -m ir4cad run examples/plate_hole.ir.json --output runs/demo --backends cadquery freecad
.\.venv\Scripts\python.exe -m ir4cad codegen examples/plate_hole.ir.json --output runs/codegen --platforms cadquery freecad
.\.venv\Scripts\python.exe -m ir4cad verify-codegen examples/plate_hole.ir.json --backend freecad --output runs/codegen_check
.\.venv\Scripts\python.exe -m ir4cad serve --runs runs --port 8765
```

本机 `.venv` 和 `.tools` 已保留。新环境使用 `python -m pip install -e ".[cad,dev]"`；FreeCAD 路径可通过 `IR4CAD_FREECAD_CMD` 设置。实际运行版本记录于实验 environment.json。

LLM 模式需要设置 `IR4CAD_LLM_BASE_URL`、`IR4CAD_LLM_MODEL`、`IR4CAD_LLM_API_KEY`，再添加 `--mode llm` 或 `--mode multi-agent`。每个平台分别规划和验证。密钥不写入源码或结果。转换仍以规则解码为前提，不是原始序列端到端大模型翻译。

## 最新验证与实验

- [状态与修复说明](docs/STATUS.md)
- [最新实验报告](experiments/current/results/REPORT.md)
- [实验协议](experiments/current/实验说明.md)
- [IR 定义](docs/IR_SPEC.md)
- [评价口径](docs/EVALUATION.md)
- [清理清单](docs/CLEANUP.json)

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check src tests scripts
.\.venv\Scripts\python.exe -m ir4cad.experiments run --suite analytic
.\.venv\Scripts\python.exe -m ir4cad.experiments run --suite validation
.\.venv\Scripts\python.exe -m ir4cad.experiments run --suite test
.\.venv\Scripts\python.exe -m ir4cad.experiments report
.\.venv\Scripts\python.exe scripts/supplementary_checks.py
```

默认实验协议为 experiments/current，输出为 runs/current。源码改变后必须指定新的 `--output`，不能混用指纹。当前测试样本曾在 thesis_v1 查看过；新运行属于软件回归，不作为全新未见测试。数据继续复用 data/thesis_v1，避免重复下载。

## 目录

`src` 源码；`tests` 有效回归测试；`examples` 标准 IR 示例；`docs` 规范及状态；`scripts` 可复用脚本；`experiments/current` 当前协议与精简证据；`runs/current` 当前模型与日志；`data` 数据集；`.venv`/`.tools` 运行环境。

旧正式实验已归档至项目旁的 `IR4CAD_archive/historical_evidence_20261213.zip`；失败演示、临时诊断、重复研究下载和缓存清理记录见 CLEANUP.json。历史实验不与当前结果混用。
