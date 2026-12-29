"""Optional short-lived CPU transcription worker. One local file in, timecoded speech out."""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path


def transcribe(path, model_dir):
    import numpy as np
    import sherpa_onnx

    recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(model_dir / "model.int8.onnx"),
        tokens=str(model_dir / "tokens.txt"),
        num_threads=1,
        use_itn=True,
        language="auto",
        provider="cpu",
    )
    sample_rate = 16000
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-threads",
        "1",
        "-protocol_whitelist",
        "file,pipe",
        "-f",
        "mov",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-vn",
        "-dn",
        "-sn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "s16le",
        "pipe:1",
    ]
    data = b""
    segments, start = [], 0
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        try:
            while True:
                # Choose the quietest 100 ms in the last six seconds, then retain the tail for the next chunk.
                chunk = process.stdout.read(2 * sample_rate * 26 - len(data))
                data += chunk
                if not data:
                    break
                samples = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768
                cut = len(samples)
                if cut == sample_rate * 26:
                    blocks = samples[20 * sample_rate :].reshape(-1, 1600)
                    cut = 20 * sample_rate + int(np.argmin((blocks**2).mean(axis=1))) * 1600 + 800
                if cut > 1600 and float(np.max(np.abs(samples[:cut]))) > 0.003:
                    stream = recognizer.create_stream()
                    stream.accept_waveform(sample_rate, samples[:cut])
                    recognizer.decode_stream(stream)
                    msg = re.sub(r"<\|[^|]+\|>", "", stream.result.text).strip()
                    if msg:
                        segments.append(
                            {
                                "start": round(start / sample_rate, 3),
                                "end": round((start + cut) / sample_rate, 3),
                                "text": msg,
                            }
                        )
                    del stream
                data = data[cut * 2 :]
                start += cut
                if start > 10801 * sample_rate:
                    raise ValueError("audio_too_long")
                if not chunk and not data:
                    break
            if process.wait(timeout=12):
                raise ValueError("decode_failed")
        finally:
            if process.poll() is None:
                process.kill()
    if not segments:
        raise ValueError("speech_missing")
    return {"text": "\n".join(x["text"] for x in segments), "segments": segments}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("media", type=Path)
    p.add_argument("model", type=Path)
    args = p.parse_args()
    try:
        result = transcribe(args.media, args.model)
        sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
    except (OSError, RuntimeError, ImportError, ValueError, subprocess.SubprocessError):
        sys.exit(2)


if __name__ == "__main__":
    main()
