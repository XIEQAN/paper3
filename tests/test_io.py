from pathlib import Path

import pandas as pd
from openpyxl import Workbook, load_workbook


def test_synthetic_spreadsheet_and_parquet(tmp_path: Path) -> None:
    record = ("0001234567890123456789", "=原文🙂\n第二行", "合成!A2")
    book = Workbook()
    sheet = book.active
    sheet.append(["record_id", "raw_text", "source"])
    sheet.append(record)
    for cell in sheet[2]:
        cell.data_type = "s"
    excel = tmp_path / "样本.xlsx"
    book.save(excel)
    book.close()
    loaded = load_workbook(excel, read_only=True, data_only=False)
    try:
        assert list(loaded.active.values)[1] == record
    finally:
        loaded.close()
    df = pd.read_excel(excel, dtype=str, keep_default_na=False)
    parquet = tmp_path / "样本.parquet"
    df.to_parquet(parquet, index=False)
    assert tuple(pd.read_parquet(parquet).iloc[0]) == record
