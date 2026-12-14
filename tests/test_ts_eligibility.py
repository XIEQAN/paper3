import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from opinion_morality.ts_eligibility import FLAGS, export

ROWS = [
    {
        "record_id": "01",
        "level": "root",
        "root_record_id": "01",
        "clean_text": "无意义文本",
        "is_placeholder": True,
        "placeholder_reason": "image_only",
    },
    {
        "record_id": "02",
        "level": "reply",
        "root_record_id": "01",
        "clean_text": "无意义文本",
        "is_placeholder": False,
        "placeholder_reason": None,
    },
    {
        "record_id": "03",
        "level": "root",
        "root_record_id": "03",
        "clean_text": "[捂脸]",
        "is_placeholder": False,
        "placeholder_reason": None,
    },
    {
        "record_id": "04",
        "level": "reply",
        "root_record_id": "03",
        "clean_text": "无意义文本",
        "is_placeholder": True,
        "placeholder_reason": "url_only",
    },
]


def test_placeholder_scope_is_focal_and_flag_based(tmp_path):
    path = tmp_path / "comments.parquet"
    pq.write_table(pa.Table.from_pylist(ROWS), path)
    result = export(path, tmp_path)
    assert result["all"] == {"retained": 4, "eligible": 2, "excluded": 2}
    assert result["eligible_replies_under_placeholder_roots"] == 1
    assert result["excluded_reasons"] == {"url_only": 1, "image_only": 1}
    nodes = pq.read_table(tmp_path / "eligibility.parquet")
    for col in FLAGS:
        assert nodes[col].to_pylist() == [False, True, True, False]
    assert pq.read_table(tmp_path / "eligible_ids.parquet").to_pydict() == {
        "record_id": ["02", "03"]
    }
    with pytest.raises(FileExistsError):
        export(path, tmp_path)


@pytest.mark.parametrize(
    "change",
    [
        {"record_id": "02"},
        {"root_record_id": "02"},
        {"is_placeholder": None},
        {"is_placeholder": False},
        {"placeholder_reason": None},
        {"clean_text": "真实文本"},
    ],
)
def test_invalid_scope_fails_before_output(tmp_path, change):
    path = tmp_path / "comments.parquet"
    pq.write_table(pa.Table.from_pylist([ROWS[0] | change, *ROWS[1:]]), path)
    with pytest.raises(ValueError):
        export(path, tmp_path)
    assert not (tmp_path / "eligibility.parquet").exists()
