"""Synthetic English PCM and its meaning check for local acceptance and benchmarks."""
import re
import subprocess

import numpy as np


def synthetic_speech():
    phrase = "Um Alice please do not move the seven blue folders. Are they ready?"
    command = ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
               f"flite=text='{phrase}':voice=slt", "-ar", "16000", "-ac", "1", "-f", "f32le", "pipe:1"]
    raw = subprocess.run(command, check=True, stdout=subprocess.PIPE, timeout=20).stdout
    return np.frombuffer(raw, dtype="<f4")


def expected_meaning(text):
    words = text.lower().replace("don’t", "do not").replace("don't", "do not")
    words = re.findall(r"[a-z0-9]+", words.replace("7", "seven"))
    if words[:1] in (["um"], ["uh"]):
        words = words[1:]
    return words == "alice please do not move the seven blue folders are they ready".split()
