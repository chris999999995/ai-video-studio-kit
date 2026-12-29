"""Locally pinned Kokoro and sentence timing."""
from __future__ import annotations

import wave
from importlib.metadata import version
from pathlib import Path

from capeng.core.util import CmdError

from .cache import digest

RATE = 48000


class Kokoro:
    def __init__(self, model: Path, run: dict):
        self.path = model
        self.run = run
        self.model = None
        self.weights = None

    def key(self, voice: str) -> dict:
        if self.weights is None:
            files = [self.path / "config.json", *sorted(self.path.glob("*.safetensors"))]
            if len(files) < 2:
                raise CmdError(f"未找到 Kokoro 本地权重：{self.path}")
            self.weights = {p.name: digest(p) for p in files}
        voice_file = self.path / "voices" / f"{voice}.safetensors"
        packages = ("mlx", "mlx-audio", "misaki", "espeakng-loader", "phonemizer-fork")
        if voice.startswith(("a", "b")):
            packages += ("en-core-web-sm",)
        return {"weights": self.weights, "voice": digest(voice_file),
                "packages": {p: version(p) for p in packages}}

    def write(self, line: dict, destination: Path) -> None:
        import numpy as np
        from mlx_audio.audio_io import write
        from mlx_audio.tts.utils import load

        if self.model is None:
            self.model = load(self.path)
        self.run["tts_calls"] += 1
        segments = list(self.model.generate(line["text"], voice=line["voice"],
                                            lang_code=line["lang"], speed=line["speed"]))
        if not segments:
            raise CmdError(f"{line['id']} 没有合成音频")
        audio = np.concatenate([np.asarray(part.audio, dtype=np.float32) for part in segments])
        write(str(destination), audio, segments[0].sample_rate)


def schedule(line: dict, artifact: dict, shot: dict, fps: int) -> dict:
    with wave.open(artifact["path"]) as wav:
        duration = wav.getnframes() / wav.getframerate()
    offset = round(line["start"] * RATE)
    end = offset / RATE + duration
    if end > shot["duration"] + 1e-8:
        raise CmdError(f"{line['id']} 超出镜头 {line['shot']} 的槽长 {end - shot['duration']:.3f} 秒")
    return {"id": line["id"], "shot": line["shot"], "text": line["text"],
            "caption": line["caption"],
            "start": offset / RATE, "end": end, "offset_samples": offset,
            "shot_start": shot["start_frame"] / fps, "wav": artifact["path"]}
