"""Render speech with Qwen3-TTS in a dedicated local process."""
from __future__ import annotations

import argparse
import contextlib
import json
import sys
from pathlib import Path

LANGUAGES = {"ru": "Russian", "en": "English"}
STYLES = {
    "ru": "Native standard Russian adult man, warm and clear mid-low voice, natural conversational rhythm.",
    "en": "Native standard British English adult man, warm and clear mid-low voice, conversational rhythm.",
    "butler-ru": "Native standard Russian mature male voice, resonant low-mid range, restrained, quietly confident, "
                 "elegant diction and deliberate but brief pauses, a courteous fictional assistant.",
    "butler-en": "Native British English mature male voice, warm low-mid range with precise contemporary Received "
                 "Pronunciation, restrained warmth, understated confidence, short natural pauses, a courteous fictional assistant.",
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("--device", choices=("cuda", "cpu"), required=True)
    parser.add_argument("--download", nargs=2, metavar=("REPO", "REVISION"))
    parser.add_argument("--profile-dir", type=Path)
    args = parser.parse_args()
    if args.download:
        from huggingface_hub import snapshot_download

        repo, revision = args.download
        snapshot_download(repo_id=repo, revision=revision, local_dir=args.model,
                          allow_patterns=["*.json", "*.txt", "*.safetensors"])
        return 0

    output = sys.stdout
    with contextlib.redirect_stdout(sys.stderr):
        import soundfile
        import torch
        from qwen_tts import Qwen3TTSModel

        if args.device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError("CUDA is unavailable. Check the NVIDIA driver or retry with --device cpu.")
        dtype = torch.float32
        if args.device == "cuda":
            dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        model = Qwen3TTSModel.from_pretrained(
            str(args.model), device_map="cuda:0" if args.device == "cuda" else "cpu",
            dtype=dtype, attn_implementation="sdpa", local_files_only=True,
        )
        prompts = {}
        for line in sys.stdin:
            try:
                request = json.loads(line)
                lang = request["lang"]
                voice = request.get("voice", lang)
                language = LANGUAGES[lang]
                style = STYLES[voice]
                if lang == "ru":
                    style += " Use correct Russian word stress, including Джа́рвис and проверка го́лоса."
                rate = float(request["rate"])
                if rate < 0.9:
                    style += " Speak a little more slowly."
                elif rate > 1.1:
                    style += " Speak at a brisk, clear pace."
                text = request["text"]
                torch.manual_seed(104 if lang == "ru" else 106)
                with torch.inference_mode():
                    if args.profile_dir:
                        if voice not in prompts:
                            path = args.profile_dir / voice
                            prompts[voice] = model.create_voice_clone_prompt(
                                ref_audio=str(path.with_suffix(".wav")),
                                ref_text=path.with_suffix(".txt").read_text(encoding="utf-8"),
                                x_vector_only_mode=False,
                            )
                        audio, sample_rate = model.generate_voice_clone(
                            text=text, language=language, voice_clone_prompt=prompts[voice], max_new_tokens=640)
                    else:
                        audio, sample_rate = model.generate_voice_design(
                            text=text, language=language, instruct=style, max_new_tokens=640)
                samples = audio[0]
                if args.profile_dir and abs(rate - 1.0) > 0.05:
                    import librosa
                    samples = librosa.effects.time_stretch(samples, rate=rate)
                soundfile.write(request["path"], samples, sample_rate, subtype="PCM_16")
                result = {"ok": True}
            except Exception as exc:
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            print(json.dumps(result), file=output, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
