"""Choose provider dimensions and preserve the reference canvas in saved images."""
import io
import math

from PIL import Image, ImageOps

from .media import MAX_BYTES


def fit_qwen(width, height):
    scale = min(1, 2048 / max(width, height), math.sqrt(2097152 / (width * height)))
    w, h = (min(2048, max(256, round(side * scale / 32) * 32)) for side in (width, height))
    while w * h > 2097152:
        if w >= h:
            w -= 32
        else:
            h -= 32
    return w, h


def match_image_canvas(content, width, height):
    with Image.open(io.BytesIO(content)) as source:
        if source.size == (width, height):
            return content
        image = ImageOps.fit(source, (width, height), Image.Resampling.LANCZOS)
        output = io.BytesIO()
        image.save(output, format='PNG')
        if output.tell() <= MAX_BYTES:
            return output.getvalue()
        output = io.BytesIO()
        image.convert('RGB').save(output, format='JPEG', quality=90)
        return output.getvalue()
