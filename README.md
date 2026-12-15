# research-data-cleaning

科研数据清洗与处理 Skill（Agentic Science Playground · challenge-a0e888fa）。

一个可被 Agent 调用的科研数据清洗 Skill：先读数据字典与清洗工单，再按外置规则执行
确定性清洗——缺失值五态分类（未检测/低于检出限/录入缺失/真值 0/无效占位符，只标记不填补）、
异常值分级标记、近似重复识别与主键冲突检测、格式与单位转换（可逆留痕，含 mg/L↔μg/mL
等因子 1.0 的等价单位）、字段级数据质量报告（数字全部由脚本从同一张结果表计算）。

## 目录

- `SKILL.md` — Skill 入口：工作流、硬规则、异常处理、调用约定
- `scripts/clean.py` — 确定性清洗流水线（Python 3.10+，仅标准库 + numpy，无 pandas 硬依赖）
- `assets/` — 清洗配置模板、缺失值词表、单位换算表
- `references/` — 运行时契约、字典→配置映射、清洗规则详解、编码修复指南
- `examples/` — 最小调用示例（示意脏数据 + 字典 + 工单 + 配置 + 预期输出）
- `SUBMISSION.md` — 作品说明（好任务 / 好作品 / 好效果）
- `trace/agent_session.jsonl` — 开发过程真实会话日志

## 快速开始

```bash
# 1. 按数据字典与清洗工单写出 cleaning_config.json（模板见 assets/）
# 2. 运行确定性流水线：
python3 scripts/clean.py \
  --config examples/example_config.json \
  --work /app/work \
  --out /app/output \
  --case-json /input/case.json
# 3. 复核 /app/output 下的 cleaned_data.csv、change_log.csv、quality_report.md、
#    cleaning_summary.json 与 result.json（骨架由 --case-json 自动生成）
```

## 赛题

[科研数据清洗与处理（challenge-a0e888fa）](https://play.bohrium.com/#challenge-a0e888fa)，
Agentic Science Playground。正式案例、白板与对照由平台提供；本仓库不包含正式案例答案。
