from pathlib import Path

import pytest
import yaml

from src.rag.config import load_config

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def config_data():
    return yaml.safe_load((PROJECT_ROOT / "configs" / "rag.yaml").read_text())


def write_config(project_root, data):
    path = project_root / "configs" / "rag.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("section", "key"),
    [
        ("retrieval", "query_model"),
        ("retrieval", "rerank_model"),
        ("generation", "planner_model"),
        ("generation", "decision_model"),
    ],
)
def test_stage_model_settings(tmp_path, config_data, section, key):
    config_data[section][key] = "stage-model"
    path = write_config(tmp_path, config_data)
    config = load_config(path, project_root=tmp_path)
    assert getattr(getattr(config, section), key) == "stage-model"
    config_data[section][key] = " "
    with pytest.raises(ValueError, match=key):
        load_config(write_config(tmp_path, config_data), project_root=tmp_path)
    del config_data[section][key]
    previous = load_config(write_config(tmp_path, config_data), project_root=tmp_path)
    assert getattr(getattr(previous, section), key) is None


def test_baseline_config_loads_without_creating_database(tmp_path, config_data):
    path = write_config(tmp_path, config_data)
    config = load_config(path, project_root=tmp_path)

    assert config.project_root == tmp_path
    assert (
        config.retrieval.persist_directory
        == tmp_path / "data/vector_store_04_split_tables"
    )
    assert config.retrieval.multi_query is True
    assert config.retrieval.guided_search is True
    assert config.retrieval.rerank is True
    assert config.retrieval.rerank_types == ("schedule", "diagram", "table")
    assert config.retrieval.collection_name == "rfp_chunks"
    assert config.retrieval.distance_metric == "cosine"
    assert config.retrieval.embedding_model == "text-embedding-3-small"
    assert config.retrieval.top_k == 10
    assert config.generation.model == "gpt-6-luna"
    assert config.context.image_directory == Path("data/images")
    assert not config.context.image_directory.is_absolute()
    assert config.context.metadata_fields == (
        "project_name",
        "organization",
        "budget",
        "notice_id",
        "notice_round",
        "published_date",
        "bid_start_date",
        "bid_end_date",
        "file_name",
    )
    assert not config.retrieval.persist_directory.exists()


def test_rerank_requires_multi_query_and_final_ten(tmp_path, config_data):
    retrieval = config_data["retrieval"]
    retrieval["rerank"] = True
    path = write_config(tmp_path, config_data)
    assert load_config(path, project_root=tmp_path).retrieval.rerank
    for change in ({"multi_query": False}, {"top_k": 30}, {"rerank": "false"}):
        config_data["retrieval"] = {**retrieval, **change}
        with pytest.raises((ValueError, TypeError)):
            load_config(write_config(tmp_path, config_data), project_root=tmp_path)


def test_relative_paths_resolve_from_project_root_not_cwd(
    tmp_path, config_data, monkeypatch
):
    path = write_config(tmp_path, config_data)
    notebook_directory = tmp_path / "notebooks"
    notebook_directory.mkdir()
    monkeypatch.chdir(notebook_directory)

    config = load_config(path, project_root=tmp_path)

    assert (
        config.retrieval.persist_directory
        == tmp_path / "data/vector_store_04_split_tables"
    )


def test_absolute_database_path_is_preserved(tmp_path, config_data):
    directory = tmp_path / "shared_database"
    config_data["retrieval"]["persist_directory"] = str(directory)
    config = load_config(write_config(tmp_path, config_data), project_root=tmp_path)
    assert config.retrieval.persist_directory == directory


def test_config_outside_configs_directory_is_rejected(tmp_path, config_data):
    path = tmp_path / "rag.yaml"
    path.write_text(yaml.safe_dump(config_data), encoding="utf-8")
    with pytest.raises(ValueError, match="바로 아래"):
        load_config(path, project_root=tmp_path)


def test_missing_config_is_rejected(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "configs/rag.yaml", project_root=tmp_path)


@pytest.mark.parametrize("top_k", [True, "5", 1.5, 0, -1])
def test_invalid_top_k_is_rejected(tmp_path, config_data, top_k):
    config_data["retrieval"]["top_k"] = top_k
    with pytest.raises((TypeError, ValueError), match="retrieval.top_k"):
        load_config(write_config(tmp_path, config_data), project_root=tmp_path)


@pytest.mark.parametrize(
    "fields", [["unknown"], ["budget", "budget"], [], "budget", [None]]
)
def test_invalid_metadata_field_selection_is_rejected(tmp_path, config_data, fields):
    config_data["context"]["metadata_fields"] = fields
    with pytest.raises((TypeError, ValueError)):
        load_config(write_config(tmp_path, config_data), project_root=tmp_path)


def test_file_cannot_be_used_as_database_directory(tmp_path, config_data):
    target = tmp_path / "database.txt"
    target.write_text("existing file", encoding="utf-8")
    config_data["retrieval"]["persist_directory"] = str(target)
    with pytest.raises(ValueError, match="디렉터리가 아닙니다"):
        load_config(write_config(tmp_path, config_data), project_root=tmp_path)


@pytest.mark.parametrize("metric", ["euclidean", "", None, 1])
def test_invalid_distance_metric_is_rejected(tmp_path, config_data, metric):
    config_data["retrieval"]["distance_metric"] = metric
    with pytest.raises((ValueError, TypeError), match="distance_metric"):
        load_config(write_config(tmp_path, config_data), project_root=tmp_path)


@pytest.mark.parametrize(
    "directory", ["", None, "/tmp/images", "../images", r"C:\images", "C:images"]
)
def test_invalid_image_directory_is_rejected(tmp_path, config_data, directory):
    config_data["context"]["image_directory"] = directory
    with pytest.raises((ValueError, TypeError), match="image_directory"):
        load_config(write_config(tmp_path, config_data), project_root=tmp_path)


def test_image_directory_cannot_point_to_file(tmp_path, config_data):
    (tmp_path / "image_file").write_text("not a directory", encoding="utf-8")
    config_data["context"]["image_directory"] = "image_file"
    with pytest.raises(ValueError, match="디렉터리"):
        load_config(write_config(tmp_path, config_data), project_root=tmp_path)


def test_metadata_filter_config(tmp_path, config_data):
    config = load_config(write_config(tmp_path, config_data), project_root=tmp_path)
    assert config.metadata_filter.enabled is True
    assert config.metadata_filter.model == "gpt-6-luna"
    assert config.metadata_filter.documents_directory == tmp_path / "data/parsed"

    del config_data["metadata_filter"]
    config = load_config(write_config(tmp_path, config_data), project_root=tmp_path)
    assert config.metadata_filter is None


def test_multi_query_is_optional_and_requires_boolean(tmp_path, config_data):
    del config_data["retrieval"]["rerank"], config_data["retrieval"]["rerank_types"]
    del config_data["retrieval"]["multi_query"]
    config = load_config(write_config(tmp_path, config_data), project_root=tmp_path)
    assert not config.retrieval.multi_query
    config_data["retrieval"]["multi_query"] = "yes"
    with pytest.raises(TypeError, match="retrieval.multi_query"):
        load_config(write_config(tmp_path, config_data), project_root=tmp_path)


def test_metadata_filter_enabled_must_be_boolean(tmp_path, config_data):
    config_data["metadata_filter"]["enabled"] = "yes"
    with pytest.raises(TypeError, match="metadata_filter.enabled"):
        load_config(write_config(tmp_path, config_data), project_root=tmp_path)


def test_guided_search_is_optional_and_requires_cosine(tmp_path, config_data):
    retrieval = config_data["retrieval"]
    for change in ({"distance_metric": "l2"}, {"guided_search": "true"}):
        config_data["retrieval"] = {**retrieval, **change}
        with pytest.raises((ValueError, TypeError), match="guided_search"):
            load_config(write_config(tmp_path, config_data), project_root=tmp_path)

    config_data["retrieval"] = dict(retrieval)
    del config_data["retrieval"]["guided_search"]
    config = load_config(write_config(tmp_path, config_data), project_root=tmp_path)
    assert config.retrieval.guided_search is False


def test_rerank_types_are_optional_and_follow_experiment_order(tmp_path, config_data):
    retrieval = config_data["retrieval"]
    retrieval.pop("rerank_types", None)
    config = load_config(write_config(tmp_path, config_data), project_root=tmp_path)
    assert config.retrieval.rerank_types == ()
    retrieval.update(rerank=True, rerank_types=["diagram", "schedule"])
    config = load_config(write_config(tmp_path, config_data), project_root=tmp_path)
    assert config.retrieval.rerank_types == ("schedule", "diagram")
    retrieval["rerank_types"] = ["table", "schedule", "diagram", "table"]
    config = load_config(write_config(tmp_path, config_data), project_root=tmp_path)
    assert config.retrieval.rerank_types == ("schedule", "diagram", "table")


@pytest.mark.parametrize(
    ("enabled", "types", "error"),
    [
        (False, ["table"], ValueError),
        (True, ["unknown"], ValueError),
        (True, "table", TypeError),
    ],
)
def test_invalid_rerank_type_settings(tmp_path, config_data, enabled, types, error):
    config_data["retrieval"].update(rerank=enabled, rerank_types=types)
    with pytest.raises(error, match="rerank"):
        load_config(write_config(tmp_path, config_data), project_root=tmp_path)
