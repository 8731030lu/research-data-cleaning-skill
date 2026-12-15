# 示意输出说明（示例，非正式案例结果）

> 本文件说明 `example_config.json` 在 `example_data.csv` 上运行 `scripts/clean.py` 后
> **预期**产出什么，用于核对接口。它是**接口示意**，正式案例与对照由平台提供。

## 输入（9 条数据行）

| 行 | sample_id | conc | temp | 说明 |
|-|-|-|-|-|
| 2 | ABC-01 | 12.3 | 25.0 | 正常 |
| 3 | abc-01 | 12.4 | 25.1 | 大小写近似重复 |
| 4 | ABC-01(尾空格) | -999 | 25.2 | 重复 + 缺失(-999=低于检出限) |
| 5 | DEF-02 | 1,5 | 25.3 | 欧洲小数 |
| 6 | GHI-03 | 2.5e1 | 25.5 | 科学计数 |
| 7 | JKL-04 | <0.01 | 25.6 | 低于检出限 |
| 8 | MNO-05 | (空) | 999 | 缺失(空白/999) |
| 9 | PQR-07 | 150.0 | 25.8 | 超上限异常 |
| 10 | PQR-07 | 150.0 | 25.9 | 精确重复 |

## 预期关键结果

- **去重**：按 sample_id（大小写/空格不敏感）合并。组1 保留行2、移除行3/4；
  组2 保留行9、移除行10。→ 保留 6 行。
- **缺失**：行4 conc(-999)→低于检出限；行8 conc(空)→录入缺失；行8 temp(999)→录入缺失。
  缺失处保持空值，不填补。→ 保留行中缺失单元格 2 个。
- **数值解析**：`1,5`→1.5；`2.5e1`→25.0；`<0.01`→保留原串并标记 censored。
- **单位换算**：conc mg/L→μg/mL（因子 1.0），对每个数值 conc 记录换算
  `mg/L → ug/mL: (x) × 1.0`（数值不变但单位改变，仍留痕）。→ 换算 4 条。
- **异常**：PQR-07 conc=150.0 超出 [0,100]，标记 invalid + suspect。→ 标记 2 处（行7 censored、行9 QC）。
- **产物**：`cleaned_data.csv`、`change_log.csv`、`duplicates.csv`、`quality_report.md`、
  `cleaning_summary.json`、`fig_concentration.png`（若配置 charts）。

## 校验要点（自查清单）

1. 报告"输入总行数 9 / 保留 6 / 缺失 2 / 异常 2 / 换算 4 / 重复组 2"与结果表一致。
2. `change_log.csv` 每条变更带 `rule_id + src_row + original + new + action + formula`。
3. 原始 `example_data.csv` 未被修改（脚本只读）。
