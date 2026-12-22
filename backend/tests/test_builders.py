import pytest

from app.crynux import builders
from app.schemas import ImageGenRequest, MediaRef, VideoGenRequest, KeyframeIn, ReferenceIn, AnimateIn


class FakeInputs:
    def image_url(self, ref): return "data:image/png;base64,AAAA"
    def video_url(self, ref): return "data:video/mp4;base64,AAAA"
    def audio_url(self, ref): return "data:audio/wav;base64,AAAA"


REF = MediaRef(upload_id="u1")


def test_image_payload_matches_docs_shape():
    req = ImageGenRequest(prompt="a cup", model="Qwen/Qwen-Image-2.1", width=1010, height=1010, seed=7)
    variant = {"dtype": "bfloat16", "min_vram": 24, "task_defaults": {"steps": 8}, "quantization_config": {"quant_method": "bitsandbytes"}}
    built = builders.build_image_task(req, FakeInputs(), variant, "3.8.0")
    a = built.task_args
    assert built.task_type == 0 and built.min_vram == 24 and built.mode == "t2i"
    assert a["base_model"] == {"name": "Qwen/Qwen-Image-2.1", "revision": None}
    assert a["task_config"] == {"image_width": 1008, "image_height": 1008, "steps": 8, "seed": 7, "num_images_per_prompt": 1}
    assert a["quantization_config"]["quant_method"] == "bitsandbytes" and "images" not in a


def test_image_edit_includes_images():
    req = ImageGenRequest(prompt="x", model="m", references=[REF, REF])
    built = builders.build_image_task(req, FakeInputs(), {}, "3.8.0")
    assert built.mode == "edit" and len(built.task_args["images"]) == 2 and built.task_args["dtype"] == "bfloat16"


def test_video_modes_follow_doc_priority():
    assert builders.video_mode(VideoGenRequest(model="m", prompt="p")) == "t2v"
    assert builders.video_mode(VideoGenRequest(model="m", image=REF)) == "i2v"
    assert builders.video_mode(VideoGenRequest(model="m", image=REF, last_image=REF)) == "flf2v"
    assert builders.video_mode(VideoGenRequest(model="m", image=REF, audio=REF)) == "a2v"
    assert builders.video_mode(VideoGenRequest(model="m", keyframes=[KeyframeIn(image=REF)])) == "keyframes"
    assert builders.video_mode(VideoGenRequest(model="m", references=[ReferenceIn(type="image", media=REF)])) == "r2v"
    assert builders.video_mode(VideoGenRequest(model="m", prompt="p", video=REF)) == "v2v"
    assert builders.video_mode(VideoGenRequest(model="m", prompt="p", animate=AnimateIn())) == "animate"


@pytest.mark.parametrize("kwargs,msg", [
    (dict(), "prompt"),
    (dict(prompt="p", keyframes=[KeyframeIn(image=REF)], image=REF), "Keyframes"),
    (dict(prompt="p", last_image=REF), "first frame"),
    (dict(prompt="p", mask_video=REF), "mask"),
    (dict(prompt="p", audio=REF), "Audio"),
    (dict(prompt="p", pipeline_args={"width": 1}), "reserved"),
    (dict(prompt="p", animate=AnimateIn(mode="replace")), "replacement"),
])
def test_invalid_video_combinations(kwargs, msg):
    with pytest.raises(ValueError, match=msg):
        builders.validate_video_request(VideoGenRequest(model="m", **kwargs))


def test_video_payload_and_frames():
    req = VideoGenRequest(model="Wan-AI/Wan2.2-TI2V-5B-Diffusers", prompt="dog", image=REF, duration_seconds=2, fps=24, seed=1, width=833, height=481)
    variant = {"dtype": "bfloat16", "task_defaults": {"steps": 20, "guidance_scale": 5.0}}
    built = builders.build_video_task(req, FakeInputs(), variant, "3.8.0")
    cfg = built.task_args["task_config"]
    assert built.task_type == 3 and built.mode == "i2v"
    assert cfg["num_frames"] == 49 and cfg["fps"] == 24 and cfg["steps"] == 20 and cfg["width"] == 832 and cfg["height"] == 480
    assert built.task_args["image"].startswith("data:image/")
    assert builders.frames_for(5, 16) == 81


def test_redact_hides_data_urls():
    out = builders.redact({"image": "data:image/png;base64," + "A" * 500, "n": 1})
    assert "AAAA" not in str(out) and out["n"] == 1


# ---- dtype ------------------------------------------------------------------
# Crynux runs tasks with float16, bfloat16 or float32. "auto" is only resolved when the model's loaded-models
# row has a dtype, otherwise the task is rejected ("invalid execution configuration: dtype must be ...").
def _image(variant, model="gpt-image-2.5-sunburst"):
    return builders.build_image_task(ImageGenRequest(prompt="a red balloon", model=model, seed=1), FakeInputs(), variant, "3.8.0")


def _video(variant, model="Wan-AI/Wan2.2-TI2V-5B-Diffusers"):
    return builders.build_video_task(VideoGenRequest(prompt="a dog", model=model, seed=1), FakeInputs(), variant, "3.8.0")


@pytest.mark.parametrize("build", [_image, _video])
@pytest.mark.parametrize("variant", [{}, {"dtype": None}, {"dtype": ""}, {"dtype": "auto"}, {"dtype": "AUTO"}])
def test_missing_or_auto_dtype_is_replaced_by_a_supported_one(build, variant):
    assert build(variant).task_args["dtype"] == builders.DEFAULT_DTYPE == "bfloat16"


@pytest.mark.parametrize("build", [_image, _video])
@pytest.mark.parametrize("dtype", ["float16", "bfloat16", "float32"])
def test_configured_supported_dtype_is_kept_exactly(build, dtype):
    assert build({"dtype": dtype}).task_args["dtype"] == dtype      # model-specific configuration is never overridden


@pytest.mark.parametrize("build", [_image, _video])
@pytest.mark.parametrize("bad", ["fp8", "float64", "torch.bfloat16", "int8", 16, True])
def test_unsupported_dtype_is_rejected_locally_with_a_clear_message(build, bad):
    with pytest.raises(ValueError) as exc:
        build({"dtype": bad})
    e = exc.value
    assert e.code == "invalid_dtype" and e.field == "dtype"
    assert "float16, bfloat16 or float32" in str(e) and ("gpt-image-2.5-sunburst" in str(e) or "Wan-AI" in str(e))
    assert e.details["supported"] == ["float16", "bfloat16", "float32"]


@pytest.mark.parametrize("args", [{}, {"dtype": "auto"}, {"dtype": None}, {"dtype": "fp16"}])
def test_validate_task_args_catches_a_bad_payload_before_submission(args):
    with pytest.raises(ValueError, match="Unsupported dtype"):
        builders.validate_task_args({"base_model": {"name": "m"}, **args})


def test_validate_task_args_accepts_supported_dtypes():
    for d in builders.SUPPORTED_DTYPES:
        builders.validate_task_args({"dtype": d})


def test_documented_presets_keep_their_dtype():
    from app.crynux.catalog import DOC_PRESETS, _doc_variant
    for name, preset in DOC_PRESETS.items():
        build = _image if preset["kind"] == "image" else _video
        assert build(_doc_variant(preset), preset["id"]).task_args["dtype"] == preset["dtype"], name
