import io
import time

import pytest

from app import limits
from app.models import Media, Upload, new_id
from tests.conftest import KEY, MP4, jpeg_of_size, owner_id, png_bytes, png_of_size, wait_done

LIMIT = 1000


def upload(tc, data, name="a.png", ctype="image/png"):
    return tc.post("/api/uploads", files={"file": (name, io.BytesIO(data), ctype)})


def inject_upload(tc, size, kind_bytes=None):
    """Put an image of `size` bytes in the upload store while bypassing the upload endpoint (as if it got in some other way)."""
    ctx = tc.app.state.ctx
    data = kind_bytes or png_of_size(size)
    uid = new_id()
    rel = ctx.store.save_upload(uid, data, "image/png")
    with ctx.sessions() as s:
        s.add(Upload(id=uid, user_id=owner_id(tc), kind="image", filename=f"injected-{size}.png", rel_path=rel, mime="image/png", size_bytes=len(data), width=8, height=8))
        s.commit()
    return {"upload_id": uid}


def inject_creation_image(tc, size):
    """An earlier creation whose output image is `size` bytes."""
    ctx = tc.app.state.ctx
    from app.models import Generation
    gid = new_id()
    data = png_of_size(size)
    rel = ctx.store.save_media(gid, 0, data, "image/png")
    with ctx.sessions() as s:
        s.add(Generation(id=gid, user_id=owner_id(tc), kind="image", mode="t2i", prompt="old", model="m", status="completed", media_count=1, params={}))
        s.add(Media(generation_id=gid, user_id=owner_id(tc), idx=0, rel_path=rel, mime="image/png", size_bytes=len(data), width=8, height=8))
        s.commit()
    return {"generation_id": gid, "index": 0}


# ---- the exact boundary -----------------------------------------------------------------------
@pytest.mark.parametrize("size,ok", [(1000, True), (999, True), (500, True), (1001, False), (1024, False), (5000, False), (250_880, False)])
def test_png_boundary(client, fake, size, ok):
    data = png_of_size(size) if size <= 5000 else png_bytes((400, 400)) + b"\0" * (size - len(png_bytes((400, 400))))
    r = upload(client, data)
    if ok:
        assert r.status_code == 201 and r.json()["size_bytes"] == size
    else:
        e = r.json()["error"]
        assert r.status_code == 413 and e["code"] == "image_too_large" and e["category"] == "validation_error"
        assert e["details"] == {"size_bytes": size, "max_bytes": 1000, "filename": "a.png"} or e["details"]["size_bytes"] == size
        assert "Crynux allows a maximum of 1,000 bytes. Please choose a smaller image before continuing." in e["message"]
    assert fake.create_calls == 0                                              # an upload alone never calls Crynux


def test_message_matches_the_spec_wording(client):
    big = b"\x89PNG\r\n\x1a\n" + b"\0" * (250_880 - 8)
    r = upload(client, png_bytes((300, 300)) + b"\0" * (250_880 - len(png_bytes((300, 300)))))
    assert r.json()["error"]["message"] == "This image is 245 KB (250,880 bytes). Crynux allows a maximum of 1,000 bytes. Please choose a smaller image before continuing."
    assert upload(client, png_of_size(1001)).json()["error"]["message"] == "This image is 1,001 bytes. Crynux allows a maximum of 1,000 bytes. Please choose a smaller image before continuing."


@pytest.mark.parametrize("size,ok", [(1000, True), (1001, False)])
def test_jpeg_boundary(client, size, ok):
    r = upload(client, jpeg_of_size(size), "a.jpg", "image/jpeg")
    assert (r.status_code == 201) is ok and (ok or r.json()["error"]["code"] == "image_too_large")


# ---- the real bytes decide, not the name or the declared type ---------------------------------
def test_a_big_image_cannot_hide_behind_a_text_name_and_type(client):
    r = upload(client, png_of_size(5000), "tiny.txt", "text/plain")
    assert r.status_code == 413 and r.json()["error"]["code"] == "image_too_large"


def test_a_small_image_is_accepted_whatever_it_is_called(client):
    r = upload(client, png_of_size(900), "notes.txt", "text/plain")
    assert r.status_code == 201 and r.json()["kind"] == "image" and r.json()["mime"] == "image/png"


def test_garbage_declared_as_an_image_is_rejected_as_not_an_image(client):
    small = upload(client, b"just some text, not an image", "x.png", "image/png")
    assert small.status_code == 422 and small.json()["error"]["code"] == "unsupported_file"
    big = upload(client, b"\xff\xd8\xff" + b"garbage" * 500, "x.jpg", "image/jpeg")
    assert big.status_code == 422 and "not a valid image" in big.json()["error"]["message"]


def test_the_limit_applies_to_images_only(client):
    assert upload(client, MP4 + b"\0" * 5000, "clip.mp4", "video/mp4").status_code == 201
    wav = b"RIFF\x24\x08\x00\x00WAVEfmt " + b"\0" * 3000
    assert upload(client, wav, "tone.wav", "audio/wav").status_code == 201


def test_empty_file(client):
    r = upload(client, b"", "empty.png")
    assert r.status_code == 422 and r.json()["error"]["code"] == "empty_file" and "empty" in r.json()["error"]["message"]


def test_images_are_stored_exactly_as_uploaded(client):
    data = png_of_size(1000)
    up = upload(client, data).json()
    assert client.get(up["url"]).content == data


def test_the_limit_is_one_shared_value_and_configurable(client, monkeypatch):
    assert limits.MAX_IMAGE_BYTES == 1000 and client.get("/api/config/status").json()["max_image_bytes"] == 1000
    monkeypatch.setattr(limits, "MAX_IMAGE_BYTES", 2000)
    assert upload(client, png_of_size(1500)).status_code == 201
    r = upload(client, png_of_size(2001))
    assert r.status_code == 413 and "maximum of 2,000 bytes" in r.json()["error"]["message"]


# ---- every workflow enforces the same limit, and a rejection never reaches Crynux --------------
def _workflows():
    img = lambda tc, ref: ("/api/generations/images", {"prompt": "p", "model": "m", "references": [ref]}, "reference image")
    return {
        "image-edit": img,
        "image-edit-with-strength": lambda tc, ref: ("/api/generations/images", {"prompt": "p", "model": "m", "references": [ref], "strength": 0.5}, "reference image"),
        "image-edit-second-reference": lambda tc, ref: ("/api/generations/images", {"prompt": "p", "model": "m", "references": [inject_upload(tc, 800), ref]}, "reference image 2"),
        "video-image-to-video": lambda tc, ref: ("/api/generations/videos", {"prompt": "p", "model": "m", "image": ref}, "source image"),
        "image-to-video-endpoint": lambda tc, ref: ("/api/generations/image-to-video", {"prompt": "p", "model": "m", "image": ref}, "source image"),
        "first-frame": lambda tc, ref: ("/api/generations/videos", {"prompt": "p", "model": "m", "image": ref, "last_image": inject_upload(tc, 800)}, "first frame"),
        "last-frame": lambda tc, ref: ("/api/generations/videos", {"prompt": "p", "model": "m", "image": inject_upload(tc, 800), "last_image": ref}, "last frame"),
        "keyframe": lambda tc, ref: ("/api/generations/videos", {"prompt": "p", "model": "m", "keyframes": [{"image": ref, "frame_index": 0}]}, "keyframe image 1"),
        "second-keyframe": lambda tc, ref: ("/api/generations/videos", {"prompt": "p", "model": "m", "keyframes": [{"image": inject_upload(tc, 800), "frame_index": 0}, {"image": ref, "frame_index": -1}]}, "keyframe image 2"),
        "image-reference": lambda tc, ref: ("/api/generations/videos", {"prompt": "p", "model": "m", "references": [{"type": "image", "media": ref}]}, "reference 1 (image)"),
        "character-image": lambda tc, ref: ("/api/generations/videos", {"prompt": "p", "model": "m", "image": ref, "animate": {"mode": "animate"}}, "character image"),
        "audio-driven-image": lambda tc, ref: ("/api/generations/videos", {"prompt": "p", "model": "m", "image": ref, "audio": _audio(tc)}, "source image"),
    }


def _audio(tc):
    r = upload(tc, b"RIFF\x24\x08\x00\x00WAVEfmt " + b"\0" * 200, "t.wav", "audio/wav")
    return {"upload_id": r.json()["id"]}


@pytest.mark.parametrize("name", list(_workflows()))
@pytest.mark.parametrize("source", ["upload", "creation"])
def test_every_workflow_rejects_an_oversized_image_before_crynux(client, fake, name, source):
    make = inject_upload if source == "upload" else inject_creation_image
    path, body, label = _workflows()[name](client, make(client, LIMIT + 1))
    before = client.get("/api/generations").json()["total"]                       # an injected source creation is not a job
    r = client.post(path, json=body)
    e = r.json()["error"]
    assert r.status_code == 422, r.text
    assert e["code"] == "image_too_large" and e["category"] == "validation_error"
    assert f"The {label}" in e["message"] and "1,001 bytes" in e["message"] and "maximum of 1,000 bytes" in e["message"]
    assert fake.create_calls == 0 and not fake.tasks                              # nothing was ever sent to Crynux
    assert client.get("/api/generations").json()["total"] == before               # and no job was even created


@pytest.mark.parametrize("name", list(_workflows()))
def test_every_workflow_accepts_an_image_of_exactly_the_limit(client, fake, name):
    path, body, _ = _workflows()[name](client, inject_upload(client, LIMIT))
    r = client.post(path, json=body)
    assert r.status_code == 202, r.text
    g = wait_done(client, r.json()["id"])
    assert g["status"] == "completed" and fake.create_calls == 1


def test_a_failed_validation_does_not_poison_later_requests(client, fake):
    path, body, _ = _workflows()["image-edit"](client, inject_upload(client, 1001))
    assert client.post(path, json=body).status_code == 422
    path, body, _ = _workflows()["image-edit"](client, inject_upload(client, 1000))
    assert client.post(path, json=body).status_code == 202 and fake.create_calls <= 1


def test_the_job_layer_rechecks_the_real_file_even_if_the_request_check_is_bypassed(client, fake, monkeypatch):
    """If an oversized image got past the request-time check (or the stored file grew), the job still refuses to send it."""
    from app.services.generations import GenerationService
    ref = inject_upload(client, LIMIT)
    ctx = client.app.state.ctx
    with ctx.sessions() as s:
        path = ctx.store.path(s.get(Upload, ref["upload_id"]).rel_path)
    path.write_bytes(png_of_size(2000))                                           # the stored file grew behind our back
    monkeypatch.setattr(GenerationService, "_check_ref", lambda *a, **k: None)    # simulate the earlier checks being bypassed
    r = client.post("/api/generations/images", json={"prompt": "p", "model": "m", "references": [ref]})
    assert r.status_code == 202
    g = wait_done(client, r.json()["id"])
    assert g["status"] == "failed" and "2,000 bytes" in g["error_message"] and "maximum of 1,000 bytes" in g["error_message"]
    assert g["error_info"]["stage"] == "input" and g["error_info"]["category"] == "validation_error" and fake.create_calls == 0


def test_regenerating_rechecks_the_limit(client, fake, monkeypatch):
    path, body, _ = _workflows()["image-edit"](client, inject_upload(client, 900))
    gid = wait_done(client, client.post(path, json=body).json()["id"])["id"]
    monkeypatch.setattr(limits, "MAX_IMAGE_BYTES", 500)                           # the limit is tightened later
    r = client.post(f"/api/generations/{gid}/regenerate", json={})
    assert r.status_code == 422 and "maximum of 500 bytes" in r.json()["error"]["message"] and fake.create_calls == 1
