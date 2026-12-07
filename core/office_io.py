"""办公文档（.xlsx / .docx）安全只读加载与正式报告导出模块。

优先使用 `openpyxl` / `python-docx`；在未安装可选办公依赖的离线环境中，
自动回退至零外部依赖的纯标准库（`zipfile` + `xml.etree.ElementTree`）OOXML 读写实现，
确保 `.xlsx` 读取、`--export-docx` Word 报告导出与防公式注入表格导出在任意环境 100% 可运行。
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as xml_escape
import zipfile

import pandas as pd

from core.schema import AuditVerdict, ClaimSpec, WorkflowState

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_COL_REF_RE = re.compile(r"^([A-Z]+)")

_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def _escape_formula(value: Any) -> Any:
    if isinstance(value, str) and value and value[0] in _FORMULA_PREFIXES:
        return "'" + value
    return value


def _col_letters_to_index(letters: str) -> int:
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _index_to_col_letters(idx: int) -> str:
    n = idx + 1
    chars: List[str] = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


def _coerce_scalar(raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, (int, float, bool)):
        return raw
    text = str(raw).strip()
    if text == "":
        return None
    lower = text.lower()
    if lower in ("nan", "null", "none"):
        return float("nan")
    if lower in ("inf", "+inf", "infinity"):
        return float("inf")
    if lower in ("-inf", "-infinity"):
        return float("-inf")
    try:
        if "." not in text and "e" not in lower:
            return int(text)
        return float(text)
    except ValueError:
        return str(raw)


def _read_xlsx_stdlib(file_path: Path, sheet_name: Optional[str] = None) -> pd.DataFrame:
    """纯标准库只读解析 OOXML `.xlsx` 工作表，不执行任何宏或外部链接。"""
    with zipfile.ZipFile(file_path, "r") as zf:
        names = set(zf.namelist())
        if "xl/workbook.xml" not in names:
            raise ValueError(f"Invalid .xlsx archive (missing xl/workbook.xml): {file_path}")

        # 1. 解析工作表名称与关系 ID
        wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
        sheets_meta: List[Tuple[str, str]] = []
        for sheet_el in wb_root.findall(f".//{{{_MAIN_NS}}}sheet"):
            name = sheet_el.attrib.get("name", "")
            r_id = sheet_el.attrib.get(f"{{{_REL_NS}}}id", "")
            sheets_meta.append((name, r_id))

        if not sheets_meta:
            raise ValueError(f"No worksheets found in workbook: {file_path}")

        if sheet_name is None:
            chosen_name, chosen_rid = sheets_meta[0]
        else:
            matches = [item for item in sheets_meta if item[0] == sheet_name]
            if not matches:
                available = [s[0] for s in sheets_meta]
                raise ValueError(f"Worksheet '{sheet_name}' not found. Available sheets: {available}")
            chosen_name, chosen_rid = matches[0]

        # 2. 解析关系映射找到具体 sheet XML 路径
        target_xml = "xl/worksheets/sheet1.xml"
        if "xl/_rels/workbook.xml.rels" in names:
            rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            for rel_el in rels_root.findall(f"{{{_PKG_REL_NS}}}Relationship"):
                if rel_el.attrib.get("Id") == chosen_rid:
                    rel_target = rel_el.attrib.get("Target", "").lstrip("/")
                    target_xml = rel_target if rel_target.startswith("xl/") else f"xl/{rel_target}"
                    break

        if target_xml not in names:
            raise ValueError(f"Worksheet XML '{target_xml}' missing for sheet '{chosen_name}'")

        # 3. 解析共享字符串表（若存在）
        shared_strings: List[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_root.findall(f"{{{_MAIN_NS}}}si"):
                parts = [t.text or "" for t in si.findall(f".//{{{_MAIN_NS}}}t")]
                shared_strings.append("".join(parts))

        # 4. 解析工作表行与单元格
        ws_root = ET.fromstring(zf.read(target_xml))
        raw_rows: List[List[Any]] = []
        max_col = 0

        for row_el in ws_root.findall(f".//{{{_MAIN_NS}}}sheetData/{{{_MAIN_NS}}}row"):
            row_map: Dict[int, Any] = {}
            seq_idx = 0
            for c_el in row_el.findall(f"{{{_MAIN_NS}}}c"):
                ref = c_el.attrib.get("r", "")
                m = _COL_REF_RE.match(ref)
                col_idx = _col_letters_to_index(m.group(1)) if m else seq_idx
                seq_idx = col_idx + 1
                max_col = max(max_col, col_idx + 1)

                cell_type = c_el.attrib.get("t", "")
                val: Any = None
                if cell_type == "s":
                    v_el = c_el.find(f"{{{_MAIN_NS}}}v")
                    if v_el is not None and v_el.text is not None:
                        s_idx = int(v_el.text)
                        val = shared_strings[s_idx] if 0 <= s_idx < len(shared_strings) else ""
                elif cell_type == "inlineStr":
                    parts = [t.text or "" for t in c_el.findall(f".//{{{_MAIN_NS}}}t")]
                    val = "".join(parts)
                elif cell_type == "b":
                    v_el = c_el.find(f"{{{_MAIN_NS}}}v")
                    val = (v_el.text == "1") if v_el is not None else None
                elif cell_type == "str":
                    v_el = c_el.find(f"{{{_MAIN_NS}}}v")
                    val = v_el.text if v_el is not None else None
                else:
                    v_el = c_el.find(f"{{{_MAIN_NS}}}v")
                    if v_el is not None and v_el.text is not None:
                        val = _coerce_scalar(v_el.text)

                row_map[col_idx] = val

            if row_map:
                raw_rows.append([row_map.get(i) for i in range(max_col)])

    if not raw_rows:
        return pd.DataFrame()

    # 统一行宽
    padded = [r + [None] * (max_col - len(r)) for r in raw_rows]
    headers = [f"Unnamed_{i}" if (h is None or str(h).strip() == "") else str(h) for i, h in enumerate(padded[0])]
    data_rows = padded[1:]
    return pd.DataFrame(data_rows, columns=headers)


def read_xlsx_to_dataframe(file_path: str | Path, sheet_name: Optional[str] = None) -> pd.DataFrame:
    """只读读取 `.xlsx` 文件为 DataFrame（默认读取首个工作表）。"""
    path = Path(file_path)
    try:
        import openpyxl  # noqa: F401

        target_sheet: Any = 0 if sheet_name is None else sheet_name
        return pd.read_excel(path, sheet_name=target_sheet, engine="openpyxl")
    except ImportError:
        return _read_xlsx_stdlib(path, sheet_name=sheet_name)


def write_dataframe_to_xlsx(
    df: pd.DataFrame,
    output_path: str | Path,
    *,
    sheet_name: str = "Sheet1",
    sanitize_formulas: bool = True,
) -> Path:
    """将 DataFrame 写入标准 `.xlsx` 文件，默认对危险公式前缀进行安全转义。"""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    safe_sheet = re.sub(r"[\[\]:*?/\\]", "_", sheet_name)[:31] or "Sheet1"

    headers = [str(_escape_formula(col) if sanitize_formulas else col) for col in df.columns]
    rows: List[List[Any]] = []
    for row_vals in df.itertuples(index=False, name=None):
        processed: List[Any] = []
        for v in row_vals:
            if pd.isna(v):
                processed.append(None)
            elif sanitize_formulas:
                processed.append(_escape_formula(v))
            else:
                processed.append(v)
        rows.append(processed)

    try:
        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = safe_sheet
        ws.append(headers)
        for r in rows:
            ws.append(r)
        wb.save(out)
        return out
    except ImportError:
        pass

    # Pure-stdlib OOXML .xlsx writer
    def _cell_xml(row_num: int, col_idx: int, value: Any) -> str:
        ref = f"{_index_to_col_letters(col_idx)}{row_num}"
        if value is None:
            return ""
        if isinstance(value, bool):
            return f'<c r="{ref}" t="b"><v>{1 if value else 0}</v></c>'
        if isinstance(value, (int, float)) and not pd.isna(value):
            return f'<c r="{ref}"><v>{value}</v></c>'
        escaped = xml_escape(str(value))
        return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escaped}</t></is></c>'

    xml_rows: List[str] = []
    all_rows: List[List[Any]] = [headers] + rows
    for r_idx, r_vals in enumerate(all_rows, start=1):
        cells = "".join(_cell_xml(r_idx, c_idx, val) for c_idx, val in enumerate(r_vals))
        xml_rows.append(f'<row r="{r_idx}">{cells}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<worksheet xmlns="{_MAIN_NS}">'
        f"<sheetData>{''.join(xml_rows)}</sheetData>"
        "</worksheet>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<workbook xmlns="{_MAIN_NS}" xmlns:r="{_REL_NS}">'
        f'<sheets><sheet name="{xml_escape(safe_sheet)}" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    wb_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{_PKG_REL_NS}">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    root_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{_PKG_REL_NS}">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml)
        zf.writestr("_rels/.rels", root_rels_xml)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return out


def _build_docx_tables_and_sections(
    claim_spec: ClaimSpec,
    verdict: AuditVerdict,
    state: WorkflowState,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    admissible = [
        ev for ev in state.evidence.values() if ev.execution_status == "ok" and ev.applicable
    ]
    evidence_rows: List[List[str]] = []
    strata_rows: List[List[str]] = []

    for ev in admissible:
        summary_parts: List[str] = []
        for k, v in ev.result.items():
            if k == "strata":
                continue
            summary_parts.append(f"{k}={v}")
        evidence_rows.append(
            [
                ev.evidence_id,
                ev.tool_id,
                ev.scope_id,
                str(ev.sample_size if ev.sample_size is not None else "-"),
                "; ".join(summary_parts)[:180] or "-",
            ]
        )
        strata = ev.result.get("strata")
        if isinstance(strata, list):
            for st in strata:
                if isinstance(st, dict):
                    strata_rows.append(
                        [
                            ev.evidence_id,
                            str(st.get("stratum", "-")),
                            str(st.get("treated_n", "-")),
                            str(st.get("control_n", "-")),
                            str(st.get("treated_stat", "-")),
                            str(st.get("control_stat", "-")),
                            str(st.get("diff", "-")),
                        ]
                    )

    invariants_rows = [
        ["round", str(state.round), "<= 2"],
        ["judge_calls", str(state.judge_calls), "<= 1"],
        ["duplicate_tool_executions", str(state.duplicate_tool_executions), "== 0"],
        ["invalid_evidence_accepted", str(state.invalid_evidence_accepted), "== 0"],
        ["judge_rule_overrides", str(state.judge_rule_overrides), "== 0"],
        ["tool_calls_after_terminal", str(state.tool_calls_after_terminal), "== 0"],
    ]

    return {
        "title": f"《数证 Audit》正式证据链审计报告 — {claim_spec.claim_id}",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "summary_pairs": [
            ["最终确定性裁决", verdict.status.value.upper()],
            ["待审原始声明", claim_spec.raw_text],
            ["命题类型 / 指标", f"{claim_spec.claim_type.value} / {claim_spec.metric}"],
            ["终止原因", verdict.stop_reason],
            ["6 条不变量核验", "全部通过" if verdict.invariants_passed else "存在违背"],
        ],
        "evidence_rows": evidence_rows,
        "strata_rows": strata_rows,
        "limitations": list(verdict.limitations) or ["无显著统计局限或安全异常。"],
        "revised_claim": verdict.revised_claim,
        "meta_pairs": [
            ["追踪 ID (run_id)", state.run_id],
            ["规则版本", state.rule_version],
            ["模型角色架构", (meta or {}).get("model_roles", "初审 DeepSeek ‖ 反方豆包 + Qwen 降级 + 确定性规则终裁")],
            ["异构多样性降级标记", f"model_diversity_lost={state.model_diversity_lost}"],
            ["剩余预算 (CNY)", f"{state.remaining_budget:.4f}"],
        ],
        "invariants_rows": invariants_rows,
    }


def export_audit_docx(
    claim_spec: ClaimSpec,
    verdict: AuditVerdict,
    state: WorkflowState,
    output_path: str | Path,
    *,
    meta: Optional[Dict[str, Any]] = None,
) -> Path:
    """导出排版清晰的 Word（`.docx`）正式审计报告。"""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    data = _build_docx_tables_and_sections(claim_spec, verdict, state, meta=meta)

    try:
        from docx import Document

        doc = Document()
        doc.add_heading(data["title"], level=0)
        doc.add_paragraph(f"生成时间：{data['generated_at']}")

        doc.add_heading("一、审计结论摘要卡", level=1)
        t_sum = doc.add_table(rows=1, cols=2)
        t_sum.rows[0].cells[0].text = "审计项"
        t_sum.rows[0].cells[1].text = "核验结果"
        for k, v in data["summary_pairs"]:
            row = t_sum.add_row().cells
            row[0].text = str(k)
            row[1].text = str(v)

        doc.add_heading("二、核心证据链与分层统计对比", level=1)
        if data["evidence_rows"]:
            t_ev = doc.add_table(rows=1, cols=5)
            for idx, col in enumerate(["证据 ID", "白名单工具", "作用范围", "样本量", "核心结果摘要"]):
                t_ev.rows[0].cells[idx].text = col
            for r in data["evidence_rows"]:
                row = t_ev.add_row().cells
                for idx, val in enumerate(r):
                    row[idx].text = str(val)
        else:
            doc.add_paragraph("（无有效可采纳证据记录）")

        if data["strata_rows"]:
            doc.add_heading("分层统计对比明细", level=2)
            t_st = doc.add_table(rows=1, cols=7)
            for idx, col in enumerate(["证据 ID", "分层值", "实验组 n", "对照组 n", "实验组统计量", "对照组统计量", "组间差值"]):
                t_st.rows[0].cells[idx].text = col
            for r in data["strata_rows"]:
                row = t_st.add_row().cells
                for idx, val in enumerate(r):
                    row[idx].text = str(val)

        doc.add_heading("三、风险与因果缺口警示", level=1)
        for lim in data["limitations"]:
            doc.add_paragraph(lim, style="List Bullet")
        if data["revised_claim"]:
            doc.add_paragraph(f"建议修正表述：{data['revised_claim']}")

        doc.add_heading("四、运行元信息与 6 条不变量审计", level=1)
        t_meta = doc.add_table(rows=1, cols=2)
        t_meta.rows[0].cells[0].text = "元信息项"
        t_meta.rows[0].cells[1].text = "记录值"
        for k, v in data["meta_pairs"]:
            row = t_meta.add_row().cells
            row[0].text = str(k)
            row[1].text = str(v)

        t_inv = doc.add_table(rows=1, cols=3)
        for idx, col in enumerate(["全局不变量", "当前值", "硬约束"]):
            t_inv.rows[0].cells[idx].text = col
        for r in data["invariants_rows"]:
            row = t_inv.add_row().cells
            for idx, val in enumerate(r):
                row[idx].text = str(val)

        doc.save(out)
        return out
    except ImportError:
        pass

    # Pure-stdlib OOXML .docx writer (opens cleanly in Word / WPS / LibreOffice / Pages)
    w_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

    def _p(text: str, *, bold: bool = False, size_half_pt: int = 21, color: Optional[str] = None) -> str:
        rpr_parts = [f'<w:sz w:val="{size_half_pt}"/><w:szCs w:val="{size_half_pt}"/>']
        if bold:
            rpr_parts.append("<w:b/>")
        if color:
            rpr_parts.append(f'<w:color w:val="{color}"/>')
        rpr = f"<w:rPr>{''.join(rpr_parts)}</w:rPr>"
        return f'<w:p><w:r>{rpr}<w:t xml:space="preserve">{xml_escape(str(text))}</w:t></w:r></w:p>'

    def _tbl(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
        borders = (
            "<w:tblPr>"
            '<w:tblW w:w="9000" w:type="dxa"/>'
            "<w:tblBorders>"
            '<w:top w:val="single" w:sz="4" w:space="0" w:color="BFBFBF"/>'
            '<w:left w:val="single" w:sz="4" w:space="0" w:color="BFBFBF"/>'
            '<w:bottom w:val="single" w:sz="4" w:space="0" w:color="BFBFBF"/>'
            '<w:right w:val="single" w:sz="4" w:space="0" w:color="BFBFBF"/>'
            '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="D9D9D9"/>'
            '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="D9D9D9"/>'
            "</w:tblBorders>"
            "</w:tblPr>"
        )

        def _row_xml(cells: Sequence[str], *, is_header: bool = False) -> str:
            tcs: List[str] = []
            for cell in cells:
                shd = '<w:shd w:val="clear" w:color="auto" w:fill="EEF2F7"/>' if is_header else ""
                tcs.append(f"<w:tc><w:tcPr>{shd}</w:tcPr>{_p(cell, bold=is_header, size_half_pt=19)}</w:tc>")
            return f"<w:tr>{''.join(tcs)}</w:tr>"

        body_rows = [_row_xml(headers, is_header=True)] + [_row_xml(r) for r in rows]
        return f"<w:tbl>{borders}{''.join(body_rows)}</w:tbl>"

    body_blocks: List[str] = [
        _p(data["title"], bold=True, size_half_pt=32, color="1F3864"),
        _p(f"生成时间：{data['generated_at']}", size_half_pt=18, color="595959"),
        _p("一、审计结论摘要卡", bold=True, size_half_pt=26, color="1F3864"),
        _tbl(["审计项", "核验结果"], data["summary_pairs"]),
        _p("二、核心证据链与分层统计对比", bold=True, size_half_pt=26, color="1F3864"),
    ]
    if data["evidence_rows"]:
        body_blocks.append(
            _tbl(["证据 ID", "白名单工具", "作用范围", "样本量", "核心结果摘要"], data["evidence_rows"])
        )
    else:
        body_blocks.append(_p("（无有效可采纳证据记录）"))

    if data["strata_rows"]:
        body_blocks.append(_p("分层统计对比明细", bold=True, size_half_pt=22, color="2F5496"))
        body_blocks.append(
            _tbl(
                ["证据 ID", "分层值", "实验组 n", "对照组 n", "实验组统计量", "对照组统计量", "组间差值"],
                data["strata_rows"],
            )
        )

    body_blocks.append(_p("三、风险与因果缺口警示", bold=True, size_half_pt=26, color="1F3864"))
    for lim in data["limitations"]:
        body_blocks.append(_p(f"• {lim}"))
    if data["revised_claim"]:
        body_blocks.append(_p(f"建议修正表述：{data['revised_claim']}", bold=True))

    body_blocks.extend(
        [
            _p("四、运行元信息与 6 条不变量审计", bold=True, size_half_pt=26, color="1F3864"),
            _tbl(["元信息项", "记录值"], data["meta_pairs"]),
            _p("全局硬不变量核查表", bold=True, size_half_pt=22, color="2F5496"),
            _tbl(["全局不变量", "当前值", "硬约束"], data["invariants_rows"]),
        ]
    )

    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{w_ns}">'
        f"<w:body>{''.join(body_blocks)}<w:sectPr/></w:body>"
        "</w:document>"
    )
    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    root_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{_PKG_REL_NS}">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml)
        zf.writestr("_rels/.rels", root_rels_xml)
        zf.writestr("word/document.xml", document_xml)
    return out
