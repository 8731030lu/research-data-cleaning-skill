# 运行时契约与 result.json

本 Skill 面向 Playground/Harbor 的 Skill 制作题运行环境。运行时约定（以 task.md 的
"Harbor技术提交约定"为准）：

- 输入：`/input/case.json`（案例定义，含 `output_contract` 与 `case_id`）与 `task.md`。
  材料（数据表、数据字典、单位/质控规则、清洗工单）路径由 case.json 或
  `environment/resources.yaml` 声明，必须读实际文件，不要凭标签猜内容。
- 工作目录：`/app/work`（放清洗配置与中间产物）。
- 输出目录：`/app/output`（最终清洗表、报告、图与 `result.json`）。
- Skill 安装位置：`/skills/weekly-skill`（脚本在本 SKILL.md 的 `scripts/` 下）。

## result.json 结构

`result.json` 必须**原样回填 case.json 里 output_contract 的全部字段**，并追加：

```json
{
  "<output_contract 每个字段>": "<按 case 要求回填>",
  "case_id": "从 case.json 取",
  "status": "success | partial | failed",
  "sources": { "case": "/input/case.json", "dictionary": "...", "workorder": "...", "data": ["..."] },
  "uncertainty": ["待人工确认项，逐条写明定位与原因"],
  "change_summary": {
    "rows_in": 123,
    "rows_kept": 120,
    "missing_cells": 4,
    "anomaly_flags": 2,
    "conversions": 7,
    "duplicate_groups": 1
  },
  "artifacts": {
    "cleaned_table": "/app/output/cleaned_data.csv",
    "change_log": "/app/output/change_log.csv",
    "quality_report": "/app/output/quality_report.md",
    "summary": "/app/output/cleaning_summary.json"
  }
}
```

规则：

- `status` 由实际完成情况决定：全部按要求完成 = `success`；部分完成或有待确认项 = `partial`；
  运行失败或无法产出 = `failed`（写清原因）。
- `change_summary` 的数字直接引用 `cleaning_summary.json`，不要手写。
- `uncertainty` 列脚本的"待人工确认"清单（未知单位、编码不可修复、主键冲突、无法解释的异常）。
- 不要伪造缺失的软件状态或科学数据；部分结果必须标明其边界。
- 可编辑 Office/slide/图产物若生成，需同时给出真实渲染的 PDF/PNG 预览供检查；提交包本身只收文本文件。
- 便捷做法：运行 `clean.py` 时加 `--case-json /input/case.json`，脚本会读取 case.json 的
  `output_contract` 并生成 `result.json` 骨架（契约字段全部就位，能自动对应的值已填）。
  随后逐字段核对语义，未覆盖字段保持 null 并写入 `uncertainty`。

## 预算与约束

- 执行预算：64 次模型请求、900 秒、每响应 16384 token（含推理）。
- 尽早保存诚实的部分产物，逐步改进；失败就保留已产出内容并说明。
- 三个固定案例，每个条件重复三次；平台提供/生成对照，参赛者不提供隐藏测试或白板。
