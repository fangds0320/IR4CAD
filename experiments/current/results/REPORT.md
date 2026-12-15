# IR4CAD 毕设实验结果（程序从原始回执生成）

环境指纹：`9284e7b5b2250b71995d5b672ab22d0f0b6270a77b994089ff2b00de6b9a0450`。所有已选择样本保留在分母中；超时、下载或转换失败不删除、不补抽。

## 1. 数据与评价口径

- WHUCAD 序列版本：`87c85a74d233115b85a4aaef95b5b301038d6025`。
- 作者 STEP 版本：`864668c06d09fbf1d0e0e40af12bc1e87d93a8e3`；作者 STL 版本：`795fbf9951f204cbf4ee30e372c1a1ce9fdfae2e`。
- 从官方 validation/test 分别按人工构建 manual、增强 augmented 分层，用固定哈希排序抽样。
- 各层抽样数量：`{'validation': 20, 'test': 120}`；本实验不是完整官方测试集。
- 规则转换、不训练模型。序列 → IR → CadQuery / FreeCAD → 几何评价。
- 不使用逐模型缩放、平移配准或 ICP；归一化源坐标按 1:1 映射到声明的 mm 坐标，不代表真实制造尺寸。
- 执行成功、有效实体、跨后端一致、独立参考几何一致是不同指标。
- BREP 几何通过：完整有效重构、实体数一致，体积/面积/包围盒相对误差与对称差体积比均不超过固定阈值。
- 固定阈值：`{'volume_relative_error': 1e-06, 'area_relative_error': 1e-06, 'bbox_relative_error': 1e-06, 'symmetric_difference_relative_volume': 1e-06}`。STEP 参考使用作者几何而非从本项目 IR 生成。
- 采样 Chamfer 为双向最近邻平方距离均值，再除参考包围盒对角线平方；采样 Hausdorff 除参考对角线。
- 采样点数 5000，种子 42。这些是采样近似，不是精确曲面 Hausdorff。
- 下列 95% Wilson 区间是描述性二项近似；未进行有限总体修正。两层平衡抽样不能直接汇总称为整个 WHUCAD 成功率。

## 2. 全部执行结果

| 实验 | 层 | 后端 | 尝试 | 完整执行 | 有效完整 | 完整执行率 [95% CI] | 部分输出 |
|---|---|---|---:|---:|---:|---|---:|
| analytic_rule | analytic | cadquery | 26 | 26 | 26 | 100.0% [87.1%, 100.0%] | 0 |
| analytic_rule | analytic | freecad | 26 | 26 | 26 | 100.0% [87.1%, 100.0%] | 0 |
| test_rule | augmented | cadquery | 120 | 0 | 0 | 0.0% [0.0%, 3.1%] | 0 |
| test_rule | augmented | freecad | 120 | 0 | 0 | 0.0% [0.0%, 3.1%] | 0 |
| test_rule | manual | cadquery | 120 | 22 | 22 | 18.3% [12.4%, 26.2%] | 0 |
| test_rule | manual | freecad | 120 | 24 | 24 | 20.0% [13.8%, 28.0%] | 0 |
| validation_rule | augmented | cadquery | 20 | 0 | 0 | 0.0% [0.0%, 16.1%] | 0 |
| validation_rule | augmented | freecad | 20 | 0 | 0 | 0.0% [0.0%, 16.1%] | 0 |
| validation_rule | manual | cadquery | 20 | 5 | 5 | 25.0% [11.2%, 46.9%] | 0 |
| validation_rule | manual | freecad | 20 | 5 | 5 | 25.0% [11.2%, 46.9%] | 0 |

## 3. 独立 STEP 参考评价

通过数以所有尝试为分母保留覆盖限制；条件通过率只在实际获得 STEP 比较的完整模型上计算。

| 实验 | 层 | 后端 | 尝试 | 参考可得 | 已比较 | 属性通过 | BREP 通过 |
|---|---|---|---:|---:|---:|---:|---:|
| test_rule | augmented | cadquery | 120 | 113 | 0 | 0 | 0 |
| test_rule | augmented | freecad | 120 | 113 | 0 | 0 | 0 |
| test_rule | manual | cadquery | 120 | 25 | 6 | 5 | 5 |
| test_rule | manual | freecad | 120 | 25 | 7 | 5 | 5 |
| validation_rule | augmented | cadquery | 20 | 19 | 0 | 0 | 0 |
| validation_rule | augmented | freecad | 20 | 19 | 0 | 0 | 0 |
| validation_rule | manual | cadquery | 20 | 20 | 5 | 5 | 5 |
| validation_rule | manual | freecad | 20 | 20 | 5 | 5 | 5 |

## 4. 解析案例与坐标变换验证

8 个建模示例加 18 个矩形块尺度/旋转/平移控制，共 26 个案例。圆角、倒角示例没有独立闭式体积标签，仅测执行与后端一致性。

| 后端 | 完整执行 | 可作解析比较 | 解析比较通过 |
|---|---:|---:|---:|
| cadquery | 26/26 | 24 | 24 |
| freecad | 26/26 | 24 | 24 |

## 5. 几何误差（中位数 / P95 / 最大值）

仅下表注明为 full 的结果可作为完整模型误差；prefix 结果单独标识，不计入完整成功。

| 实验 | 层 | 后端 | 参考 | 完整 | 指标 | N | Median | P95 | Max |
|---|---|---|---|---|---|---:|---:|---:|---:|
| analytic_rule | analytic | cadquery | analytic_reference | True | area_relative_error | 18 | 0 | 0 | 0 |
| analytic_rule | analytic | cadquery | analytic_reference | True | bbox_relative_error | 21 | 0 | 0 | 0 |
| analytic_rule | analytic | cadquery | analytic_reference | True | volume_relative_error | 24 | 1.819e-16 | 1.85e-16 | 2.573e-16 |
| analytic_rule | analytic | cadquery | cross_backend_consistency | True | area_relative_error | 26 | 0 | 1.058e-16 | 5.808e-13 |
| analytic_rule | analytic | cadquery | cross_backend_consistency | True | bbox_relative_error | 26 | 1.219e-16 | 1.989e-16 | 2.501e-15 |
| analytic_rule | analytic | cadquery | cross_backend_consistency | True | chamfer_squared_normalized | 26 | 8.766e-05 | 9.528e-05 | 0.0001153 |
| analytic_rule | analytic | cadquery | cross_backend_consistency | True | hausdorff_sampled_normalized | 26 | 0.0277 | 0.03268 | 0.03415 |
| analytic_rule | analytic | cadquery | cross_backend_consistency | True | volume_relative_error | 26 | 1.633e-16 | 5.457e-16 | 1.468e-12 |
| analytic_rule | analytic | freecad | analytic_reference | True | area_relative_error | 18 | 0 | 0 | 0 |
| analytic_rule | analytic | freecad | analytic_reference | True | bbox_relative_error | 21 | 1.219e-16 | 1.989e-16 | 1.989e-16 |
| analytic_rule | analytic | freecad | analytic_reference | True | volume_relative_error | 24 | 1.819e-16 | 3.638e-16 | 3.638e-16 |
| test_rule | manual | cadquery | cross_backend_consistency | True | area_relative_error | 22 | 1.58e-16 | 1.896e-15 | 2.077e-15 |
| test_rule | manual | cadquery | cross_backend_consistency | True | bbox_relative_error | 22 | 2.604e-17 | 1.024e-16 | 0.03622 |
| test_rule | manual | cadquery | cross_backend_consistency | True | chamfer_squared_normalized | 22 | 8.307e-05 | 0.0001181 | 0.0001213 |
| test_rule | manual | cadquery | cross_backend_consistency | True | hausdorff_sampled_normalized | 22 | 0.02801 | 0.03441 | 0.03469 |
| test_rule | manual | cadquery | cross_backend_consistency | True | volume_relative_error | 22 | 1.605e-16 | 2.563e-15 | 5.209e-15 |
| test_rule | manual | cadquery | external_reference | True | chamfer_squared_normalized | 22 | 8.506e-05 | 0.0001167 | 0.000123 |
| test_rule | manual | cadquery | external_reference | True | hausdorff_sampled_normalized | 22 | 0.02903 | 0.03441 | 0.03516 |
| test_rule | manual | cadquery | official_step_reference | True | area_relative_error | 6 | 1.406e-12 | 1.897e-05 | 2.53e-05 |
| test_rule | manual | cadquery | official_step_reference | True | bbox_relative_error | 6 | 4.72e-13 | 2.372e-08 | 3.162e-08 |
| test_rule | manual | cadquery | official_step_reference | True | symmetric_difference_relative_volume | 6 | 0 | 0 | 0 |
| test_rule | manual | cadquery | official_step_reference | True | volume_relative_error | 6 | 1.81e-12 | 3.614e-05 | 4.819e-05 |
| test_rule | manual | freecad | external_reference | True | chamfer_squared_normalized | 24 | 8.367e-05 | 0.0001226 | 0.002566 |
| test_rule | manual | freecad | external_reference | True | hausdorff_sampled_normalized | 24 | 0.02909 | 0.066 | 0.2485 |
| test_rule | manual | freecad | official_step_reference | True | area_relative_error | 7 | 1.807e-12 | 0.1495 | 0.2135 |
| test_rule | manual | freecad | official_step_reference | True | bbox_relative_error | 7 | 5.446e-13 | 9.685e-08 | 1.248e-07 |
| test_rule | manual | freecad | official_step_reference | True | symmetric_difference_relative_volume | 7 | 0 | 0.2922 | 0.4175 |
| test_rule | manual | freecad | official_step_reference | True | volume_relative_error | 7 | 2.205e-12 | 0.3453 | 0.4933 |
| validation_rule | manual | cadquery | cross_backend_consistency | True | area_relative_error | 5 | 0 | 1.701e-16 | 2.127e-16 |
| validation_rule | manual | cadquery | cross_backend_consistency | True | bbox_relative_error | 5 | 3.251e-17 | 5.952e-17 | 5.954e-17 |
| validation_rule | manual | cadquery | cross_backend_consistency | True | chamfer_squared_normalized | 5 | 5.371e-05 | 9.203e-05 | 0.0001012 |
| validation_rule | manual | cadquery | cross_backend_consistency | True | hausdorff_sampled_normalized | 5 | 0.02118 | 0.02907 | 0.0307 |
| validation_rule | manual | cadquery | cross_backend_consistency | True | volume_relative_error | 5 | 1.112e-16 | 1.973e-16 | 2.02e-16 |
| validation_rule | manual | cadquery | external_reference | True | chamfer_squared_normalized | 5 | 5.455e-05 | 9.39e-05 | 0.0001037 |
| validation_rule | manual | cadquery | external_reference | True | hausdorff_sampled_normalized | 5 | 0.02158 | 0.02948 | 0.03124 |
| validation_rule | manual | cadquery | official_step_reference | True | area_relative_error | 5 | 4.541e-13 | 2.581e-12 | 2.941e-12 |
| validation_rule | manual | cadquery | official_step_reference | True | bbox_relative_error | 5 | 2.257e-13 | 4.946e-13 | 5.129e-13 |
| validation_rule | manual | cadquery | official_step_reference | True | symmetric_difference_relative_volume | 5 | 0 | 0 | 0 |
| validation_rule | manual | cadquery | official_step_reference | True | volume_relative_error | 5 | 8.706e-13 | 7.671e-11 | 9.557e-11 |
| validation_rule | manual | freecad | external_reference | True | chamfer_squared_normalized | 5 | 5.499e-05 | 9.27e-05 | 0.0001018 |
| validation_rule | manual | freecad | external_reference | True | hausdorff_sampled_normalized | 5 | 0.02063 | 0.02942 | 0.03059 |
| validation_rule | manual | freecad | official_step_reference | True | area_relative_error | 5 | 4.541e-13 | 2.581e-12 | 2.941e-12 |
| validation_rule | manual | freecad | official_step_reference | True | bbox_relative_error | 5 | 2.257e-13 | 4.946e-13 | 5.129e-13 |
| validation_rule | manual | freecad | official_step_reference | True | symmetric_difference_relative_volume | 5 | 0 | 0 | 0 |
| validation_rule | manual | freecad | official_step_reference | True | volume_relative_error | 5 | 8.706e-13 | 7.671e-11 | 9.557e-11 |

## 6. 失败原因

| 实验 | 层 | 后端 | 原因 | 数量 |
|---|---|---|---|---:|
| test_rule | augmented | cadquery | unsupported_axis_or_topology | 118 |
| test_rule | augmented | cadquery | unsupported_Ext | 1 |
| test_rule | augmented | cadquery | unsupported_feature_limits | 1 |
| test_rule | augmented | freecad | unsupported_axis_or_topology | 118 |
| test_rule | augmented | freecad | unsupported_Ext | 1 |
| test_rule | augmented | freecad | unsupported_feature_limits | 1 |
| test_rule | manual | cadquery | unsupported_axis_or_topology | 94 |
| test_rule | manual | cadquery | solid_or_boolean_failure | 2 |
| test_rule | manual | cadquery | unsupported_feature_limits | 2 |
| test_rule | manual | freecad | unsupported_axis_or_topology | 94 |
| test_rule | manual | freecad | unsupported_feature_limits | 2 |
| validation_rule | augmented | cadquery | unsupported_axis_or_topology | 20 |
| validation_rule | augmented | freecad | unsupported_axis_or_topology | 20 |
| validation_rule | manual | cadquery | unsupported_axis_or_topology | 15 |
| validation_rule | manual | freecad | unsupported_axis_or_topology | 15 |

### 6.1 分层失败漏斗（解码 → 重构 → 几何等价）

失败不是单一"跑不通"：解码拒绝、后端拒绝/崩溃、几何不一致属于不同层，需分开计数与解释。

| 层 | 后端 | 尝试 | 解码成功 | 完整重构 | 参考比较通过 | 解码失败率 | 重构失败率 | 参考不一致率 | 端到端成功率 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| analytic_rule / analytic | cadquery | 26 | 26 | 26 | 24 | 0.0% | 0.0% | 0.0% | 92.3% |
| analytic_rule / analytic | freecad | 26 | 26 | 26 | 24 | 0.0% | 0.0% | 0.0% | 92.3% |
| test_rule / augmented | cadquery | 120 | 0 | 0 | 0 | 100.0% | 0.0% | 0.0% | 0.0% |
| test_rule / augmented | freecad | 120 | 0 | 0 | 0 | 100.0% | 0.0% | 0.0% | 0.0% |
| test_rule / manual | cadquery | 120 | 24 | 22 | 5 | 80.0% | 1.7% | 0.8% | 4.2% |
| test_rule / manual | freecad | 120 | 24 | 24 | 5 | 80.0% | 0.0% | 1.7% | 4.2% |
| validation_rule / augmented | cadquery | 20 | 0 | 0 | 0 | 100.0% | 0.0% | 0.0% | 0.0% |
| validation_rule / augmented | freecad | 20 | 0 | 0 | 0 | 100.0% | 0.0% | 0.0% | 0.0% |
| validation_rule / manual | cadquery | 20 | 5 | 5 | 5 | 75.0% | 0.0% | 0.0% | 25.0% |
| validation_rule / manual | freecad | 20 | 5 | 5 | 5 | 75.0% | 0.0% | 0.0% | 25.0% |

### 6.2 各层失败原因分布

| 层 | 后端 | 层 | 类别 | 数量 |
|---|---|---|---|---:|
| analytic_rule / analytic | cadquery | reference_not_evaluated | ok | 2 |
| analytic_rule / analytic | freecad | reference_not_evaluated | ok | 2 |
| test_rule / augmented | cadquery | decode | unsupported_Ext | 1 |
| test_rule / augmented | cadquery | decode | unsupported_axis_or_topology | 118 |
| test_rule / augmented | cadquery | decode | unsupported_feature_limits | 1 |
| test_rule / augmented | freecad | decode | unsupported_Ext | 1 |
| test_rule / augmented | freecad | decode | unsupported_axis_or_topology | 118 |
| test_rule / augmented | freecad | decode | unsupported_feature_limits | 1 |
| test_rule / manual | cadquery | decode | unsupported_axis_or_topology | 94 |
| test_rule / manual | cadquery | decode | unsupported_feature_limits | 2 |
| test_rule / manual | cadquery | reconstruct | solid_or_boolean_failure | 2 |
| test_rule / manual | cadquery | reference_mismatch | ok | 1 |
| test_rule / manual | cadquery | reference_not_evaluated | ok | 16 |
| test_rule / manual | freecad | decode | unsupported_axis_or_topology | 94 |
| test_rule / manual | freecad | decode | unsupported_feature_limits | 2 |
| test_rule / manual | freecad | reference_mismatch | ok | 2 |
| test_rule / manual | freecad | reference_not_evaluated | ok | 17 |
| validation_rule / augmented | cadquery | decode | unsupported_axis_or_topology | 20 |
| validation_rule / augmented | freecad | decode | unsupported_axis_or_topology | 20 |
| validation_rule / manual | cadquery | decode | unsupported_axis_or_topology | 15 |
| validation_rule / manual | freecad | decode | unsupported_axis_or_topology | 15 |

### 6.3 Freecad 对称差高尾样本（≥ P95）

指标 `symmetric_difference_relative_volume`，分位 `0.95`，按实验套件和数据层分别计算阈值，共 1 个样本。

P95 is computed separately per suite and stratum using official STEP comparisons only. Small-N tails are descriptive, not evidence of a backend defect.

| 样本 | 层 | 参考 | 对称差 | 体积误差 | 包围盒误差 | 采样 Hausdorff | 是 P95 的倍数 |
|---|---|---|---:|---:|---:|---:|---:|
| test_rule / 0101/100002728 | manual | official_step_reference | 0.4175 | 0.4933 | 1.248e-07 | — | 1.429 |

端到端通过率为参考比较通过数/全部尝试数；未评价不算通过，也不等同于几何错误。验证集和测试集按 suite 分开。

每个高尾样本需逐个查看其布尔历史/重建序列，再判断是 FreeCAD 特有缺陷还是共享前端误差被放大。

高级特征/拓扑选择无法解析时显式拒绝，不能通过删除特征伪装成完整重构。

## 7. 结论与不能声称的内容

- 本轮为限定操作集的跨后端重构实验；不是全特征 CAD 转换或全数据集基准。
- CadQuery 和 FreeCAD 共享 OCCT 生态，不能视为两个独立几何内核；CadQuery 没有 FreeCAD 原生特征历史。
- 与作者 STEP 的属性与对称差体积一致，比单纯跨后端一致更有说服力，但不证明原生参数约束或命名拓扑完全一致。
- 工业 CAD COM 适配与完整拓扑匹配尚未完成；是否满足多平台验收需导师确认。
- 大模型/多智能体未实际调用时，不给出其效果、优越性、token 消耗或消融结论。
- 可选 LLM 工作流不再重写 IR，而是基于确定性中性序列规划平台建模序列与几何拓扑选择；草稿只有在回跑后与确定性结果几何一致才会被采纳，否则整体丢弃。
- LLM 路径不执行模型生成的 Python：模型只返回 JSON，由平台编译器转成原生脚本。
- 规则方法没有学习训练过程；validation 用于工程检查，test 结果不得用于事后挑选阈值或无披露地改代码。
- 时间统计在本机有限并发下测得，不作为跨机器或 API 公平耗时比较。

尚无执行回执的样本数：0。

本轮沿用已查看过的 WHUCAD 测试样本，属于软件回归验证，不作为新的未见测试。

原始证据位于每个样本的 job.json、receipt.json、summary.json、IR、几何文件与日志。
统计表见 per_sample.csv、geometry_metrics.csv、feature_coverage.csv、failures.csv 与 results.json。
采样指标底噪/扰动检验及原生参数编辑检验由附加脚本写入 supplementary 目录，未运行不得声称完成。
