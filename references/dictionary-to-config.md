# 从数据字典与清洗工单写出 cleaning_config.json

脚本 `scripts/clean.py` 只做确定性的机械清洗；"规则从哪来"由配置回答。配置必须逐条
对应 case 里的数据字典（field dictionary）与清洗工单（cleaning workorder）。

## 读取顺序（不可跳步）

1. 读数据字典：逐字段记录 字段名、含义、类型、单位、允许值/范围、缺失值约定。
2. 读单位与质控规则：每指标的目标单位、物理上下限、数字区域规则（有效位数）。
3. 读清洗工单：列出要求做的动作（修编码、改单位、去重、标记异常、生成报告等）。
4. 读数据表文件头，把字典字段名对到实际列名（可能缩写、带单位后缀、大小写不一）。

## 配置字段说明（模板见 assets/cleaning_config.template.json）

### tables[]
每个数据文件一个对象：

| 键 | 含义 | 备注 |
|-|-|-|
| `path` | 文件路径（相对 config 或绝对） | 必填 |
| `sheet` | xlsx 工作表名；CSV 为 null | 仅 xlsx |
| `delimiter` | `"auto"` 或 `","`/`"\t"`/`";"`/`"\|"` | 建议 auto |
| `encoding_hint` | `"auto"` 或 `"utf-8"`/`"gbk"` 等 | 建议 auto |
| `header_row` | 表头所在行（0-based） | 默认 0 |
| `primary_key` | 行身份/主键字段名列表 | 用于去重与追溯 |
| `drop_columns` | 要丢弃的原列名列表 | 可空 |

### columns[]
每个需要处理的列一个对象：

| 键 | 含义 |
|-|-|
| `raw` | 文件中的原始列名（与文件头逐字匹配，可含单位/缩写） |
| `field` | 规范字段名（下游统计用） |
| `type` | `numeric`/`integer`/`string`/`categorical`/`date`/`datetime` |
| `unit` | `{from,to,factor,offset,precision}`；单位未知则**整个省略** |
| `missing_sentinels` | 额外缺失占位符（脚本已内置常见占位符） |
| `missing_mapping` | 特定占位符 → 缺失语义，如 `{"-999":"below_detection_limit"}` |
| `qc` | `{min,max,warn_min,warn_max,allowed}`；硬边界=非法，warn=可疑 |
| `note` | 该列规则依据/来源（引用字典条目或工单编号） |

### dedup
| 键 | 含义 |
|-|-|
| `mode` | `exact`/`fuzzy`/`off` |
| `keys` | 去重主键（用真实主键，如 sample_id + 时间戳） |
| `fuzzy_fields` | 做近似匹配的字段（大小写/空格/单位写法差异） |
| `fuzzy_threshold` | 相似度阈值，默认 0.9 |
| `keep` | `first`/`most_complete`（保留非空字段最多的一条） |

**合并前必须核对条件/来源上下文**：不同实验、不同物质、不同时间点不得仅因键相似就合并。

## 硬规则

- 字典没给的换算因子：查 `assets/unit_conversions.json`；查不到就 `unit` 留空并列入
  `unresolved`，**禁止猜**。
- 字典说"缺失"的占位符才进 missing_sentinels；字典说"0 是真值"就**不得**把 0 当缺失。
- 缺失/非法值只标记不填补（脚本已强制，配置里不要写任何"填充值"字段）。
- `note` 写清每条规则的来源，保证"规则编号 → 字典/工单 → 输入行"可追溯。
