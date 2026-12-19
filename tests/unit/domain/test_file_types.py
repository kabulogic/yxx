from feishu_ops.domain.enums import FileType


def test_performance_filename_maps_to_performance_dataset() -> None:
    assert FileType.from_filename("业绩表_2026-12-19.csv") is FileType.PERFORMANCE
