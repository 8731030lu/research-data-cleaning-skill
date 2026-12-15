#!/usr/bin/env python3
"""Deterministic research-data cleaning pipeline.

Reads a JSON cleaning configuration produced from the case's data dictionary and
cleaning workorder, then applies a reproducible pipeline:

  decode + mojibake repair -> delimiter sniff -> parse ->
  column mapping -> value normalization -> missing classification ->
  type coercion -> unit conversion -> QC flags -> deduplication ->
  cleaned table + row-level change log + field-level quality report + summary.

Only the standard library and NumPy are required. pandas is used solely for
reading .xlsx files and is optional. The script never modifies its inputs and
produces deterministic outputs for a fixed config and fixed input bytes.
"""
from __future__ import annotations

import argparse
import csv
import difflib
import hashlib
import io
import json
import os
import re
import sys
import warnings
from collections import Counter, OrderedDict
from datetime import datetime, timezone
from pathlib import Path

try:
    import numpy as np  # noqa: F401  (available for future stats; not required)
except Exception:  # pragma: no cover
    np = None

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager as _fm
except Exception:  # pragma: no cover
    plt = None
    _fm = None


# --------------------------------------------------------------------------- #
# Text / encoding helpers
# --------------------------------------------------------------------------- #

MOJIBAKE_MARKERS = "\ufffd\u00c3\u00c2\u00e2\u20ac\u009d\u009c\u0081\u008d\u008f"


def _ext_latin1_count(s: str) -> int:
    return sum(1 for c in s if "\u00a0" <= c <= "\u00ff")


def _max_ext_run(s: str) -> int:
    best = cur = 0
    for c in s:
        if "\u00a0" <= c <= "\u00ff":
            cur += 1
            best = max(best, cur)
        else:
            cur = 0
    return best


def normalize_text(s: str) -> str:
    if s is None:
        return ""
    s = s.replace("\ufeff", "").replace("\u00a0", " ").replace("\u3000", " ")
    table = str.maketrans(
        "０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ"
        "ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ（），．：；％±－＋",
        "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        "abcdefghijklmnopqrstuvwxyz(),.:;%±-+",
    )
    return s.translate(table)


def normalize_key_value(s) -> str:
    """Normalize a dedup-key value: fullwidth, strip, lowercase, collapse spaces."""
    s = normalize_text(str(s)).strip().lower()
    s = re.sub(r"\s+", " ", s)
    s = s.replace("µ", "u").replace("μ", "u")
    return s


def repair_mojibake(s: str) -> str:
    """Repair common mojibake for a single string cell (no-op when clean).

    Two corruption families are handled separately to avoid the classic
    "Âµ" -> wrong-CJK ambiguity:

    - UTF-8 bytes read as latin-1/cp1252: signalled by marker chars such as
      Â (U+00C2), Ã (U+00C3), â (U+00E2), € (U+20AC). Repair targets UTF-8.
    - CJK bytes read as latin-1: signalled by a long run of extended Latin-1
      characters (two bytes per CJK character). Repair targets GB18030/GBK/Big5.
    """
    if not s:
        return s
    has_marker = any(c in s for c in MOJIBAKE_MARKERS)
    has_repl = "\ufffd" in s
    if has_marker or has_repl:
        for enc in ("latin-1", "cp1252"):
            for dec in ("utf-8", "gb18030"):
                try:
                    cand = s.encode(enc, errors="strict").decode(dec, errors="strict")
                except Exception:
                    continue
                if "\ufffd" not in cand:
                    return cand
        return s
    if _max_ext_run(s) >= 4:
        for enc in ("latin-1", "cp1252"):
            for dec in ("gb18030", "gbk", "big5"):
                try:
                    cand = s.encode(enc, errors="strict").decode(dec, errors="strict")
                except Exception:
                    continue
                if "\ufffd" not in cand:
                    return cand
    return s


def decode_bytes(data: bytes) -> str:
    for codec in ("utf-8-sig", "utf-8"):
        try:
            return data.decode(codec)
        except UnicodeDecodeError:
            continue
    for codec in ("gb18030", "gbk", "big5", "cp1252", "latin-1"):
        try:
            return data.decode(codec)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")


def read_text_file(path: str, encoding_hint: str | None = None) -> str:
    data = Path(path).read_bytes()
    if encoding_hint and encoding_hint != "auto":
        try:
            return data.decode(encoding_hint)
        except UnicodeDecodeError:
            pass
    return decode_bytes(data)


def sniff_delimiter(text: str) -> str:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ","
    sample = lines[: min(60, len(lines))]
    best, best_score = ",", (-1, -1)
    for d in (",", "\t", ";", "|"):
        counts = [len(next(csv.reader([ln], delimiter=d))) for ln in sample]
        if not counts:
            continue
        most = Counter(counts).most_common(1)[0][1]
        score = (most / len(counts), -abs(len(set(counts))))
        if score > best_score:
            best, best_score = d, score
    return best


def read_table(path: str, delimiter: str = "auto", encoding_hint: str | None = None,
               sheet: str | None = None) -> tuple[list[list[str]], str]:
    lower = path.lower()
    if lower.endswith((".xlsx", ".xlsm", ".xls")):
        try:
            import pandas as pd
        except Exception as exc:  # pragma: no cover
            raise RuntimeError(f"xlsx input requires pandas, which is not installed: {exc}")
        df = pd.read_excel(path, sheet_name=sheet or 0, header=None, dtype=str)
        rows = [[("" if pd.isna(v) else str(v)) for v in row] for row in df.values.tolist()]
        return rows, "xlsx"
    text = read_text_file(path, encoding_hint)
    delim = sniff_delimiter(text) if delimiter == "auto" else delimiter
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    return [row for row in reader], delim


# --------------------------------------------------------------------------- #
# Value parsing
# --------------------------------------------------------------------------- #

NUM_CORE = r"[+-]?(?:\d[\d\s]*\.?\d*|\.\d+)(?:[eE][+-]?\d+)?"


def parse_decimal(numstr: str):
    t = numstr.strip().replace(" ", "").replace("\u00a0", "")
    if not t:
        return None
    sign = 1
    if t[0] in "+-":
        sign = -1 if t[0] == "-" else 1
        t = t[1:]
    if not t:
        return None
    if "e" in t.lower():
        mant, exp = re.split("[eE]", t, 1)
        try:
            base = parse_decimal(mant)
            return None if base is None else sign * base * (10 ** int(exp))
        except Exception:
            return None
    if "," in t and "." in t:
        di, li = t.rfind("."), t.rfind(",")
        if di > li:
            t = t.replace(",", "")
        else:
            t = t.replace(".", "").replace(",", ".")
    elif "," in t:
        parts = t.split(",")
        if len(parts) > 1 and all(len(p) == 3 for p in parts[1:]) and len(parts[0]) <= 3:
            t = t.replace(",", "")
        else:
            t = t.replace(",", ".")
    try:
        return sign * float(t)
    except Exception:
        return None


def parse_number_token(s: str):
    s = normalize_text(s).strip().strip("()[]{}'\"")
    if not s:
        return None
    if "±" in s:
        return {"kind": "uncertainty", "raw": s}
    rel = "="
    m = re.match(r"^\s*([<>≤≥≈])\s*(.*)$", s)
    if m:
        rel = m.group(1)
        s = m.group(2).strip()
    pct = s.endswith("%")
    if pct:
        s = s[:-1].strip()
    # range: A sep B where both sides parse as decimals (e.g. "10-20", "0.5 – 1.5")
    for sep in ("–", "—", "~", "-"):
        if sep in s:
            lo_s, hi_s = s.split(sep, 1)
            lo = parse_decimal(lo_s)
            hi = parse_decimal(hi_s)
            if lo is not None and hi is not None:
                return {"kind": "range", "lo": lo, "hi": hi, "raw": s}
    # The leading numeric token may contain commas/dots whose meaning (thousands vs
    # decimal separator) is resolved later by parse_decimal.
    m = re.match(r"^([+-]?[0-9][0-9\s,\.]*(?:[eE][+-]?[0-9]+)?)\s*(.*)$", s)
    if not m:
        return None
    value = parse_decimal(m.group(1))
    if value is None:
        return None
    unit = m.group(2).strip()
    if pct:
        value = value / 100.0
        unit = unit or "%"
    return {"kind": "number", "value": value, "relation": rel, "unit": unit, "raw": s}


def parse_date(s: str):
    s = normalize_text(s).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d", "%d/%m/%Y", "%m/%d/%Y",
                "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except Exception:
            continue
    return None


# --------------------------------------------------------------------------- #
# Config loading
# --------------------------------------------------------------------------- #

def load_config(path: str) -> dict:
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def resolve_path(config_path: str, p: str) -> str:
    p = os.path.expandvars(os.path.expanduser(p))
    if os.path.isabs(p):
        return p
    return os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(config_path)), p))


# --------------------------------------------------------------------------- #
# Core pipeline
# --------------------------------------------------------------------------- #

DEFAULT_SENTINELS = {"", "-999", "-9999", "-99999", "999", "9999", "na", "n/a", "null",
                     "none", "nan", ".", "-", "--", "missing", "缺失", "未检测", "无"}


def classify_missing(raw: str, col_cfg: dict) -> str | None:
    key = raw.strip().lower()
    mapping = col_cfg.get("missing_mapping", {})
    for k, v in mapping.items():
        if str(k).lower() == key:
            return v
    sentinels = set(DEFAULT_SENTINELS) | {str(x).lower() for x in col_cfg.get("missing_sentinels", [])}
    if key in sentinels:
        return col_cfg.get("default_missing_type", "missing")
    return None


def coerce_cell(raw: str, col_cfg: dict):
    """Return (value, status, note)."""
    s = normalize_text(repair_mojibake(raw)).strip()
    col_type = col_cfg.get("type", "string")
    missing = classify_missing(s, col_cfg)
    if missing is not None:
        return "", "missing", missing
    if col_type in ("numeric", "integer", "number"):
        tok = parse_number_token(s)
        if tok is None:
            return s, "invalid_type", f"non-numeric value {s!r}"
        if tok["kind"] == "range":
            return s, "flagged", "range value kept as string"
        if tok["kind"] == "uncertainty":
            return s, "flagged", "value with uncertainty (±) kept as string"
        if tok["relation"] in ("<", "≤", ">"):
            return s, "flagged", f"censored ({tok['relation']}) kept as string"
        v = tok["value"]
        if col_type == "integer" and float(v).is_integer():
            v = int(v)
        return v, "ok", ""
    if col_type in ("date", "datetime"):
        d = parse_date(s)
        if d is None:
            return s, "invalid_type", f"unparseable date {s!r}"
        return d, "ok", ""
    return s, "ok", ""


def round_to(value, precision):
    if precision is None:
        return value
    if isinstance(precision, int):
        return round(value, precision)
    return value


def convert_value(value, col_cfg: dict):
    unit = col_cfg.get("unit")
    if not unit:
        return value, None
    factor = unit.get("factor", 1.0)
    offset = unit.get("offset", 0.0)
    precision = unit.get("precision")
    try:
        out = value * float(factor) + float(offset)
    except Exception:
        return value, None
    out = round_to(out, precision)
    formula = f"({value}) × {factor}"
    if offset:
        formula += f" + {offset}"
    if unit.get("from") and unit.get("to"):
        formula = f"{unit['from']} → {unit['to']}: {formula}"
    return out, formula


def qc_value(value, col_cfg: dict):
    flags = []
    qc = col_cfg.get("qc") or {}
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "min" in qc and value < qc["min"]:
            flags.append(f"invalid: below {qc['min']}")
        if "max" in qc and value > qc["max"]:
            flags.append(f"invalid: above {qc['max']}")
        if "warn_min" in qc and value < qc["warn_min"]:
            flags.append(f"suspect: below {qc['warn_min']}")
        if "warn_max" in qc and value > qc["warn_max"]:
            flags.append(f"suspect: above {qc['warn_max']}")
    if "allowed" in qc and value not in qc["allowed"] and value != "":
        flags.append("invalid: not in allowed set")
    return flags


def _data_fields(row: dict) -> list:
    return [k for k in row.keys() if not k.startswith("_")]


def _completeness(row: dict) -> int:
    return sum(1 for k in _data_fields(row) if row.get(k) not in ("", None))


# --------------------------------------------------------------------------- #
# Report writer
# --------------------------------------------------------------------------- #

def esc_md(s):
    return str(s).replace("|", "\\|").replace("\n", " ")


def build_report(case_id, tables_summary, field_rows, dup_groups, unresolved, out_paths, inputs_meta, started):
    total_input = sum(t["input_rows"] for t in tables_summary)
    total_kept = sum(t["kept"] for t in tables_summary)
    total_missing = sum(t["missing"] for t in tables_summary)
    total_anom = sum(t["anomalies"] for t in tables_summary)
    total_conv = sum(t["conversions"] for t in tables_summary)
    total_dup = sum(len(g["removed"]) for g in dup_groups)
    lines = [
        "# 数据质量报告", "",
        f"- case_id: `{case_id}`",
        f"- 生成时间: {started.isoformat()}",
    ]
    for inp in inputs_meta:
        lines.append(f"- 输入: `{inp['path']}` sha256=`{inp['sha256']}`")
    lines += ["", "## 总览", "",
              "| 指标 | 值 |", "|-|-|",
              f"| 输入总行数 | {total_input} |",
              f"| 保留行数 | {total_kept} |",
              f"| 缺失单元格数 | {total_missing} |",
              f"| 异常/非法标记数 | {total_anom} |",
              f"| 单位换算数 | {total_conv} |",
              f"| 重复组数 | {len(dup_groups)}（重复行 {total_dup} 条） |",
              "", "## 字段级问题清单", "",
              "| 字段 | 原列 | 类型 | 单位 | 缺失数 | 缺失率 | 缺失类型 | 异常数 | 换算数 | 备注 |",
              "|-|-|-|-|-|-|-|-|-|-|"]
    for fr in field_rows:
        lines.append(
            f"| {esc_md(fr['field'])} | {esc_md(fr['raw'])} | {fr['type']} | "
            f"{esc_md(fr['unit'])} | {fr['missing']} | {fr['missing_rate']} | "
            f"{esc_md(fr['missing_types'])} | {fr['anomalies']} | {fr['conversions']} | {esc_md(fr['note'])} |"
        )
    lines.append("")
    if dup_groups:
        lines += ["## 重复组", ""]
        for gi, g in enumerate(dup_groups, 1):
            lines.append(f"- 组 {gi}: 保留行 `{g['kept']}`，重复行 `{', '.join(str(x) for x in g['removed'])}`"
                         f"（依据: {g['basis']}）")
        lines.append("")
    lines += ["## 待人工确认", ""]
    if unresolved:
        lines += [f"- {esc_md(u)}" for u in unresolved]
    else:
        lines.append("- （无）")
    lines += ["", "## 产物", ""]
    for name, p in out_paths.items():
        lines.append(f"- {name}: `{p}`")
    lines += ["", "> 本报告所有数字均由 clean.py 从结果表计算生成，未人工填写。"]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Per-table processing
# --------------------------------------------------------------------------- #

def process_table(table_cfg, columns_cfg, dedup_cfg, case_id, change_rows, unresolved):
    path = resolve_path(table_cfg["_config_path"], table_cfg["path"])
    rows_raw, delim = read_table(
        path, table_cfg.get("delimiter", "auto"),
        table_cfg.get("encoding_hint", "auto"), table_cfg.get("sheet"),
    )
    header_row = table_cfg.get("header_row", 0)
    if header_row is not None and rows_raw:
        header = [normalize_text(h).strip() for h in rows_raw[header_row]]
        data_rows = rows_raw[header_row + 1:]
    else:
        header = [f"col{i}" for i in range(max(len(r) for r in rows_raw) or 1)]
        data_rows = rows_raw

    col_map = {}
    for cc in columns_cfg:
        raw = normalize_text(cc.get("raw", "")).strip()
        if raw not in header:
            unresolved.append(f"列未找到: raw={cc.get('raw')!r}（文件 {table_cfg['path']}）")
        col_map[raw] = cc

    drop = {normalize_text(c).strip() for c in table_cfg.get("drop_columns", [])}
    keep_idx = [i for i, h in enumerate(header) if h not in drop]
    fields = [col_map.get(header[i], {}).get("field") or header[i] for i in keep_idx]

    out_rows = []

    for ridx, raw_row in enumerate(data_rows, start=header_row + 2):
        if all((raw_row[i] if i < len(raw_row) else "").strip() == "" for i in keep_idx):
            continue
        cell = {header[i]: (raw_row[i] if i < len(raw_row) else "") for i in keep_idx}
        cleaned = {}
        problems = []
        notes = []
        missing_fields = []
        for i in keep_idx:
            h = header[i]
            f = fields[keep_idx.index(i)]
            cc = col_map.get(h)
            raw = cell[h]
            if cc is None:
                cleaned[f] = raw
                continue
            val, status, note = coerce_cell(raw, cc)
            if status == "missing":
                missing_fields.append(f)
                change_rows.append(dict(rule_id=f"R001-{f}", table=table_cfg["path"], src_row=ridx,
                                        field=f, original=raw, new="", action="mark_missing",
                                        reason=note, formula=""))
                cleaned[f] = ""
                continue
            if status == "invalid_type":
                problems.append(f"{h}: {note}")
                change_rows.append(dict(rule_id=f"R010-{f}", table=table_cfg["path"], src_row=ridx,
                                        field=f, original=raw, new=val, action="flag_invalid_type",
                                        reason=note, formula=""))
            elif status == "flagged":
                problems.append(f"{h}: {note}")
                change_rows.append(dict(rule_id=f"R005-{f}", table=table_cfg["path"], src_row=ridx,
                                        field=f, original=raw, new=val, action="flag",
                                        reason=note, formula=""))
            # unit conversion: record even when the numeric value is unchanged (unit changes)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and cc.get("unit"):
                conv, formula = convert_value(val, cc)
                if formula is not None:
                    change_rows.append(dict(rule_id=f"R020-{f}", table=table_cfg["path"], src_row=ridx,
                                            field=f, original=raw, new=conv, action="convert_unit",
                                            reason="单位换算", formula=formula))
                    val = conv
                    notes.append(f"{h}: converted ({formula})")
            qflags = qc_value(val, cc)
            if qflags:
                problems.extend(f"{h}: {q}" for q in qflags)
                change_rows.append(dict(rule_id=f"R030-{f}", table=table_cfg["path"], src_row=ridx,
                                        field=f, original=raw, new=val, action="flag_qc",
                                        reason="; ".join(qflags), formula=""))
            cleaned[f] = val
        if missing_fields:
            notes.append("missing: " + ", ".join(missing_fields))
        cleaned["_src_row"] = ridx
        status_parts = []
        if problems:
            status_parts.append("flagged")
        if missing_fields:
            status_parts.append("missing")
        cleaned["_row_status"] = "+".join(status_parts) if status_parts else "ok"
        cleaned["_notes"] = "; ".join(problems + notes)
        out_rows.append(cleaned)

    # ---- Deduplication ----
    keys = dedup_cfg.get("keys") or table_cfg.get("primary_key") or []
    mode = dedup_cfg.get("mode", "off")
    dup_groups = []
    kept_rows = out_rows
    if keys and mode != "off":
        def group_key(row):
            vals = []
            for k in keys:
                v = str(row.get(k, "") or "")
                vals.append(normalize_key_value(v) if mode == "fuzzy" else v.strip())
            return tuple(vals)

        groups = OrderedDict()
        for row in out_rows:
            groups.setdefault(group_key(row), []).append(row)

        # fuzzy: merge groups whose normalized keys are similar (typos), bounded cost
        if mode == "fuzzy" and len(groups) > 1 and len(groups) <= 500:
            merged_into = {}
            gkeys = list(groups.keys())
            for a in range(len(gkeys)):
                for b in range(a + 1, len(gkeys)):
                    ka, kb = gkeys[a], gkeys[b]
                    if kb in merged_into or ka in merged_into:
                        continue
                    joined_a = " | ".join(ka)
                    joined_b = " | ".join(kb)
                    if joined_a == joined_b or difflib.SequenceMatcher(None, joined_a, joined_b).ratio() >= dedup_cfg.get("fuzzy_threshold", 0.9):
                        groups[ka].extend(groups[kb])
                        merged_into[kb] = ka
            for old, new in merged_into.items():
                if old in groups:
                    del groups[old]

        kept_rows = []
        keep_policy = dedup_cfg.get("keep", "first")
        for gk in groups:
            members = groups[gk]
            if len(members) == 1:
                kept_rows.append(members[0])
                continue
            # choose keep row by data-field completeness, tie -> fewer flags, tie -> first
            def rank(r):
                return (_completeness(r), -len(r.get("_notes", "") or ""))
            keep = max(members, key=rank)
            kept_rows.append(keep)
            removed = [r for r in members if r is not keep]
            dup_groups.append(dict(kept=keep["_src_row"], removed=[r["_src_row"] for r in removed],
                                   basis=f"keys={keys} mode={mode}"))
            for r in removed:
                change_rows.append(dict(rule_id="R040-dedup", table=table_cfg["path"], src_row=r["_src_row"],
                                        field=",".join(keys), original="", new="", action="dedup_remove",
                                        reason=f"重复于行 {keep['_src_row']}", formula=f"keys={keys}"))
            # conflict detection: compare only meaningful fields (numeric by default,
            # or fields listed in dedup.conflict_fields)
            comparable = set(dedup_cfg.get("conflict_fields", []))
            comparable |= {cc.get("field") for cc in columns_cfg
                           if cc.get("type") in ("numeric", "integer", "number", "date", "datetime")}
            for f in _data_fields(keep):
                if f in keys or f not in comparable:
                    continue
                others = [r.get(f) for r in members if r.get(f) not in ("", None)]
                if len(others) >= 2 and _conflict(others):
                    unresolved.append(f"主键冲突: {table_cfg['path']} 键={gk} 字段={f} 值={sorted({str(x) for x in others})}")
                    change_rows.append(dict(rule_id="R045-conflict", table=table_cfg["path"], src_row=keep["_src_row"],
                                            field=f, original=";".join(str(x) for x in others), new=keep.get(f, ""),
                                            action="flag_conflict", reason="同键记录字段值不一致，保留一条并标记", formula=""))

    return dict(
        rows=len(kept_rows), input_rows=len(data_rows), kept=len(kept_rows),
        kept_rows=kept_rows, fields=fields,
        dup_groups=dup_groups, delimiter=delim, table=table_cfg["path"],
    )


def _conflict(vals) -> bool:
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
        lo, hi = min(vals), max(vals)
        if abs(hi) < 1e-12:
            return lo != hi
        return (hi - lo) / max(abs(hi), abs(lo)) > 0.05
    norm = {normalize_key_value(v) for v in vals}
    return len(norm) > 1


# --------------------------------------------------------------------------- #
# Charts
# --------------------------------------------------------------------------- #

def _cjk_font():
    if _fm is None:
        return None
    try:
        for f in _fm.fontManager.ttflist:
            if any(tok in f.name for tok in ("Noto Sans CJK", "Source Han", "SimHei", "Microsoft YaHei",
                                             "SimSun", "WenQuanYi", "PingFang", "Hiragino")):
                return f.name
    except Exception:
        pass
    return None


def make_charts(charts, kept_rows, out_dir, unresolved):
    if plt is None:
        unresolved.append("matplotlib 不可用，跳过图表生成")
        return {}
    out_paths = {}
    cjk = _cjk_font()
    for ci, chart in enumerate(charts, 1):
        try:
            field = chart.get("field")
            values = [r.get(field) for r in kept_rows if isinstance(r.get(field), (int, float))]
            fig, ax = plt.subplots()
            kind = chart.get("kind", "histogram")
            if kind == "histogram" and values:
                ax.hist(values, bins=chart.get("bins", 20))
            elif kind == "bar" and values:
                ax.bar(range(len(values)), values)
            elif kind == "scatter" and values:
                ax.scatter(range(len(values)), values)
            title = chart.get("title", field or f"fig{ci}")
            if cjk:
                title = title
            ax.set_title(title)
            if field:
                ax.set_xlabel(field)
            out_file = out_dir / chart.get("output", f"fig{ci}.png")
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                fig.tight_layout()
                fig.savefig(out_file, dpi=150)
            plt.close(fig)
            out_paths[f"图{ci}"] = str(out_file)
        except Exception as exc:
            unresolved.append(f"图表 {ci} 生成失败: {exc}")
    return out_paths


# --------------------------------------------------------------------------- #
# result.json helpers
# --------------------------------------------------------------------------- #

def extract_contract_fields(case: dict) -> list:
    oc = case.get("output_contract")
    if isinstance(oc, dict):
        return list(oc.keys())
    if isinstance(oc, list):
        fields = []
        for item in oc:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict):
                fields.append(item.get("name") or item.get("key")
                              or item.get("field") or item.get("id") or str(item))
        return fields
    return []


def guess_contract_value(field_name: str, summary: dict, out_paths: dict):
    key = str(field_name).lower()
    if key in ("case_id", "caseid"):
        return summary.get("case_id")
    if "status" in key or "state" in key:
        return summary.get("status")
    if "clean" in key or "table" in key or "data" in key:
        for name, p in out_paths.items():
            if "清洗表" in name:
                return p
    if "change" in key or "log" in key:
        for name, p in out_paths.items():
            if "变更记录" in name:
                return p
    if "report" in key or "quality" in key:
        for name, p in out_paths.items():
            if "质量报告" in name:
                return p
    if "duplicate" in key or "dedup" in key:
        for name, p in out_paths.items():
            if "重复组" in name:
                return p
    if "summary" in key:
        for name, p in out_paths.items():
            if "结构化摘要" in name:
                return p
    if "uncertain" in key:
        return summary.get("unresolved", [])
    return None


def build_result_json(case: dict, contract_fields: list, summary: dict, out_paths: dict):
    result = {}
    case_id = case.get("case_id") or summary.get("case_id")
    for f in contract_fields:
        if not isinstance(f, str):
            f = str(f)
        result[f] = guess_contract_value(f, summary, out_paths)
    result["case_id"] = case_id
    result["status"] = summary.get("status")
    result["sources"] = {"case": "/input/case.json",
                         "inputs": summary.get("inputs", [])}
    result["uncertainty"] = summary.get("unresolved", [])
    result["change_summary"] = {
        "rows_in": sum(t.get("input_rows", 0) for t in summary.get("tables", [])),
        "rows_kept": sum(t.get("kept", 0) for t in summary.get("tables", [])),
        "missing_cells": sum(t.get("missing", 0) for t in summary.get("tables", [])),
        "anomaly_flags": sum(t.get("anomalies", 0) for t in summary.get("tables", [])),
        "conversions": sum(t.get("conversions", 0) for t in summary.get("tables", [])),
        "duplicate_groups": summary.get("duplicate_groups", 0),
    }
    result["artifacts"] = out_paths
    result["_auto_generated"] = (
        "由 clean.py 生成骨架；请核对 output_contract 字段的值是否符合案例要求，"
        "未覆盖的字段保持 null 并在 uncertainty 中说明。")
    return result


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def main(argv=None):
    ap = argparse.ArgumentParser(description="Deterministic research-data cleaning pipeline.")
    ap.add_argument("--config", required=True, help="JSON cleaning configuration")
    ap.add_argument("--work", required=True, help="working directory")
    ap.add_argument("--out", required=True, help="output directory")
    ap.add_argument("--case-json", default=None,
                    help="optional /input/case.json; generates result.json with its output_contract fields")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    cfg_path = os.path.abspath(args.config)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    case = None
    if args.case_json and os.path.exists(args.case_json):
        with open(args.case_json, "r", encoding="utf-8-sig") as f:
            case = json.load(f)
    case_id = (case or {}).get("case_id") or cfg.get("case_id", "unknown")

    tables_cfg = cfg.get("tables", [])
    columns_cfg = cfg.get("columns", [])
    dedup_cfg = cfg.get("dedup", {})
    for t in tables_cfg:
        t["_config_path"] = cfg_path

    change_rows = []
    unresolved = []
    tables_summary = []
    all_dup_groups = []
    all_kept = []
    inputs_meta = []
    started = datetime.now(timezone.utc)

    for tc in tables_cfg:
        path = resolve_path(cfg_path, tc["path"])
        data = Path(path).read_bytes()
        inputs_meta.append({"path": tc["path"], "sha256": hashlib.sha256(data).hexdigest()})
        summ = process_table(tc, columns_cfg, dedup_cfg, case_id, change_rows, unresolved)
        tables_summary.append(summ)
        all_dup_groups.extend(summ["dup_groups"])
        all_kept.append(summ)

    # ---- write cleaned tables ----
    out_paths = {}
    for idx, summ in enumerate(all_kept):
        base = os.path.basename(summ["table"])
        out_name = cfg.get("outputs", {}).get("cleaned_table", "cleaned_data.csv")
        if len(all_kept) > 1:
            out_name = f"{os.path.splitext(base)[0]}_cleaned.csv"
        out_path = out_dir / out_name
        columns = summ["fields"] + ["_src_row", "_row_status", "_notes"]
        with open(out_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            for r in summ["kept_rows"]:
                writer.writerow(r)
        out_paths[f"清洗表#{idx+1}"] = str(out_path)

    # ---- change log ----
    clog_path = out_dir / cfg.get("outputs", {}).get("change_log", "change_log.csv")
    with open(clog_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=["rule_id", "table", "src_row", "field", "original", "new",
                                               "action", "reason", "formula"])
        writer.writeheader()
        for r in change_rows:
            writer.writerow(r)
    out_paths["变更记录"] = str(clog_path)

    # ---- duplicates file ----
    if all_dup_groups:
        dpath = out_dir / cfg.get("outputs", {}).get("duplicates", "duplicates.csv")
        with open(dpath, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["group_id", "kept_src_row", "removed_src_row", "basis"])
            for gi, g in enumerate(all_dup_groups, 1):
                for r in g["removed"]:
                    w.writerow([gi, g["kept"], r, g["basis"]])
        out_paths["重复组"] = str(dpath)

    # ---- field-level stats from the kept rows (single source of truth) ----
    kept_src_by_table = {}
    for summ in all_kept:
        kept_src_by_table[summ["table"]] = {r["_src_row"] for r in summ["kept_rows"]}

    # authoritative per-table stats from change_rows on kept rows only
    for summ in tables_summary:
        kept_src = kept_src_by_table.get(summ["table"], set())
        chs = [r for r in change_rows if r["table"] == summ["table"] and r["src_row"] in kept_src]
        summ["missing"] = sum(1 for r in chs if r["action"] == "mark_missing")
        summ["anomalies"] = sum(1 for r in chs if r["action"] in ("flag_qc", "flag", "flag_invalid_type"))
        summ["conversions"] = sum(1 for r in chs if r["action"] == "convert_unit")
        summ["missing_types"] = dict(Counter(r["reason"] for r in chs if r["action"] == "mark_missing"))

    field_rows = []
    for cc in columns_cfg:
        f = cc.get("field")
        if not f:
            continue
        chs = [r for r in change_rows if r.get("field") == f and r.get("src_row") in kept_src_by_table.get(r.get("table"), set())]
        missing = [r for r in chs if r["action"] == "mark_missing"]
        anom = [r for r in chs if r["action"] in ("flag_qc", "flag", "flag_invalid_type")]
        conv = [r for r in chs if r["action"] == "convert_unit"]
        unit = cc.get("unit")
        unit_str = f"{unit.get('from','')}→{unit.get('to','')}" if unit else ""
        n_rows = sum(len(s["kept_rows"]) for s in all_kept) or 1
        field_rows.append(dict(
            field=f, raw=cc.get("raw", ""), type=cc.get("type", "string"), unit=unit_str,
            missing=len(missing),
            missing_rate=f"{len(missing)/n_rows:.1%}",
            missing_types=", ".join(f"{k}:{v}" for k, v in Counter(r["reason"] for r in missing).items()),
            anomalies=len(anom), conversions=len(conv), note=cc.get("note", ""),
        ))

    # ---- charts ----
    if cfg.get("charts"):
        merged_kept = [r for s in all_kept for r in s["kept_rows"]]
        out_paths.update(make_charts(cfg["charts"], merged_kept, out_dir, unresolved))

    # ---- quality report ----
    report = build_report(case_id, tables_summary, field_rows, all_dup_groups, unresolved,
                          out_paths, inputs_meta, started)
    rpath = out_dir / cfg.get("outputs", {}).get("quality_report", "quality_report.md")
    rpath.write_text(report, encoding="utf-8")
    out_paths["质量报告"] = str(rpath)

    # ---- summary JSON ----
    status = "failed" if (not all_kept or any(s["kept"] == 0 for s in all_kept)) else ("partial" if unresolved else "success")
    summary = {
        "case_id": case_id,
        "generated_at": started.isoformat(),
        "status": status,
        "inputs": inputs_meta,
        "tables": [{k: v for k, v in t.items() if k not in ("kept_rows", "fields", "dup_groups", "table")}
                   for t in tables_summary],
        "duplicate_groups": len(all_dup_groups),
        "unresolved": unresolved,
        "outputs": out_paths,
        "change_count": len(change_rows),
    }
    spath = out_dir / cfg.get("outputs", {}).get("summary", "cleaning_summary.json")
    spath.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    out_paths["结构化摘要"] = str(spath)

    # ---- result.json skeleton from the case's output_contract ----
    if case is not None:
        contract_fields = extract_contract_fields(case)
        result = build_result_json(case, contract_fields, summary, out_paths)
        rjpath = out_dir / "result.json"
        rjpath.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        out_paths["result.json"] = str(rjpath)

    print(json.dumps({"status": status, "outputs": out_paths,
                      "change_count": len(change_rows),
                      "duplicate_groups": len(all_dup_groups),
                      "unresolved": unresolved}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
