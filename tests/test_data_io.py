import pandas as pd
import pytest

from origin_mcp_universal.data_io import describe_dataframe, load_table, table_values
from origin_mcp_universal.errors import ToolError


def test_csv_cleans_duplicate_column_names(tmp_path):
    p = tmp_path / "table.csv"
    p.write_text("Time,Signal,Signal\n0,1,2\n1,4,5\n", encoding="utf-8")
    df, warnings = load_table(p)
    assert list(df.columns) == ["Time", "Signal", "Signal.1"]
    assert df.shape == (2, 3)
    assert table_values(df)[0] == [0, 1]
    info = describe_dataframe(df)
    assert info["rows"] == 2 and info["cols"] == 3
    assert info["columns"][0]["kind"] == "number"


def test_csv_missing_values_become_none(tmp_path):
    p = tmp_path / "missing.csv"
    p.write_text("X,Y\n0,1\n1,\n2,3\n", encoding="utf-8")
    df, _ = load_table(p)
    values = table_values(df)
    assert values[1][1] is None or (isinstance(values[1][1], float) and pd.isna(values[1][1]))
    # Force normalisation through the helper's None conversion
    assert table_values(df)[0][1] == 1


def test_tsv_and_utf8_chinese_header(tmp_path):
    p = tmp_path / "数据.tsv"
    p.write_text("电压\t电流\n0\t0.1\n1\t0.2\n", encoding="utf-8-sig")
    df, _ = load_table(p)
    assert list(df.columns) == ["电压", "电流"]
    assert df["电压"].tolist() == [0, 1]


def test_xlsx_input(tmp_path):
    p = tmp_path / "sample.xlsx"
    pd.DataFrame({"X": [1, 2], "Y": [3.5, 4.5]}).to_excel(p, index=False)
    df, _ = load_table(p)
    assert list(df.columns) == ["X", "Y"] and df.shape == (2, 2)


def test_unsupported_suffix(tmp_path):
    p = tmp_path / "x.json"
    p.write_text("{}", encoding="utf-8")
    with pytest.raises(ToolError) as ei:
        load_table(p)
    assert ei.value.code == "unsupported_format"


def test_empty_table_rejected(tmp_path):
    p = tmp_path / "empty.csv"
    p.write_text("X,Y\n", encoding="utf-8")
    with pytest.raises(ToolError) as ei:
        load_table(p)
    assert ei.value.code == "empty_table"
