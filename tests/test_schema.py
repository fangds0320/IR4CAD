import json
import pytest
from pydantic import ValidationError
from ir4cad.schema import CADDocument


def example():
    return json.loads(
        (
            __import__("pathlib").Path(__file__).resolve().parents[1] / "examples" / "plate_hole.ir.json"
        ).read_text()
    )


def test_example_is_valid():
    assert CADDocument.model_validate(example()).outputs == ["hole"]


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d["operations"][0]["frame"].update(normal=[2, 0, 0]),
        lambda d: d["operations"][1].update(profile="missing"),
        lambda d: d["operations"][1].update(id="base_sketch"),
        lambda d: d["operations"][0]["loops"][0]["curves"][0].update(end=[123, 123]),
        lambda d: d["operations"][1].update(extra_backend_code="arbitrary"),
    ],
)
def test_invalid_ir_fails_closed(mutation):
    data = example()
    mutation(data)
    with pytest.raises(ValidationError):
        CADDocument.model_validate(data)
