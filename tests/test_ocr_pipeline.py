import pytest
from pathlib import Path
from app.services.ocr_pipeline import OcrPipeline, normalize_code


def test_normalize_code():
    assert normalize_code("GB/T 12345-2020") == "GB-T-12345-2020"
    assert normalize_code("GB/T 12345.1-2020") == "GB-T-12345.1-2020"


def test_pipeline_init():
    pipeline = OcrPipeline()
    assert pipeline is not None
