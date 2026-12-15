---
name: research-data-cleaning
description: >
  科研数据清洗与标准化。当任务要求对科研/文献数据表做缺失值、异常值、重复记录、
  格式与单位转换、数据质量报告等清洗处理，或输入包含数据字典(data dictionary)、
  字段语义、单位/质控规则和清洗工单(cleaning workorder)时使用。触发词：
  数据清洗、数据标准化、清洗规则、缺失值、异常值、去重、单位换算、数据质量报告、
  clean/standardize/quality-check tabular scientific data、/input/case.json + dictionary/workorder。
  不适用：统计建模与假设检验、论文写作、数据库运维、实验方案设计。
---

# 科研数据清洗与处理 Skill

把"脏"的科研数据表（从已发表文献转录、带组织方注入的存储/编码故障）清洗成
**可复核、可复跑、可逐字段追溯**的标准化数据表，并同步产出字段级质量报告、
行级变更记录和结构化结果。本 Skill 面向 Harbor 运行时：输入在 `/input/case.json`
与 `task.md`，工作目录 `/app/work`，最终结果写到 `/app/output`。

## 一条不能违反的底线

1. **先读数据字典和工作单，再动数据。** 字段语义、单位、质控规则、主键、清洗要求
   全部来自组织方提供的 dictionary 与 cleaning workorder。没有依据的"清洗"等于污染。
2. **缺失值和非法值只标记，不填补。** 禁止按列均值/中位数/众数填补，禁止用 0 或
   任意值替换缺失。区分"未检测""低于检出限""录入缺失""真值 0""无效占位符(-999 等)"，
   缺失处保持空缺并记录缺失类型。禁止把缺失当 0 统计。
3. **不推断总体统计量。** 本题数据是"已发表聚合表的转录"，不是原始实验；不要对
   缺失/非法来源值做插补或外推，不要编造标准差、p 值等未给出的统计量。
4. **每次改动都留痕。** 被改的值必须能沿"规则编号 → 输入行 → 原始值 → 新值 →
   换算公式/理由"回到来源。原始文件只读，永不被覆盖。
5. **报告数字必须与结果表一致。** 质量报告里的缺失率、异常条数、重复组数、换算条数
   全部由脚本从同一张结果表计算得到，禁止手写数字。
6. **诚实标注状态。** 无法识别的单位、无法修复的编码、无法解释的冲突、失败的查询，
   单独列出并标记为"待人工确认"，不静默修改、不掩盖。

## 输入与输出

运行时输入（以实际文件为准，不要凭标签猜内容）：

- `/input/case.json`：本案例定义，含任务说明、材料路径、`output_contract`（结果必须
  回填的字段）和 `case_id`。**先读它，照它的 output_contract 组织 result.json。**
- `task.md`：本题总任务书（一般等于 `/input/task.md`）。
- 材料文件：数据表（CSV/TSV/XLSX，可能带编码/分隔符/缺失/单位故障）、数据字典、
  单位与质控规则、清洗工单。位置以 case.json 或 `environment/resources.yaml` 为准。

输出（写到 `/app/output`，可编辑格式另附真实渲染预览）：

- `result.json`：包含 case.json 里 output_contract 的**全部字段** + `case_id`；
  另含 `status`（success/partial/failed 及原因）、`sources`、`uncertainty`、
  `change_summary` 和产物路径。传入 `--case-json` 时由脚本自动生成骨架后人工核对；
  不得伪造缺失的软件状态或科学数据。
- `cleaned_data.csv`：标准化后的数据表，附加 `_src_row`（输入行号）与
  `_row_status`（ok/missing/outlier/converted/duplicate 等）供追溯。
- `change_log.csv`：行级变更记录（rule_id, field, src_row, original, new, action, reason, formula）。
- `quality_report.md`：字段级问题清单，数字全部由脚本计算。
- `cleaning_summary.json`：脚本产出的结构化统计，供 result.json 引用。

## 工作流程（严格按序）

### 第 0 步：定位文件与 Skill 资源

- 读 `/input/case.json`、`task.md`，列出 case.json 中声明的材料路径并逐一读实际文件。
- 本 Skill 的脚本和资源与本 SKILL.md 同目录（评测方安装于 `/skills/weekly-skill`）。
  用相对本文件的路径解析 `scripts/clean.py`、`assets/*`；若不确定安装根，先 `ls` 定位。
- 确认 Python 3 与 numpy 可用（`python3 -c "import numpy"`）。缺少 pandas 不影响脚本
  主流程（脚本仅用 pandas 读 xlsx，缺失时明确报错而不是静默失败）。

### 第 1 步：盘点并读数据字典

读 dictionary（字段字典）与 workorder（清洗工单），逐字段提取并记录到 `cleaning_config.json`：

- 字段名（原文列名 → 规范字段名）、字段含义、数据类型；
- 单位（原单位 → 目标单位，换算因子/公式、有效位数）；
- 缺失值约定（哪些占位符表示缺失，各占位符的语义：未检测/低于检出限/录入缺失）；
- 质控规则（物理上下限、允许值集合、每指标单位/数字区域规则）；
- 主键 / 行身份（sample_id、时间戳、受试者标识等，用于去重与追溯）。

**不要跳读**：这一步是后续所有动作的依据。参考 `references/dictionary-to-config.md`。

### 第 2 步：写清洗配置

按 `assets/cleaning_config.template.json` 的结构，把第 1 步提取的规则写成
`/app/work/cleaning_config.json`。要点：

- `tables[]`：每个数据文件一个条目，写明路径、分隔符、编码提示、表头行、主键、要丢弃的列。
- `columns[]`：每个要处理的列一条，写明 raw→field 映射、类型、单位换算、缺失占位符、
  质控规则、有效位数。未知单位**留空 `unit` 并在 `qc`/`note` 标注**，不要猜。
- `dedup`：真实主键与近似匹配策略；不同条件/来源上下文**不得**错并（合并前核对
  entity/condition 字段是否一致）。
- `outputs`/`charts`：产物路径与需要的图。

### 第 3 步：运行脚本

```bash
python3 /skills/weekly-skill/scripts/clean.py \
  --config /app/work/cleaning_config.json \
  --work /app/work \
  --out /app/output \
  --case-json /input/case.json
```

脚本会：检测并修复编码（含常见 mojibake 回环）、嗅探分隔符、解析表、按配置做
缺失分类/类型转换/单位换算/质控标记/去重，并**从同一数据计算**出清洗表、变更记录、
质量报告、结构化摘要和（可选）图。脚本对每个文件只读、输出到新文件，原始文件不动。
传入 `--case-json /input/case.json` 时，脚本还会读取 case.json 的 `output_contract`
并生成 `result.json` **骨架**（契约字段全部就位，能自动对应的值已填好）。

### 第 4 步：复核脚本输出

读脚本产出的 `quality_report.md`、`change_log.csv`、`cleaning_summary.json`，检查：

- 缺失率/异常条数/重复组/换算条数是否与 `cleaned_data.csv` 一致；
- 每条变更是否带 rule_id 且可追溯到输入行；
- 有没有脚本标为"待人工确认"的项（未知单位、编码无法修复、冲突键）。

若字典里有脚本未能覆盖的规则，补写配置重跑；**不要手改成品表**（会破坏一致性）。

### 第 5 步：生成图（仅当 case 要求）

case 要求统计/图表时，用脚本的 `charts` 配置或单独用 matplotlib 生成，写到
`/app/output`（PNG）。图表只反映清洗后的数据，标题注明字段、单位和样本量。

### 第 6 步：核对并完成 result.json

脚本已生成 `/app/output/result.json` 骨架：case.json 里 `output_contract` 的**每个字段
都已就位**（能自动对应的值已填入，如清洗表/报告路径、case_id、status）。逐字段核对：

- 语义是否符合案例任务要求（脚本只做启发式对应，语义以 case 为准）；
- 未覆盖的字段保持 null，并把原因写进 `uncertainty`；
- 补齐 `sources`/`uncertainty`/`change_summary` 中脚本未能自动填写的部分；
- 引用 `cleaning_summary.json` 的数字，不手写。见 `references/runtime-contract.md`。

## 异常与失败处理

| 情况 | 处置 |
|-|-|
| 空表 / 无数据行 | 产出空清洗表 + 报告说明"0 行"，status=partial，不报异常中止 |
| 全列缺失 | 按字典逐列标注缺失类型，报告缺失率 100%，不填补 |
| 编码乱码不可修复 | 保留原始字节副本，报告定位到具体行列，标记"待人工确认" |
| 单位不明/冲突 | 不做换算，原值保留，`unit` 留空并在报告/变更记录标注待确认 |
| 主键冲突 | 不自动覆盖，分组输出重复组，keep 策略与理由写入变更记录 |
| 文件损坏/权限不足 | 捕获异常，result.json status=failed 并写清原因与定位 |
| 依赖缺失 | 用 stdlib+numpy 兜底；xlsx 需 pandas 时明确报错而非跳过 |

原则：**任何无法确定的值都显式暴露，而不是静默处理。**

## 最小调用示例

见 `examples/`：`example_data.csv`（示意脏数据）+ `example_dictionary.md` +
`example_workorder.md` + `example_config.json` + 预期输出说明。该示例是**接口示意**，
用于说明调用方式和输出格式，**不是正式案例答案**。

## 依赖与版本

- Python 3.10+，numpy（运行时 scientific-python 已装）；pandas 仅用于 xlsx（可选）。
- 无需安装第三方包；脚本不联网、不写原始文件、确定性运行（无随机种子依赖）。
