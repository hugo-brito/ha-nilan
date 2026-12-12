"""Render the project's two counterflow air channels, not a manufacturer logo."""

import sys

from PIL import Image, ImageDraw


def main(output: str) -> None:
    image = Image.new("RGBA", (512, 512))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, 511, 511), radius=106, fill="#173842")
    channel = [(55, 187), (166, 187), (223, 130), (331, 130), (331, 91),
               (422, 158), (331, 225), (331, 188), (250, 188), (193, 245), (55, 245)]
    draw.polygon(channel, fill="#85E3CE")
    draw.polygon([(511 - x, 511 - y) for x, y in channel], fill="#FFCF87")
    image.resize((256, 256), Image.Resampling.LANCZOS).save(output, optimize=True)


if __name__ == "__main__":
    main(sys.argv[1])
