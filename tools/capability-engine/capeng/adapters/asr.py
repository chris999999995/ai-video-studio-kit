"""语音转写适配器。统一输出：

{"language": "zh", "segments": [{"start", "end", "text", "words": [{"w", "s", "e"}]}]}

今天实现 mlx_whisper（Apple 芯片 GPU）。whisperx 为预留接口，换实现不影响视频插件。
"""
from __future__ import annotations

from pathlib import Path


class ASR:
    name = "base"

    def transcribe(self, wav: Path, language: str | None = None, prompt: str | None = None) -> dict:
        raise NotImplementedError

    def version(self) -> str:
        return self.name


class MlxWhisperASR(ASR):
    name = "mlx_whisper"

    def __init__(self, model: str):
        self.model = model

    def version(self) -> str:
        try:
            from importlib.metadata import version
            return f"mlx-whisper {version('mlx-whisper')} · {self.model}"
        except Exception:
            return f"mlx-whisper · {self.model}"

    def transcribe(self, wav: Path, language: str | None = None, prompt: str | None = None) -> dict:
        import mlx_whisper  # 延迟导入：图文、巡检用不到它

        r = mlx_whisper.transcribe(
            str(wav), path_or_hf_repo=self.model, word_timestamps=True,
            language=language, initial_prompt=prompt, condition_on_previous_text=False,
            verbose=None,
        )
        segs = []
        for s in r.get("segments", []):
            words = [{"w": w.get("word", ""), "s": float(w["start"]), "e": float(w["end"])}
                     for w in s.get("words", []) if w.get("word", "").strip()]
            segs.append({"start": float(s["start"]), "end": float(s["end"]),
                         "text": s.get("text", "").strip(), "words": words})
        return {"language": r.get("language", language), "segments": segs}


class WhisperXASR(ASR):
    """预留：WhisperX（wav2vec2 强制对齐，逐词更准，依赖 torch，较重）。"""
    name = "whisperx"

    def __init__(self, model: str):
        self.model = model

    def transcribe(self, wav: Path, language: str | None = None, prompt: str | None = None) -> dict:
        raise NotImplementedError("whisperx 适配器是预留接口，今天未实现；engine.yaml 里 asr.adapter 用 mlx_whisper")


def get_asr(settings) -> ASR:
    adapter = settings.get("asr.adapter", "mlx_whisper")
    model = settings.get("asr.model", "mlx-community/whisper-large-v3-turbo")
    if adapter == "mlx_whisper":
        return MlxWhisperASR(model)
    if adapter == "whisperx":
        return WhisperXASR(model)
    raise ValueError(f"未知转写适配器：{adapter}")
