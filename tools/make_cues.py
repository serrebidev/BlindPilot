"""Write the cue sounds BlindPilot makes itself, as 16-bit mono WAV files.

Run from the repository root: python tools/make_cues.py
Each cue is a few sine notes: (hertz, start, length, loudness), in seconds.
"""

from __future__ import annotations

import array
import math
import sys
import wave
from pathlib import Path

RATE = 44100
FOLDER = Path(__file__).resolve().parent.parent / "EarCons"
CUES = {
    # One note three times fast, then a leap up: somebody is calling.
    "needs-you": [(660, 0, 0.09, 0.5), (660, 0.12, 0.09, 0.5), (660, 0.24, 0.09, 0.5)]
    + [(1320, 0.36, 0.28, 0.5)],
    # The same note, held and fading: waiting its turn.
    "queued": [(520, 0, 0.1, 0.4), (520, 0.13, 0.1, 0.25), (520, 0.26, 0.1, 0.12)],
    # A short drop.
    "stopped": [(440, 0, 0.09, 0.45), (220, 0.09, 0.18, 0.45)],
    # A very short, soft tick, heard often.
    "tool": [(1760, 0, 0.03, 0.15)],
    # A chord settling into one low note.
    "compacted": [(523, 0, 0.3, 0.2), (392, 0.08, 0.3, 0.2), (262, 0.16, 0.45, 0.3)],
}


def samples(notes: list[tuple[int, float, float, float]]) -> array.array:
    total = int(RATE * max(start + length for _hertz, start, length, _loud in notes))
    mixed = [0.0] * total
    for hertz, start, length, loud in notes:
        first, count = int(start * RATE), int(length * RATE)
        for n in range(min(count, total - first)):
            # A 5 ms rise and a fade to nothing, so no note clicks.
            shape = min(1.0, n / (0.005 * RATE)) * (1 - n / count) ** 1.5
            mixed[first + n] += loud * shape * math.sin(2 * math.pi * hertz * n / RATE)
    out = array.array("h", (int(max(-1.0, min(1.0, value)) * 32767) for value in mixed))
    if sys.byteorder == "big":
        out.byteswap()
    return out


def main() -> None:
    for name, notes in CUES.items():
        with wave.open(str(FOLDER / f"{name}.wav"), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes(samples(notes).tobytes())


if __name__ == "__main__":
    main()
