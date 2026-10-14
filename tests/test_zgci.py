from pathlib import Path
import pytest
import requests
from app.zgci import ZGCI, ZGCIError
from app import zgci as module


def client():
    return ZGCI("https://test.invalid", "test", "glm", "asr")


def test_transport_error_retries_and_reopens_audio(monkeypatch, tmp_path):
    z = client()
    wav = tmp_path / "audio.wav"
    wav.write_bytes(b"audio")
    calls = []
    class Response:
        status_code = 200
        def json(self):
            return {"text": "真实转写"}
    def post(url, **kwargs):
        calls.append(kwargs["files"]["file"][1].read())
        if len(calls) == 1:
            raise requests.exceptions.SSLError("EOF")
        return Response()
    monkeypatch.setattr(z.session, "post", post)
    monkeypatch.setattr(module.time, "sleep", lambda _: None)
    assert z._asr_with_retry(wav) == "真实转写"
    assert calls == [b"audio", b"audio"]
    assert not z.session.trust_env


def test_chat_requests_json_and_ignores_reasoning_content(monkeypatch):
    z = client()
    calls = []

    class Response:
        status_code = 200

        def json(self):
            return {"choices": [{"finish_reason": "stop", "message": {
                "content": '{"ok":true}',
                "reasoning_content": "内部推理不应被当作结果",
            }}]}

    def post(url, **kwargs):
        calls.append(kwargs["json"])
        return Response()

    monkeypatch.setattr(z.session, "post", post)
    assert z.chat([{"role": "user", "content": "测试"}], max_tokens=100) == '{"ok":true}'
    assert calls[0]["response_format"] == {"type": "json_object"}


def test_long_audio_is_timestamped_and_progress_reported(monkeypatch, tmp_path):
    z = client()
    chunks = [tmp_path / "chunk_0000.wav", tmp_path / "chunk_0001.wav"]
    monkeypatch.setattr("app.audio.chunk_audio", lambda *args: chunks)
    monkeypatch.setattr(z, "_asr_with_retry", lambda path: "第一个内容" if path == chunks[0] else "第二个内容")
    monkeypatch.setattr(module.time, "sleep", lambda _: None)
    progress = []
    text, mode = z.transcribe_adaptive(tmp_path / "full.wav", 60, progress=lambda done, count: progress.append((done, count)))
    assert text == "[0:00] 第一个内容\n[0:30] 第二个内容"
    assert progress == [(0, 2), (1, 2), (2, 2)]


def test_missing_segment_never_produces_partial_report(monkeypatch, tmp_path):
    z = client()
    chunks = [tmp_path / "chunk_0000.wav", tmp_path / "chunk_0001.wav"]
    monkeypatch.setattr("app.audio.chunk_audio", lambda *args: chunks)
    def request(path):
        if path == chunks[1]:
            raise ZGCIError("连接中断")
        return "有效内容"
    monkeypatch.setattr(z, "_asr_with_retry", request)
    monkeypatch.setattr(module.time, "sleep", lambda _: None)
    with pytest.raises(ZGCIError, match="第2/2段"):
        z.transcribe_adaptive(tmp_path / "full.wav", 60)
