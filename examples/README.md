# 最小调用示例（接口示意）

本目录给出**一组示意输入**与预期调用方式，用于说明 Skill 的接口与完整流程。
**它不是正式案例，也不冒充正式案例结果**（正式案例与对照由平台提供）。

## 文件

- `example_data.csv`：示意脏数据（含大小写/空格重复、-999 与空白缺失、欧洲小数、
  科学计数、`<0.01` 检出限、超上限异常、999 缺失占位）。
- `example_dictionary.md`：示意数据字典（字段语义、单位、缺失约定、质控规则）。
- `example_workorder.md`：示意清洗工单。
- `example_config.json`：由字典+工单翻译出的清洗配置。
- `example_expected_output.md`：示意输出说明（标注为示例）。

## 调用方式

```bash
# 1. 读字典与工单，写出 cleaning_config.json（见 example_config.json）
# 2. 运行脚本（路径按实际安装位置解析）
python3 /skills/weekly-skill/scripts/clean.py \
  --config examples/example_config.json \
  --work /app/work \
  --out /app/output

# 3. 复核 /app/output 下的 quality_report.md、change_log.csv、cleaning_summary.json
# 4. 回填 result.json（output_contract 字段 + case_id + status/sources/uncertainty）
```

## 产物（写到 --out）

- `cleaned_data.csv`：标准化数据表（含 `_src_row`、`_row_status`、`_notes`）。
- `change_log.csv`：行级变更记录（rule_id → 输入行 → 原值 → 新值 → 理由/公式）。
- `duplicates.csv`：重复组（有重复时）。
- `quality_report.md`：字段级问题清单（数字由脚本计算）。
- `cleaning_summary.json`：结构化统计，供 result.json 引用。
- 图（配置了 charts 时）。
