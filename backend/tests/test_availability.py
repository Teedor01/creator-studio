import pytest

from app.crynux import availability, builders
from app.crynux.catalog import _model_entry, documented_models
from app.schemas import ImageGenRequest, VideoGenRequest


class FakeInputs:
    def image_url(self, ref): return "data:image/png;base64,AAAA"
    def video_url(self, ref): return "data:video/mp4;base64,AAAA"
    def audio_url(self, ref): return "data:audio/wav;base64,AAAA"


@pytest.mark.parametrize("model", ["gpt-image-2.5-flare", "GPT-Image-2.5-Flare", " gpt-image-2.5-flare ", "openai/gpt-image-2.5-flare", "gpt-image-2.5-flare-2026-09-08"])
def test_flare_ids_are_unsupported(model):
    assert availability.unsupported_reason(model) and "huggingface model not found" in availability.unsupported_reason(model)
    with pytest.raises(ValueError) as exc:
        availability.check_model_supported(model)
    assert exc.value.code == "model_unsupported" and exc.value.field == "model" and "not available on Crynux" in str(exc.value)
    assert "never switches" in exc.value.hint


@pytest.mark.parametrize("model", [
    "Qwen/Qwen-Image-2.1", "Tongyi-MAI/Z-Image-Turbo", "black-forest-labs/FLUX.2-klein-4B", "Wan-AI/Wan2.2-TI2V-5B-Diffusers",
    "Lightricks/LTX-Video-0.9.8", "gpt-image-2.5-sunburst", "", None,
])
def test_other_models_are_not_affected(model):
    assert availability.unsupported_reason(model) is None
    availability.check_model_supported(model)


def test_catalog_entries_carry_the_flag_even_when_a_catalog_lists_the_model():
    assert _model_entry("image", "gpt-image-2.5-flare", [{}], "live")["unsupported_reason"]
    assert _model_entry("image", "Qwen/Qwen-Image-2.1", [{}], "live")["unsupported_reason"] is None
    assert all(m["unsupported_reason"] is None for k in ("image", "video") for m in documented_models(k))


def test_builders_refuse_the_model_and_do_not_swap_it():
    with pytest.raises(ValueError, match="not available on Crynux"):
        builders.build_image_task(ImageGenRequest(prompt="x", model="gpt-image-2.5-flare"), FakeInputs(), {"dtype": "bfloat16"}, "3.8.0")
    with pytest.raises(ValueError, match="not available on Crynux"):
        builders.build_video_task(VideoGenRequest(prompt="x", model="gpt-image-2.5-flare"), FakeInputs(), {"dtype": "bfloat16"}, "3.8.0")
