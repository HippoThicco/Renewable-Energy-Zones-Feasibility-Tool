"""Encode the numerical values of a projected resource preview for map inspection."""

import hashlib

import numpy as np
from PIL import Image


def write_value_grid(values, valid, output):
    # The red and green bytes store an unsigned value in hundredths. Alpha marks nodata.
    encoded = np.rint(values[valid] * 100).astype(np.uint16)
    pixels = np.zeros((*values.shape, 4), dtype=np.uint8)
    pixels[valid, 0] = encoded >> 8
    pixels[valid, 1] = encoded & 255
    pixels[valid, 3] = 255
    output.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(pixels).save(output, optimize=True)
    return hashlib.sha256(output.read_bytes()).hexdigest()
