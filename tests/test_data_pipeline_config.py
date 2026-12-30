from pathlib import Path

import pytest
import yaml

from src.data_pipeline.config import load_config


@pytest.fixture
def config_file(tmp_path):
    baseline = Path(__file__).resolve().parents[1] / "configs/data_pipeline.yaml"
    path = tmp_path / "configs/data_pipeline.yaml"
    path.parent.mkdir()
    path.write_text(baseline.read_text(encoding="utf-8"), encoding="utf-8")
    return path


def test_storage_metric_is_explicit_without_creating_database(config_file, tmp_path):
    config = load_config(config_file, project_root=tmp_path)
    assert config.storage.distance_metric == "cosine"
    assert (config.chunking.chunk_size, config.chunking.chunk_overlap) == (500, 50)
    assert not config.storage.persist_directory.exists()


@pytest.mark.parametrize("metric", ["euclidean", "", None, 1])
def test_invalid_storage_metric_is_rejected(config_file, tmp_path, metric):
    data = yaml.safe_load(config_file.read_text(encoding="utf-8"))
    data["storage"]["distance_metric"] = metric
    config_file.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises((ValueError, TypeError), match="distance_metric"):
        load_config(config_file, project_root=tmp_path)


def test_section_weight_is_optional_and_validated(config_file, tmp_path):
    assert (
        load_config(config_file, project_root=tmp_path).embedding.section_weight == 0.5
    )
    data = yaml.safe_load(config_file.read_text(encoding="utf-8"))
    for weight in (-0.1, float("nan"), "0.5", True, None):
        data["embedding"]["section_weight"] = weight
        config_file.write_text(yaml.safe_dump(data), encoding="utf-8")
        with pytest.raises((ValueError, TypeError), match="section_weight"):
            load_config(config_file, project_root=tmp_path)
    del data["embedding"]["section_weight"]
    config_file.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert load_config(config_file, project_root=tmp_path).embedding.section_weight == 0
