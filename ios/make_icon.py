"""Рисует все иконки ZenTap из одного знака: круг-энсо с точкой касания.

Запуск: ../host/.venv/bin/python make_icon.py
iPhone — обычная, тёмная и тонированная; Mac — скруглённая форма с тенью по сетке Apple; Windows — .ico; логотип для окна.
"""
import math

from PIL import Image, ImageChops, ImageDraw, ImageFilter

S = 4096  # рисуем в 4 раза крупнее и уменьшаем, чтобы края были гладкими
INDIGO, MINT = (124, 127, 255), (94, 230, 192)
IOS = "Sources/Assets.xcassets/AppIcon.appiconset/"
DESKTOP = "../host/icons/"


def vertical(top, bottom):
    column = Image.new("RGB", (1, S))
    column.putdata([tuple(round(a + (b - a) * y / (S - 1)) for a, b in zip(top, bottom)) for y in range(S)])
    return column.resize((S, S))


def mark_mask():
    """Маски знака: незамкнутый круг со скруглёнными концами и точка."""
    radius, width, start, end = S * 0.25, S * 0.072, -20, 285
    ring = Image.new("L", (S, S), 0)
    draw = ImageDraw.Draw(ring)
    edge = radius + width / 2
    draw.arc([S / 2 - edge, S / 2 - edge, S / 2 + edge, S / 2 + edge], start, end, fill=255, width=round(width))
    for angle in (start, end):
        x, y = S / 2 + radius * math.cos(math.radians(angle)), S / 2 + radius * math.sin(math.radians(angle))
        draw.ellipse([x - width / 2, y - width / 2, x + width / 2, y + width / 2], fill=255)
    dot = Image.new("L", (S, S), 0)
    size = S * 0.058
    ImageDraw.Draw(dot).ellipse([S / 2 - size, S / 2 - size, S / 2 + size, S / 2 + size], fill=255)
    return ring, dot


def background():
    image = vertical((27, 29, 58), (8, 9, 17))
    glow = Image.new("L", (S, S), 0)
    ImageDraw.Draw(glow).ellipse([S * 0.22, S * 0.22, S * 0.78, S * 0.78], fill=105)
    image.paste(Image.new("RGB", (S, S), (70, 72, 190)), mask=glow.filter(ImageFilter.GaussianBlur(S * 0.11)))
    return image


def small(image, size=1024):
    return image.resize((size, size), Image.LANCZOS)


def grain(image):
    """Едва заметный шум: без него плавный тёмный переход распадается на полосы."""
    noise = Image.effect_noise(image.size, 2.5).convert("RGB")
    return ImageChops.add(image.convert("RGB"), noise, 1, -128)


def squircle(size, inset):
    """Маска формы иконки Mac: суперэллипс, как у системных иконок."""
    half, power = size / 2 - inset, 5
    points = []
    for step in range(720):
        angle = math.radians(step / 2)
        c, s = math.cos(angle), math.sin(angle)
        points.append((size / 2 + half * math.copysign(abs(c) ** (2 / power), c), size / 2 + half * math.copysign(abs(s) ** (2 / power), s)))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).polygon(points, fill=255)
    return mask


ring, dot = mark_mask()
gradient = vertical(INDIGO, MINT).rotate(-35, resample=Image.BICUBIC)
white = Image.new("RGB", (S, S), (255, 255, 255))

full = background()
full.paste(gradient, mask=ring)
full.paste(white, mask=dot)
grain(small(full)).save(IOS + "icon.png")  # без прозрачности: так требует App Store

# Тёмная: только знак, фон рисует система
dark = Image.new("RGBA", (S, S), (0, 0, 0, 0))
dark.paste(gradient, mask=ring)
dark.paste(white, mask=dot)
small(dark).save(IOS + "icon-dark.png")

# Тонированная: оттенки серого, цвет накладывает система
tinted = Image.new("RGB", (S, S), (0, 0, 0))
tinted.paste(vertical((255, 255, 255), (150, 150, 150)).rotate(-35, resample=Image.BICUBIC), mask=ring)
tinted.paste(white, mask=dot)
small(tinted).save(IOS + "icon-tinted.png")

# Mac: форма 824 из 1024 с полями и мягкой тенью, как требует сетка иконок macOS
shape = squircle(S, S * 100 / 1024)
shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
shadow.paste((0, 0, 0, 90), (0, round(S * 10 / 1024)), shape)
mac = shadow.filter(ImageFilter.GaussianBlur(S * 10 / 1024))
body = Image.new("RGBA", (S, S), (0, 0, 0, 0))
body.paste(full.resize((round(S * 824 / 1024),) * 2, Image.LANCZOS), (round(S * 100 / 1024),) * 2)
mac.paste(body, mask=shape)
small(mac).save(DESKTOP + "ZenTap.icns")

# Windows: та же форма без полей, все размеры от 16 до 256
windows = Image.new("RGBA", (S, S), (0, 0, 0, 0))
windows.paste(full, mask=squircle(S, 0))
small(windows).save(DESKTOP + "ZenTap.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
small(windows, 256).save(DESKTOP + "window.png")  # значок окна на Windows

# Логотип в окне настольного приложения: знак на прозрачном фоне, обрезанный по кругу
edge = round(S * 0.2)
small(dark.crop((edge, edge, S - edge, S - edge)), 176).save(DESKTOP + "logo.png")
