"""Read-only VoiceStudio VoxCPM2 adapter for the saved audiobook narrator.

Run in the engine's Python 3.11 environment inside spoken-book-worker.
No application server, output files, downloads or disk-backed audio cache.
"""
from __future__ import annotations

from contextlib import closing
import fcntl
import hashlib
import importlib.util
import io
import re
from pathlib import Path
import sqlite3
from typing import Callable
import weakref

SUPPORT = Path.home() / "Library/Application Support"
ENGINE = SUPPORT / "VoiceStudio/runtime/project/backend/engines/voxcpm2_subprocess/main.py"
LOCK = Path.home() / ".cache/voicestudio/voxcpm2.lock"
SNAPSHOT = (Path.home() / ".cache/huggingface/hub/models--openbmb--VoxCPM2/snapshots"
            / "32279effe8c19989596f05d353d1447f51d9e915")


def _profile(reference, voice_hash):
    """Read only the selected profile, then keep the verified clip in memory."""
    if (reference.parent != SUPPORT / "OmniVoice/voices"
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}[.]wav", reference.name)
            or reference.is_symlink() or not reference.is_file()
            or not 0 < reference.stat().st_size <= 2**20):
        raise ValueError("Expected a saved WAV profile of up to 1 MiB")
    clip = reference.read_bytes()
    if hashlib.sha256(clip).hexdigest() != voice_hash:
        raise ValueError("The saved voice has changed")
    db = SUPPORT / "OmniVoice/omnivoice.db"
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        row = conn.execute("SELECT ref_text FROM voice_profiles WHERE id=?", (reference.stem,)).fetchone()
    if not row or not isinstance(row[0], str) or not row[0].strip():
        raise ValueError("Missing voice transcript")
    return clip, row[0].strip()


def _pair(samples, width, encode, pad):
    """Align references at the start and continuation prompts at the end."""
    missing = -len(samples) % width
    if not missing:
        features = encode(samples)
        return features, features
    return encode(pad(samples, (0, missing))), encode(pad(samples, (missing, 0)))


def _prompt(model, clip, transcript):
    """Use soundfile and soxr directly to avoid disk caches in the read-only worker."""
    import numpy as np
    import soundfile as sf
    import soxr
    import torch

    with sf.SoundFile(io.BytesIO(clip)) as source:
        if (source.format != "WAV" or source.channels not in (1, 2)
                or not 8000 <= source.samplerate <= 192000
                or not 0 < source.frames <= 30 * source.samplerate):
            raise ValueError("Expected a mono or stereo WAV of up to 30 s")
        rate = source.samplerate
        audio = source.read(dtype="float32", always_2d=True).mean(axis=1)
    if not np.isfinite(audio).all() or not np.any(audio):
        raise ValueError("Invalid voice sample")
    target = model._encode_sample_rate
    if rate != target:
        expected = (len(audio) * target + rate - 1) // rate
        audio = soxr.resample(audio, rate, target, quality="HQ")[:expected]
        if len(audio) < expected:
            audio = np.pad(audio, (0, expected - len(audio)))

    def encode(samples):
        signal = torch.from_numpy(samples).unsqueeze(0).to(model.device)
        feat = model.audio_vae.encode(signal, target).cpu()
        return feat.view(model.audio_vae.latent_dim, -1, model.patch_size).permute(1, 2, 0)

    with torch.inference_mode():
        ref, prompt = _pair(audio, model.patch_size * model.chunk_size, encode, np.pad)
    return dict(mode="ref_continuation", prompt_text=transcript,
                audio_feat=prompt, ref_audio_feat=ref)


def prepare(reference: Path, voice_hash: str) -> Callable:
    """Use the installed engine lock for the lifetime of the returned function."""
    import numpy as np

    clip, transcript = _profile(reference, voice_hash)
    for name in ("config.json", "tokenizer.json", "tokenizer_config.json",
                 "special_tokens_map.json", "model.safetensors", "audiovae.pth"):
        if not (SNAPSHOT / name).is_file():
            raise FileNotFoundError(SNAPSHOT / name)
    spec = importlib.util.spec_from_file_location("voice_sidecar", ENGINE)
    sidecar = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sidecar)
    lock = LOCK.open("rb")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        from voxcpm import VoxCPM

        model = VoxCPM.from_pretrained(str(SNAPSHOT), local_files_only=True,
                                       load_denoiser=False, device="mps").tts_model
        rate = model.sample_rate
        if rate != sidecar.VOXCPM2_SAMPLE_RATE or model.config.dtype != "float32":
            raise RuntimeError("Expected VoxCPM2 at 48 kHz, float32")
        prompt = _prompt(model, clip, transcript)
        limit = (55 * rate) // (model.patch_size * model._decode_chunk_size)
    except BaseException:
        lock.close()
        raise

    def speak(text: str) -> tuple[np.ndarray, int]:
        text = " ".join(text.split())
        if not text or text.startswith("(") or len(text) > 220:
            raise ValueError("Expected a short phrase without leading voice controls")
        options = sidecar.generation_kwargs(text, ref_audio=str(reference), ref_text=transcript)
        wave, _, patches = model.generate_with_prompt_cache(
            target_text=options["text"], prompt_cache=prompt, max_len=limit,
            cfg_value=options["cfg_value"], inference_timesteps=options["inference_timesteps"],
            retry_badcase=True)
        if len(patches) >= limit:
            raise ValueError("Phrase reached the generation limit, possible truncation")
        audio = wave.squeeze(0).float().cpu().numpy()
        if audio.ndim != 1 or not 0 < audio.size <= 55 * rate or not np.isfinite(audio).all():
            raise ValueError("Invalid mono signal")
        return audio, rate

    weakref.finalize(speak, lock.close)
    return speak
