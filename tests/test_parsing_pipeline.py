"""폴더 탐색·CSV 매칭·실패 격리와 기존 JSON·이미지 보호를 검증한다."""

import builtins
import csv
import json
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from PIL import Image

from src.common.logging_utils import log_event
from src.parsing import document_input, document_parser, pipeline
from src.parsing.config import ParsingConfig, load_config
from src.parsing.document_input import DUPLICATES, METADATA_FIELDS
from src.parsing.extractors.pdf.source import PdfSource
from src.parsing.images import captions as image_captions


@pytest.fixture
def config(tmp_path):
    raw = tmp_path / "data/raw/documents"
    raw.mkdir(parents=True)
    csv_path = tmp_path / "data/raw/data_list.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=METADATA_FIELDS)
        writer.writeheader()
        for filename in ("one.hwp", "two.pdf"):
            writer.writerow(
                {
                    "파일명": filename,
                    "파일형식": Path(filename).suffix[1:],
                    "발주 기관": "합성기관",
                }
            )
            (raw / filename).touch()
    return ParsingConfig(
        tmp_path, raw, tmp_path / "data/parsed", tmp_path / "data/images", csv_path
    )


@pytest.fixture
def parser(config, monkeypatch):
    def parse(path, did, metadata, *, image_root, image_reference_root, **kwargs):
        folder = image_root / did
        folder.mkdir(parents=True)
        (folder / "image.png").write_bytes(b"new image")
        return {
            "document_id": did,
            "source_path": path.relative_to(config.project_root).as_posix(),
            "metadata": metadata,
            "blocks": [
                {
                    "block_id": f"{did}-image",
                    "type": "image",
                    "content": "image.png",
                    "position": {
                        "section": "검수",
                        "page_start": None,
                        "page_end": None,
                        "image_path": (image_reference_root / did / "image.png")
                        .relative_to(config.project_root)
                        .as_posix(),
                    },
                    "attributes": {"generated_image_caption": ""},
                }
            ],
        }

    mock = Mock(side_effect=parse)
    monkeypatch.setattr(pipeline, "parse_document", mock)
    return mock


def seed_old_result(config):
    config.output_directory.mkdir(parents=True)
    (config.output_directory / "F000.json").write_text("old json", encoding="utf-8")
    old_images = config.image_directory / "F000"
    old_images.mkdir(parents=True)
    (old_images / "old.png").write_bytes(b"old image")


def assert_old_result(config):
    assert (config.output_directory / "F000.json").read_text() == "old json"
    assert (config.image_directory / "F000/old.png").read_bytes() == b"old image"
    assert not (config.image_directory / "F000/image.png").exists()


def test_recursive_discovery_and_successful_replacement(config, parser, caplog):
    seed_old_result(config)
    nested = config.input_directory / "nested"
    nested.mkdir()
    (config.input_directory / "two.pdf").rename(nested / "two.pdf")
    result = pipeline.run_pipeline(config)
    assert (result.succeeded, result.failed, result.skipped) == (2, 0, 0)
    document = json.loads((config.output_directory / "F000.json").read_text())
    assert (
        document["blocks"][0]["position"]["image_path"] == "data/images/F000/image.png"
    )
    assert (config.image_directory / "F000/image.png").read_bytes() == b"new image"
    assert not (config.image_directory / "F000/old.png").exists()
    assert parser.call_args.kwargs["headings"] == "llm"
    assert parser.call_args.kwargs["diagrams"] is True


def test_unregistered_file_fails_without_blocking_registered_documents(
    config, parser, caplog
):
    (config.input_directory / "unknown.hwp").touch()
    result = pipeline.run_pipeline(config)
    assert (result.succeeded, result.failed) == (2, 1)
    assert parser.call_count == 2
    assert any(
        getattr(record, "event_payload", {}).get("reason")
        == "file_not_registered_in_csv"
        for record in caplog.records
    )


def test_selected_ids_limit_scope(config, parser):
    (config.input_directory / "unknown.hwp").touch()
    result = pipeline.run_pipeline(config, ["F001"])
    assert (result.succeeded, result.failed) == (1, 0)
    assert parser.call_args.args[1] == "F001"
    assert not (config.output_directory / "F000.json").exists()


def test_discovery_reads_one_csv_snapshot(config, monkeypatch):
    read = Mock(wraps=builtins.open)
    monkeypatch.setattr(document_input, "open", read, raising=False)
    tasks, failed, skipped = document_input.discover_documents(config)
    assert [did for _, did, _ in tasks] == ["F000", "F001"]
    assert (failed, skipped) == (0, 0)
    read.assert_called_once_with(config.metadata_path, encoding="utf-8-sig", newline="")


def test_catalog_duplicates_are_skipped_without_failure(config, parser, monkeypatch):
    monkeypatch.setitem(DUPLICATES, "F000", "F001")
    result = pipeline.run_pipeline(config)
    assert (result.succeeded, result.failed, result.skipped) == (1, 0, 1)
    assert parser.call_args.args[1] == "F001"


@pytest.mark.parametrize("mode", ["parse", "schema", "missing_image", "save"])
def test_document_failure_preserves_previous_result_and_continues(
    config, parser, monkeypatch, caplog, mode
):
    seed_old_result(config)
    original = parser.side_effect

    def parse(path, did, metadata, **kwargs):
        if did == "F000" and mode == "parse":
            raise ValueError("합성 추출 실패")
        document = original(path, did, metadata, **kwargs)
        if did == "F000" and mode == "schema":
            document["metadata"]["organization"] = "잘못된 자료형"
        if did == "F000" and mode == "missing_image":
            (kwargs["image_root"] / did / "image.png").unlink()
        return document

    parser.side_effect = parse
    if mode == "save":
        original_replace = Path.replace

        def fail_json(self, target):
            if self.name == "F000.json":
                raise OSError("합성 JSON 교체 실패")
            return original_replace(self, target)

        monkeypatch.setattr(Path, "replace", fail_json)
    result = pipeline.run_pipeline(config)
    assert (result.succeeded, result.failed) == (1, 1)
    assert_old_result(config)
    assert (config.output_directory / "F001.json").is_file()
    failures = [
        record.event_payload
        for record in caplog.records
        if getattr(record, "event_payload", {}).get("event")
        == "parsing_document_failed"
    ]
    assert failures[0]["document_id"] == "F000"
    assert (
        failures[0]["stage"]
        == {
            "parse": "parsing",
            "schema": "validation",
            "missing_image": "validation",
            "save": "saving",
        }[mode]
    )
    assert not list(config.output_directory.glob(".F*"))


def test_interrupt_during_extraction_preserves_previous_result(config, parser):
    seed_old_result(config)
    parser.side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        pipeline.run_pipeline(config)
    assert_old_result(config)


def test_interrupt_during_json_replacement_restores_images(config, parser, monkeypatch):
    seed_old_result(config)
    original_replace = Path.replace

    def interrupt_json(self, target):
        if self.name == "F000.json":
            raise KeyboardInterrupt
        return original_replace(self, target)

    monkeypatch.setattr(Path, "replace", interrupt_json)
    with pytest.raises(KeyboardInterrupt):
        pipeline.run_pipeline(config)
    assert_old_result(config)


@pytest.mark.parametrize("case", ["unknown_id", "missing", "ambiguous", "empty"])
def test_discovery_failures_are_explicit(config, parser, case):
    ids = ["F000"]
    if case == "unknown_id":
        ids = ["F099"]
    elif case == "missing":
        (config.input_directory / "one.hwp").unlink()
    elif case == "ambiguous":
        folder = config.input_directory / "nested"
        folder.mkdir()
        (folder / "one.hwp").touch()
    else:
        ids = []
        for path in config.input_directory.iterdir():
            path.unlink()
    result = pipeline.run_pipeline(config, ids)
    assert result.failed == 1
    parser.assert_not_called()


def test_config_defaults_and_overrides(config, caplog):
    caplog.set_level("INFO", logger="src.parsing")
    folder = config.project_root / "configs"
    folder.mkdir()
    path = folder / "parsing.yaml"
    path.write_text(
        "input_directory: data/raw/documents\noutput_directory: data/parsed\nimage_directory: data/images\nmetadata_path: data/raw/data_list.csv\nheadings: llm\ndiagrams: true\n",
        encoding="utf-8",
    )
    assert load_config(path, project_root=config.project_root) == config
    modified = load_config(
        path, project_root=config.project_root, output_directory="tmp/parsed"
    )
    assert modified.output_directory == config.project_root / "tmp/parsed"
    for bad in (
        "../outside",
        "/tmp/outside",
        "C:\\outside",
        "data/raw/documents/output",
    ):
        with pytest.raises(ValueError):
            load_config(path, project_root=config.project_root, output_directory=bad)
    events = [
        record.event_payload["event"]
        for record in caplog.records
        if hasattr(record, "event_payload")
    ]
    assert "configuration_loaded" in events
    assert "configuration_failed" in events


def test_overlapping_paths_rejected_before_parsing(config, parser):
    with pytest.raises(ValueError, match="겹칠"):
        pipeline.run_pipeline(replace(config, output_directory=config.input_directory))
    parser.assert_not_called()


def test_terra_pipeline_preserves_existing_results_and_passes_settings(config, parser):
    seed_old_result(config)
    terra = replace(
        config,
        model="gpt-6.1-terra",
        cache_directory=config.project_root / "data/terra/cache",
        output_directory=config.project_root / "data/terra/parsed",
        image_directory=config.project_root / "data/terra/images",
    )
    result = pipeline.run_pipeline(terra, ["F000"])
    assert result.succeeded == 1
    assert_old_result(config)
    assert (terra.output_directory / "F000.json").is_file()
    assert (terra.image_directory / "F000/image.png").is_file()
    assert parser.call_args.kwargs["model"] == terra.model
    assert parser.call_args.kwargs["cache"] == terra.cache_directory


def test_document_parser_passes_terra_to_all_three_stages(config, monkeypatch):
    model = "gpt-6.1-terra"
    cache = config.project_root / "data/terra/cache"
    blocks = Mock(return_value={"blocks": []})
    document = {"document_id": "F000", "blocks": []}
    diagrams = Mock(return_value=document)
    captions = Mock()
    monkeypatch.setattr(document_parser, "parse_blocks", blocks)
    monkeypatch.setattr(document_parser, "build_document", Mock(return_value=document))
    monkeypatch.setattr(document_parser, "convert_diagrams", diagrams)
    monkeypatch.setattr(document_parser, "apply_captions", captions)
    document_parser.parse_document(
        config.input_directory / "one.hwp",
        "F000",
        {},
        project_root=config.project_root,
        image_root=config.project_root / "data/terra/images",
        model=model,
        cache=cache,
    )
    for call in (blocks, diagrams, captions):
        assert call.call_args.kwargs["model"] == model
        assert call.call_args.kwargs["cache"] == cache


@pytest.mark.parametrize(
    "field", ["output_directory", "image_directory", "cache_directory"]
)
def test_terra_rejects_existing_luna_paths(config, parser, field):
    terra = replace(
        config,
        model="gpt-6.1-terra",
        cache_directory=config.project_root / "data/terra/cache",
        output_directory=config.project_root / "data/terra/parsed",
        image_directory=config.project_root / "data/terra/images",
    )
    old_paths = {
        "output_directory": config.output_directory,
        "image_directory": config.image_directory,
        "cache_directory": config.project_root / "data/processed/llm_sections",
    }
    with pytest.raises(ValueError, match="기존 파싱 경로"):
        pipeline.run_pipeline(replace(terra, **{field: old_paths[field]}))
    parser.assert_not_called()


@pytest.mark.parametrize("failure", [None, "caption", "wmf"])
def test_image_conversion_and_caption_share_document_commit(
    config, monkeypatch, caplog, failure
):
    config = replace(
        config,
        headings="rule",
        diagrams=False,
        image_directory=config.project_root / "custom/images",
    )
    seed_old_result(config)

    def extract(path, folder, did):
        folder.mkdir(parents=True)
        name = "a.wmf" if failure == "wmf" and did == "F000" else "a.bmp"
        if name.endswith(".wmf"):
            (folder / name).write_bytes(b"wmf")
        else:
            Image.new("RGB", (3, 2), "red").save(folder / name)
        if did == "F000" and name == "a.bmp":
            (folder / "b.bmp").write_bytes((folder / name).read_bytes())
            return [
                {"type": "text", "text": "문서의 a.bmp 설명 [그림: a.bmp]"},
                {"type": "image", "name": "b.bmp", "file": "b.bmp"},
            ]
        return [
            {"type": "text", "text": f"문서의 a.bmp 설명 [그림: {name}]"},
            {"type": "image", "name": name, "file": name},
        ]

    def request(task, block_id, *args, image, **kwargs):
        assert image().startswith(b"\x89PNG")
        if failure == "caption" and block_id.startswith("F000"):
            raise RuntimeError("캡션 실패")
        log_event(
            "src.parsing.model_requests",
            "token_usage",
            usage={"input_tokens": 2, "output_tokens": 1, "total_tokens": 3},
        )
        return {
            "answer": {
                "generated_image_caption": "구성도"
                if block_id.startswith("F000")
                else ""
            }
        }

    monkeypatch.setattr(document_parser, "extract_olefile", extract)
    monkeypatch.setattr(
        "src.parsing.document_parser.read_pdf",
        lambda path, folder, did: nullcontext(
            PdfSource([], extract(path, folder, did), {}, [])
        ),
    )
    monkeypatch.setattr(image_captions, "request_structured_response", request)
    if failure == "wmf":
        monkeypatch.setattr(
            "src.parsing.images.conversion.draw_wmf",
            Mock(side_effect=RuntimeError("Windows 필요")),
        )
    caplog.set_level("INFO", logger="src.parsing")
    result = pipeline.run_pipeline(config)
    assert result.failed == int(failure is not None)
    if failure:
        assert_old_result(config)
    else:
        doc = json.loads(
            (config.output_directory / "F000.json").read_text(encoding="utf-8")
        )
        text, image = doc["blocks"]
        assert text["content"] == "문서의 a.bmp 설명 [그림: a.png]"
        assert image["content"] == "a.png"
        assert image["position"]["image_path"] == "custom/images/F000/a.png"
        assert image["attributes"]["generated_image_caption"] == "구성도"
        assert (config.image_directory / "F000/a.png").is_file()
        assert sorted(f.name for f in (config.image_directory / "F000").iterdir()) == [
            "a.png"
        ]
    other = json.loads(
        (config.output_directory / "F001.json").read_text(encoding="utf-8")
    )
    assert other["blocks"][-1]["attributes"]["generated_image_caption"] == ""
    records = [r for r in caplog.records if hasattr(r, "event_payload")]
    completed = next(
        r for r in records if r.event_payload["event"] == "parsing_run_completed"
    )
    assert completed.event_payload["total_tokens"] == 3 * result.succeeded
    assert all(
        r.run_id == completed.run_id
        for r in records
        if r.event_payload["event"] == "parsing_image_caption_completed"
    )


def test_pdf_rerun_replaces_only_validated_results(config, parser):
    target = config.output_directory / "F001.json"
    images = config.image_directory / "F001"
    assert pipeline.run_pipeline(config, ["F001"]).succeeded == 1
    (images / "old.png").write_bytes(b"old image")
    assert pipeline.run_pipeline(config, ["F001"]).succeeded == 1
    assert not (images / "old.png").exists()
    previous = target.read_bytes()
    parser.side_effect = ValueError("추출 실패")
    assert pipeline.run_pipeline(config, ["F001"]).failed == 1
    assert target.read_bytes() == previous
    assert (images / "image.png").read_bytes() == b"new image"
