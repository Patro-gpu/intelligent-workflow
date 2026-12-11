"""Defensive registration tests use ordinary workbooks and deliberately small limits."""

import hashlib
from io import BytesIO
import zipfile
from xml.etree import ElementTree as ET

import pandas as pd
import pytest

from core import office_io
from core.security import DatasetRegistry, SecurityError, sanitize_cell_for_export


def _table(path):
    return office_io.write_dataframe_to_xlsx(
        pd.DataFrame({"value": [1, 2], "group": ["A", "B"]}), path,
    )


def _edit_sheet(path, update):
    """Edit a local two-row worksheet with standard OOXML features."""
    result = BytesIO()
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as target:
        for member in source.namelist():
            data = source.read(member)
            if member == "xl/worksheets/sheet1.xml":
                root = ET.fromstring(data)
                update(root)
                data = ET.tostring(root, encoding="utf-8")
            target.writestr(member, data)
    path.write_bytes(result.getvalue())


@pytest.mark.parametrize(
    ("max_rows", "max_cols", "strip_dimension"),
    [(1, 2, False), (2, 1, False), (1, 2, True), (2, 1, True)],
)
def test_worksheet_dimensions_checked_before_tabular_reader(tmp_path, monkeypatch, max_rows, max_cols, strip_dimension):
    path = _table(tmp_path / "table.xlsx")
    if strip_dimension:
        def remove_dimension(root):
            element = root.find("{*}dimension")
            if element is not None:
                root.remove(element)
        _edit_sheet(path, remove_dimension)
    monkeypatch.setattr(pd, "read_excel", lambda *a, **kw: pytest.fail("Tabular reader called before size guard"))
    registry = DatasetRegistry([tmp_path], max_rows=max_rows, max_cols=max_cols)
    with pytest.raises(SecurityError, match="limit"):
        registry.register_table(path)


def test_expanded_package_budget_checked_before_xml(tmp_path, monkeypatch):
    path = _table(tmp_path / "table.xlsx")
    with zipfile.ZipFile(path) as zf:
        expanded = sum(entry.file_size for entry in zf.infolist())
    limit = expanded - 1
    assert path.stat().st_size <= limit
    monkeypatch.setattr(office_io, "_check_xml_part", lambda *a: pytest.fail("XML parsed before ZIP budget"))
    with pytest.raises(SecurityError, match="Expanded"):
        DatasetRegistry([tmp_path], max_file_size_mb=limit / (1024 * 1024)).register_table(path)


def test_cached_formula_is_rejected_before_using_value(tmp_path):
    path = _table(tmp_path / "table.xlsx")

    def add_formula(root):
        cell = root.find(".//{*}c[@r='A2']")
        formula = ET.Element(f"{{{office_io._MAIN_NS}}}f")
        formula.text = "SUM(1)"
        cell.insert(0, formula)

    _edit_sheet(path, add_formula)
    with pytest.raises(SecurityError, match="formula"):
        DatasetRegistry([tmp_path]).register_table(path)


@pytest.mark.parametrize("fallback", [False, True])
def test_snapshot_and_exact_boundaries_on_both_readers(tmp_path, monkeypatch, fallback):
    path = _table(tmp_path / "table.xlsx")
    raw = path.read_bytes()
    read = office_io.read_xlsx_to_dataframe

    def replace_file_before_parse(snapshot, **kwargs):
        path.write_bytes(b"file replaced after registration read")
        return read(snapshot, **kwargs)

    def unavailable(*args, **kwargs):
        raise ImportError("Optional reader unavailable")

    if fallback:
        monkeypatch.setattr(pd, "read_excel", unavailable)
    monkeypatch.setattr(office_io, "read_xlsx_to_dataframe", replace_file_before_parse)
    registry = DatasetRegistry([tmp_path], max_rows=2, max_cols=2)
    profile = registry.register_table(path)
    assert profile.dataset_hash == hashlib.sha256(raw).hexdigest()
    assert (profile.row_count, profile.col_count) == (2, 2)
    assert registry.get_dataframe(profile.dataset_id)["col_01"].tolist() == [1, 2]


def test_raw_csv_headers_and_export_prefixes(tmp_path):
    path = tmp_path / "plain.csv"
    path.write_bytes("label\u200bother,ＳＹＳＴＥＭ　ＰＲＯＭＰＴ,normal\n1,2,3\n".encode("utf-8"))
    registry = DatasetRegistry([tmp_path])
    profile = registry.register_table(path)
    assert [col.sanitized_name for col in profile.columns] == ["col_01", "col_02", "normal"]
    assert profile.columns[0].raw_name_hash == hashlib.sha256("label\u200bother".encode("utf-8")).hexdigest()
    assert sanitize_cell_for_export("  =1") == "'  =1"
    assert sanitize_cell_for_export(-2) == -2
    with pytest.raises(SecurityError, match="sheet selector"):
        registry.register_table(path, sheet_name="Sheet1")
    path.write_bytes(b"label\x00suffix\n1\n")
    with pytest.raises(SecurityError, match="NUL"):
        registry.register_table(path)


@pytest.mark.parametrize(("content", "cols"), [(b"", 0), (b"\n\r\n", 0), (b"a,b\n", 2)])
def test_empty_csv_is_registered_with_accurate_dimensions(tmp_path, content, cols):
    path = tmp_path / "empty.csv"
    path.write_bytes(content)
    profile = DatasetRegistry([tmp_path]).register_table(path)
    assert (profile.row_count, profile.col_count) == (0, cols)
    assert not any("formula-prefixed" in warning for warning in profile.quality_warnings)


def test_formula_count_ignores_missing_cells_and_counts_text_prefixes(tmp_path):
    path = tmp_path / "mixed.csv"
    path.write_text("label,amount\n,1\nordinary,2\n  =1,3\n@x,4\n", encoding="utf-8")
    profile = DatasetRegistry([tmp_path]).register_table(path)
    warnings = [item for item in profile.quality_warnings if "formula-prefixed" in item]
    assert len(warnings) == 1 and warnings[0].startswith("col_01: contains 2 formula-prefixed")


@pytest.mark.parametrize("columns", [[], ["value"]])
def test_empty_xlsx_registers_with_zero_rows(tmp_path, columns):
    path = office_io.write_dataframe_to_xlsx(pd.DataFrame(columns=columns), tmp_path / "empty.xlsx")
    profile = DatasetRegistry([tmp_path]).register_table(path)
    assert (profile.row_count, profile.col_count) == (0, len(columns))
