"""Draw the original, fictional Arc Desk Lamp raster used by the test store."""

from pathlib import Path
import sys
from PIL import Image, ImageDraw, ImageFilter

W, H = 960, 840
background = Image.new("RGB", (W, H))
pixels = background.load()
for y in range(H):
    for x in range(W):
        distance = ((x - 402) ** 2 + (y - 330) ** 2) ** .5 / 900
        pixels[x, y] = tuple(round(primary - min(distance, .85) * dark)
                             for primary, dark in zip((247, 246, 236), (43, 48, 34)))
background = background.convert("RGBA")
for box, opacity, radius in [((160, 687, 842, 767), 100, 31), ((283, 699, 707, 743), 122, 15),
                              ((675, 432, 777, 696), 39, 36)]:
    layer = Image.new("RGBA", (W, H))
    ImageDraw.Draw(layer).ellipse(box, fill=(18, 44, 37, opacity))
    background = Image.alpha_composite(background, layer.filter(ImageFilter.GaussianBlur(radius)))

d = ImageDraw.Draw(background)
d.ellipse((278, 659, 702, 738), "#3a4744")
d.rectangle((278, 675, 702, 701), fill="#3a4744")
d.ellipse((278, 637, 702, 708), "#62716c")
d.ellipse((302, 641, 675, 690), "#687972")
d.arc((318, 648, 644, 693), 0, 176, "#788c84", 3)
d.rounded_rectangle((455, 365, 503, 666), radius=18, fill="#3a4f4a")
d.rounded_rectangle((466, 371, 480, 658), radius=8, fill="#78867d")
d.rounded_rectangle((437, 346, 521, 415), radius=27, fill="#5b6b61")
d.line([(478, 376), (625, 231), (718, 242)], fill="#3e5149", width=41, joint="curve")
d.line([(479, 364), (619, 231), (701, 238)], fill="#809184", width=9, joint="curve")
d.ellipse((609, 213, 650, 256), fill="#4d6458")
d.ellipse((618, 221, 642, 245), fill="#9b8464")
d.rounded_rectangle((684, 222, 743, 302), radius=16, fill="#546e5d")
d.ellipse((552, 309, 888, 407), "#3b5f4b")
d.polygon([(659, 260),(765, 259),(884, 355),(552, 355)], fill="#426f55")
d.arc((555, 329, 885, 403), 0, 180, fill="#304d3b", width=8)
d.ellipse((569, 356, 876, 408), fill="#cbb889")
d.ellipse((602, 362, 841, 396), fill="#f8dda0")
d.ellipse((641, 369, 813, 389), fill="#ffedbb")
d.line([(666, 268), (759, 269), (820, 318)], fill="#67866a", width=5)
d.rounded_rectangle((653, 684, 689, 698), radius=4, fill="#2f433b")
background.convert("RGB").save(Path(sys.argv[1]), optimize=True)