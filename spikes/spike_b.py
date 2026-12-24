"""Spike B: 20 words and 20 phrases, both sharvard speakers, normal and slow."""

import wave
from pathlib import Path

from common import HERE
from huggingface_hub import hf_hub_download
from piper_tts import PiperVoice, SynthesisConfig

WORDS = [
    "pero",
    "perro",
    "caro",
    "carro",
    "casa",
    "caza",
    "pena",
    "peña",
    "rojo",
    "agua",
    "jamón",
    "queso",
    "coche",
    "zumo",
    "llave",
    "ciudad",
    "gracias",
    "hijo",
    "cerveza",
    "verde",
]
PHRASES = """Buenos días.|Por favor.|No entiendo.|¿Cómo te llamas?|Me llamo Ana.|¿Dónde está el baño?
Quiero un café con leche.|El perro es rojo.|La casa es grande.|¿Cuánto cuesta?|Hasta mañana.
Muchas gracias.|¿Habláis español?|Un zumo de naranja.|La cuenta, por favor.|Tengo hambre.
¿Qué hora es?|El ordenador no funciona.|Vamos a la playa.|Los gatos están en la calle.""".replace(
    "\n", "|"
).split("|")


def main() -> None:
    f = "es/es_ES/sharvard/medium/es_ES-sharvard-medium.onnx"
    hf_hub_download("rhasspy/piper-voices", f + ".json")
    voice = PiperVoice.load(hf_hub_download("rhasspy/piper-voices", f))
    out = HERE / "out/piper"
    out.mkdir(parents=True, exist_ok=True)
    items = [(w, w) for w in WORDS] + [(f"phrase{i:02}", p) for i, p in enumerate(PHRASES, 1)]
    for name, text in items:
        for sid, spk in ((0, "M"), (1, "F")):
            for speed, scale in (("normal", 1.0), ("slow", 1.5)):
                path: Path = out / f"{name}_{spk}_{speed}.wav"
                with wave.open(str(path), "wb") as w:
                    chunks = list(
                        voice.synthesize(text, SynthesisConfig(speaker_id=sid, length_scale=scale))
                    )
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(chunks[0].sample_rate)
                    for c in chunks:
                        w.writeframes(c.audio_int16_bytes)
    (out / "list.txt").write_text("\n".join(f"{n}\t{t}" for n, t in items) + "\n")
    print(len(items), "items,", len(list(out.glob("*.wav"))), "files")


if __name__ == "__main__":
    main()
