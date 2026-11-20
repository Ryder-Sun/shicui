# -*- coding: utf-8 -*-
"""ZGCI Hub 客户端: LLM (glm) + ASR (qwen-asr)。

注意: hub.zgci.org 证书有 TLS 协商问题, 全部请求 verify=False。
"""
import contextlib
import json
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

from .config import ASR_CHUNK_RETRY, ASR_CHUNK_SEC, ASR_MIN_CHARS_PER_SEC, zgci_api_key


# The hub can process several jobs, but a burst of long reasoning requests
# makes responses stall or truncate before the JSON body is emitted.
_CHAT_CONCURRENCY = threading.BoundedSemaphore(2)


class ZGCIError(RuntimeError):
    pass


class ZGCI:
    def __init__(self, base: str, key: str, llm_model: str, asr_model: str):
        self.base = base.rstrip("/")
        self.key = key
        self.llm_model = llm_model
        self.asr_model = asr_model
        self.session = self._new_session()
        # 真实用量累积器：一次任务内所有 chat / ASR 调用共享，任务结束时读出计费。
        # ASR 端点不返回 usage，按音频秒数单独累计（见 transcribe_adaptive）。
        self.usage = {
            "llm_calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "reasoning_tokens": 0,
            "asr_seconds": 0.0,
            "asr_calls": 0,
        }

    def _new_session(self) -> requests.Session:
        session = requests.Session()
        session.trust_env = False
        session.verify = False
        # hub.zgci.org occasionally closes reused TLS upload connections.
        session.headers.update({"Authorization": f"Bearer {self.key}", "Connection": "close"})
        return session

    def _reset_session(self) -> None:
        # Closing the pool forces a fresh TLS connection while preserving the
        # session object so callers and tests can replace its transport.
        self.session.close()

    # ---------------------------------------------------------------- LLM

    def chat(
        self,
        messages: List[Dict],
        temperature: float = 0.3,
        max_tokens: int = 8192,
        retries: int = 3,
    ) -> str:
        payload = {
            "model": self.llm_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
            # Structured extraction does not need a long hidden chain of
            # thought; keeping it low leaves the budget for the JSON payload.
            "reasoning_effort": "low",
            # GLM may spend most of its budget in reasoning_content before
            # emitting the requested object.  Enforce a JSON response so the
            # visible content cannot be replaced by prose or a code fence.
            "response_format": {"type": "json_object"},
        }
        last_err = None
        for attempt in range(1, retries + 1):
            try:
                with _CHAT_CONCURRENCY:
                    r = self.session.post(
                        f"{self.base}/v1/chat/completions",
                        json=payload,
                        timeout=600,
                    )
                if r.status_code != 200:
                    raise ZGCIError(f"HTTP {r.status_code}: {r.text[:300]}")
                data = r.json()
                # 累积真实 token 用量（用量统计失败绝不能影响主流程）
                with contextlib.suppress(Exception):
                    u = data.get("usage") or {}
                    self.usage["llm_calls"] += 1
                    self.usage["prompt_tokens"] += int(u.get("prompt_tokens") or 0)
                    self.usage["completion_tokens"] += int(u.get("completion_tokens") or 0)
                    self.usage["total_tokens"] += int(u.get("total_tokens") or 0)
                    self.usage["reasoning_tokens"] += int(
                        (u.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)
                choice = data["choices"][0]
                message = choice["message"]
                content = message.get("content") or ""
                if not content and choice.get("finish_reason") == "length":
                    raise ZGCIError("LLM 输出达到长度上限，未生成 JSON")
                return content or ""
            except (requests.RequestException, ZGCIError, KeyError, json.JSONDecodeError) as e:
                last_err = e
                if isinstance(e, requests.RequestException):
                    self._reset_session()
                time.sleep(2 * attempt)
        raise ZGCIError(f"chat 调用失败({self.llm_model}): {last_err}")

    # ---------------------------------------------------------------- ASR

    def _asr_request(self, path: Path, field: str = "file") -> str:
        with open(path, "rb") as f:
            files = {field: (path.name, f, "audio/wav")}
            data = {"model": self.asr_model}
            r = self.session.post(
                f"{self.base}/v1/audio/transcriptions",
                files=files,
                data=data,
                timeout=600,
            )
        if r.status_code != 200:
            raise ZGCIError(f"HTTP {r.status_code}: {r.text[:300]}")
        return self._extract_text(r.json())

    @staticmethod
    def _extract_text(d) -> str:
        """兼容 OpenAI 风格 {text} / segments 列表 / 其他变体。"""
        if isinstance(d, str):
            return d
        t = d.get("text") if isinstance(d, dict) else None
        if isinstance(t, str):
            return t
        if isinstance(t, list):
            return "".join(s.get("text", "") if isinstance(s, dict) else str(s) for s in t)
        if isinstance(d, dict):
            res = d.get("results")
            if isinstance(res, dict) and isinstance(res.get("text"), str):
                return res["text"]
        return ""

    def _asr_with_retry(self, path: Path) -> str:
        last_err = None
        field_try = ["file", "audio"]
        for attempt in range(1, ASR_CHUNK_RETRY + 1):
            for field in field_try:
                try:
                    return self._asr_request(path, field)
                except (requests.RequestException, ZGCIError, ValueError) as e:
                    last_err = e
                    if isinstance(e, requests.RequestException):
                        self._reset_session()
                    # 参数名错误就换 field, 其他错误重试同一 field
                    if "HTTP 400" in str(e) or "HTTP 422" in str(e):
                        continue
                    break
            time.sleep(2 * attempt)
        raise ZGCIError(f"ASR 请求失败({path.name}): {last_err}")

    # ---------------------------------------------------------------- 转写

    def transcribe_adaptive(self, wav: Path, duration: float, progress=None) -> Tuple[str, str]:
        """短音频整段转写，长音频按 30s 分段。返回 (全文, 模式)。

        qwen-asr 单次约 30s/2048 token 上限。整段尝试可能被静默截断,
        用「最低字数密度」做合理性校验: 中文口播通常 2~4 字/秒。
        """
        # 1) 整段尝试
        if 0 < duration <= ASR_CHUNK_SEC + 5:
            try:
                text = self._asr_with_retry(wav)
                self.usage["asr_calls"] += 1
                self.usage["asr_seconds"] += float(duration)
                text = text.strip()
                if text and len(text) >= duration * ASR_MIN_CHARS_PER_SEC:
                    return text, "整段一次过"
                if text and duration <= ASR_CHUNK_SEC + 5:
                    return text, "整段一次过"
                if text:
                    print(f"  [ASR] 整段结果可疑({len(text)}字 / {int(duration)}s), 降级分段转写")
            except ZGCIError as e:
                print(f"  [ASR] 整段请求失败, 降级分段: {str(e)[:160]}")

        # 2) 分段转写
        from .audio import chunk_audio, fmt_ts

        chunk_dir = wav.parent / f"{wav.stem}_chunks"
        chunks = chunk_audio(wav, chunk_dir, ASR_CHUNK_SEC)
        if not chunks:
            raise ZGCIError("音频切分为空")
        parts: List[str] = []
        for i, c in enumerate(chunks):
            if progress:
                progress(i, len(chunks))
            offset = i * ASR_CHUNK_SEC
            try:
                t = self._asr_with_retry(c).strip()
                self.usage["asr_calls"] += 1
                self.usage["asr_seconds"] += float(ASR_CHUNK_SEC)
            except ZGCIError as e:
                raise ZGCIError(f"第{i + 1}/{len(chunks)}段音频转写失败，请重新处理：{e}") from e
            if t:
                parts.append(f"[{fmt_ts(offset)}] {t}")
            time.sleep(0.5)
        if progress:
            progress(len(chunks), len(chunks))
        if not parts:
            raise ZGCIError("未识别到语音内容，请检查视频音轨后重试")
        return "\n".join(parts), f"{len(chunks)}段×{ASR_CHUNK_SEC}s"
