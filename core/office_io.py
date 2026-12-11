"""办公文档（.xlsx / .docx）安全只读加载与正式报告导出模块。

优先使用 `openpyxl` / `python-docx`；在未安装可选办公依赖的离线环境中，
自动回退至零外部依赖的纯标准库（`zipfile` + `xml.etree.ElementTree`）OOXML 读写实现，
确保 `.xlsx` 读取、`--export-docx` Word 报告导出与防公式注入表格导出在任意环境 100% 可运行。
"""

from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple
from xml.etree import ElementTree as ET
from xml.parsers import expat
from xml.sax.saxutils import escape as xml_escape, quoteattr
import zipfile

import pandas as pd

from core.schema import AuditVerdict, ClaimSpec, WorkflowState
from core.security import SecurityError, sanitize_cell_for_export

_CELL_REF = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")
_MAX_ZIP_MEMBERS = 1_024

_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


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


def _read_xlsx_stdlib(workbook: BytesIO, sheet_name: Optional[str] = None) -> pd.DataFrame:
    """纯标准库只读解析 OOXML `.xlsx` 工作表，不执行任何宏或外部链接。"""
    with zipfile.ZipFile(workbook, "r") as zf:
        names = set(zf.namelist())
        if "xl/workbook.xml" not in names:
            raise ValueError("Invalid XLSX archive (missing workbook)")

        # 1. 解析工作表名称与关系 ID
        wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
        sheets_meta: List[Tuple[str, str]] = []
        for sheet_el in wb_root.findall(f".//{{{_MAIN_NS}}}sheet"):
            name = sheet_el.attrib.get("name", "")
            r_id = sheet_el.attrib.get(f"{{{_REL_NS}}}id", "")
            sheets_meta.append((name, r_id))

        if not sheets_meta:
            raise ValueError("No worksheets found in workbook")

        if sheet_name is None:
            chosen_name, chosen_rid = sheets_meta[0]
        else:
            matches = [item for item in sheets_meta if item[0] == sheet_name]
            if not matches:
                available = [s[0] for s in sheets_meta]
                raise ValueError(f"Worksheet '{sheet_name}' not found. Available sheets: {available}")
            chosen_name, chosen_rid = matches[0]

        # 2. 解析关系映射找到具体 sheet XML 路径
        rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        target_xml = None
        for rel in rels_root.findall(f"{{{_PKG_REL_NS}}}Relationship"):
            if rel.get("Id") == chosen_rid and rel.get("Type") == f"{_REL_NS}/worksheet":
                target = rel.get("Target", "")
                if rel.get("TargetMode") != "External":
                    target_xml = target.lstrip("/") if target.startswith("/") else f"xl/{target}"
                break
        if target_xml not in names:
            raise ValueError("Missing worksheet part for selected sheet")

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
                m = _CELL_REF.fullmatch(ref)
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


def _check_xml_part(xml: bytes, max_rows: int, max_cols: int) -> None:
    """Stream-check declared and physical coordinates before a tabular reader can pad cells."""
    parser = expat.ParserCreate(namespace_separator="}")
    row = col = 0
    sheet_ns = _MAIN_NS + "}"

    def cell_position(ref: str) -> Tuple[int, int]:
        match = _CELL_REF.fullmatch(ref)
        if not match:
            raise SecurityError("Invalid XLSX cell reference")
        row_num = int(match[2])
        col_num = _col_letters_to_index(match[1]) + 1
        if row_num > max_rows + 1 or col_num > max_cols:
            raise SecurityError("XLSX worksheet exceeds row or column limit")
        return row_num, col_num

    def start(name: str, attrs: Dict[str, str]) -> None:
        nonlocal row, col
        if name == sheet_ns + "dimension":
            for ref in attrs.get("ref", "").split(":"):
                cell_position(ref)
        elif name == sheet_ns + "row":
            ref = attrs.get("r")
            if ref is not None and not re.fullmatch(r"[1-9][0-9]{0,6}", ref):
                raise SecurityError("Invalid XLSX row reference")
            next_row = int(ref) if ref is not None else row + 1
            if not row < next_row <= max_rows + 1:
                raise SecurityError("XLSX worksheet exceeds row limit or has unordered rows")
            row, col = next_row, 0
        elif name == sheet_ns + "c":
            next_row, next_col = cell_position(attrs["r"]) if "r" in attrs else (row, col + 1)
            if next_row != row or not col < next_col <= max_cols:
                raise SecurityError("XLSX worksheet exceeds column limit or has unordered cells")
            col = next_col
        elif name == sheet_ns + "f":
            # Cached formula results have no verified provenance.
            raise SecurityError("XLSX formula cells cannot be used as audit observations")

    def reject_doctype(*_args: Any) -> None:
        raise SecurityError("DTD declarations are not supported in XLSX")

    parser.StartDoctypeDeclHandler = reject_doctype
    parser.StartElementHandler = start
    parser.Parse(xml, True)


def _checked_workbook(raw: bytes, byte_limit: int, max_rows: int, max_cols: int) -> BytesIO:
    """Hand both backends only checked, bounded XML. Never extract a member to disk."""
    checked = BytesIO()
    try:
        with zipfile.ZipFile(BytesIO(raw)) as source, zipfile.ZipFile(checked, "w") as dest:
            members = source.infolist()
            if len(members) > _MAX_ZIP_MEMBERS or len({m.filename for m in members}) != len(members):
                raise SecurityError("Too many or duplicate XLSX archive entries")
            if sum(m.file_size for m in members) > byte_limit:
                raise SecurityError("Expanded XLSX archive exceeds byte limit")
            for member in members:
                # The tabular readers only need XML parts. Images and embeddings are inert.
                if not member.filename.lower().endswith((".xml", ".rels")):
                    continue
                if member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) or member.flag_bits & 1:
                    raise SecurityError("Unsupported XLSX archive encoding")
                with source.open(member) as stream:
                    chunks = iter(lambda: stream.read(64 * 1024), b"")
                    xml = b"".join(chunks)
                if len(xml) != member.file_size:
                    raise SecurityError("Incomplete XLSX archive entry")
                _check_xml_part(xml, max_rows, max_cols)
                dest.writestr(member.filename, xml, compress_type=zipfile.ZIP_STORED)
    except (zipfile.BadZipFile, expat.ExpatError, EOFError) as exc:
        raise SecurityError("Invalid XLSX archive or XML") from exc
    checked.seek(0)
    return checked


def read_xlsx_to_dataframe(
    file_path: str | Path | bytes,
    sheet_name: Optional[str] = None,
    *,
    max_file_bytes: int = 10 * 1024 * 1024,
    max_rows: int = 100_000,
    max_cols: int = 100,
) -> pd.DataFrame:
    """Read one bounded workbook snapshot, using the same guards for both XLSX backends."""
    if isinstance(file_path, bytes):
        raw = file_path
    else:
        with Path(file_path).open("rb") as stream:
            raw = stream.read(max_file_bytes + 1)
    if len(raw) > max_file_bytes:
        raise SecurityError("XLSX file exceeds byte limit")
    workbook = _checked_workbook(raw, max_file_bytes, max_rows, max_cols)
    try:
        target_sheet = 0 if sheet_name is None else sheet_name
        frame = pd.read_excel(workbook, sheet_name=target_sheet, engine="openpyxl")
    except ImportError:
        workbook.seek(0)
        frame = _read_xlsx_stdlib(workbook, sheet_name=sheet_name)
    if frame.shape[0] > max_rows or frame.shape[1] > max_cols:
        raise SecurityError("XLSX worksheet exceeds row or column limit")
    return frame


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

    headers = [str(sanitize_cell_for_export(col) if sanitize_formulas else col) for col in df.columns]
    rows: List[List[Any]] = []
    for row_vals in df.itertuples(index=False, name=None):
        processed: List[Any] = []
        for v in row_vals:
            if pd.isna(v):
                processed.append(None)
            elif sanitize_formulas:
                processed.append(sanitize_cell_for_export(v))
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
        f'<sheets><sheet name={quoteattr(safe_sheet)} sheetId="1" r:id="rId1"/></sheets>'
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
