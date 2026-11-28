from pathlib import Path


import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont


# size of the splash image (the texts of <SplashPixmap> in Utility/Layouts.py are placed for this size)
WIDTH, HEIGHT = 2300, 1150
CORNER_RADIUS = 70
FONT_FILE = 'C:/Windows/Fonts/bahnschrift.ttf'

PINK = (255, 40, 200)
BLUE = (40, 140, 255)
CYAN = (0, 230, 255)
ORANGE = (255, 150, 30)


def font(size: int, weight: str = 'Bold') -> ImageFont.FreeTypeFont:
    """
    Returns the Bahnschrift font (variable font of Windows)

    :param size: size in pixels
    :param weight: named variation, e.g. 'Bold' or 'SemiBold'
    """

    bahnschrift = ImageFont.truetype(FONT_FILE, size)
    bahnschrift.set_variation_by_name(weight)
    return bahnschrift


def screen(image: np.ndarray, light: np.ndarray) -> np.ndarray:
    """Adds light to an image (soft screen blend that never clips hard), both float RGB 0..255"""
    return 255 * (1 - (1 - image / 255) * np.exp(-np.clip(light, 0, 4 * 255) / 255))


def toArray(image: Image.Image) -> np.ndarray:
    """PIL image as float array"""
    return np.asarray(image, float)


def toImage(array: np.ndarray) -> Image.Image:
    """Float array as PIL image"""
    return Image.fromarray(np.clip(array, 0, 255).astype(np.uint8))


class Glow:
    """Layer for neon lines: drawn sharp on black, then added with several blurred copies (the glow)"""

    def __init__(self):
        self.layer = Image.new('RGB', (WIDTH, HEIGHT), (0, 0, 0))
        self.draw = ImageDraw.Draw(self.layer)

    def apply(self, image: np.ndarray, strength: float = 1., radii: tuple[int, ...] = (2, 8, 25, 60)) -> np.ndarray:
        """
        Adds the layer with its glow to an image

        :param image: float RGB image
        :param strength: brightness of the layer
        :param radii: blur radii of the glow, the wider ones are weaker
        """

        light = toArray(self.layer)
        for index, radius in enumerate(radii):
            light += toArray(self.layer.filter(ImageFilter.GaussianBlur(radius))) * 2.2 / (index + 1)
        return screen(image, light * strength)


def background(top: tuple[int, int, int] = (5, 4, 24), bottom: tuple[int, int, int] = (30, 3, 28)) -> np.ndarray:
    """Dark vertical gradient with a vignette"""

    y = np.linspace(0, 1, HEIGHT)[:, None, None]
    image = np.repeat(np.array(top, float) * (1 - y) + np.array(bottom, float) * y, WIDTH, axis=1)
    grid_y, grid_x = np.mgrid[:HEIGHT, :WIDTH]
    distance = np.hypot((grid_x - WIDTH / 2) / (WIDTH / 2), (grid_y - HEIGHT / 2) / (HEIGHT / 2))
    return image * (1 - 0.45 * np.clip(distance - 0.4, 0, 1))[..., None]


def floorGrid(image: np.ndarray, horizon: float = 0.66, strength: float = 0.5) -> np.ndarray:
    """
    Neon floor grid towards a vanishing point, fading towards the horizon

    :param image: float RGB image
    :param horizon: height of the horizon as part of the image height (from the top)
    :param strength: brightness of the grid
    """

    glow = Glow()
    horizon_y = int(HEIGHT * horizon)
    center_x = WIDTH / 2
    for index in range(-24, 25):
        glow.draw.line([(center_x + index * 6, horizon_y), (center_x + index * 160, HEIGHT)], fill=PINK, width=2)
    distance = 1.
    while (y := horizon_y + (HEIGHT - horizon_y) / distance) - horizon_y >= 3:
        glow.draw.line([(0, y), (WIDTH, y)], fill=PINK, width=2)
        distance *= 1.28
    fade = np.clip((np.arange(HEIGHT) - horizon_y) / (HEIGHT - horizon_y), 0, 1)[:, None, None] ** 0.8
    glow.layer = toImage(toArray(glow.layer) * fade)
    return glow.apply(image, strength, radii=(2, 6, 18))


def spectrum(image: np.ndarray) -> np.ndarray:
    """Time-of-flight spectrum: neon peaks with a filled area and fits on three peaks"""

    base = 980
    x = np.linspace(80, 2220, 2400)
    # (position, width, height) of the peaks
    peaks = [
        (260, 10, 120), (420, 9, 260), (560, 12, 180), (700, 8, 400), (860, 14, 330), (1000, 10, 470),
        (1160, 16, 300), (1330, 12, 470), (1500, 18, 250), (1680, 14, 380), (1860, 20, 200), (2040, 16, 150)
    ]
    noise = np.random.default_rng(7).normal(0, 2, x.size).clip(-3, 3)
    y = 6 + noise + sum(height * np.exp(-0.5 * ((x - position) / width) ** 2) for position, width, height in peaks)
    points = list(zip(x, base - y))

    area = Image.new('L', (WIDTH, HEIGHT), 0)
    ImageDraw.Draw(area).polygon([(80, base)] + points + [(2220, base)], fill=255)
    gradient = np.clip((base - np.arange(HEIGHT)) / 560, 0, 1)[:, None, None]
    color = np.array(CYAN, float) * gradient + np.array(BLUE, float) * (1 - gradient)
    image = screen(image, toArray(area)[..., None] / 255 * color * 0.35)

    glow = Glow()
    glow.draw.line(points, fill=CYAN, width=5)
    glow.draw.line([(80, base), (2220, base)], fill=PINK, width=4)
    image = glow.apply(image, 0.9)

    glow = Glow()
    for position, width, height in (peaks[3], peaks[5], peaks[7]):
        fit_x = np.linspace(position - 4 * width, position + 4 * width, 200)
        fit_y = 6 + height * np.exp(-0.5 * ((fit_x - position) / width) ** 2)
        glow.draw.line(list(zip(fit_x, base - fit_y)), fill=ORANGE, width=3)
    return glow.apply(image, 0.8, radii=(2, 8, 20))


def title(image: np.ndarray, top: int = 70, size: int = 230) -> np.ndarray:
    """
    ION COMMANDER in white with a neon glow from pink (left) to cyan (right)

    :param image: float RGB image
    :param top: top of the text
    :param size: font size in pixels
    """

    title_font = font(size)
    text = 'ION COMMANDER'
    box = ImageDraw.Draw(Image.new('L', (1, 1))).textbbox((0, 0), text, font=title_font)
    x = (WIDTH - (box[2] - box[0])) / 2 - box[0]

    mask = Image.new('L', (WIDTH, HEIGHT), 0)
    ImageDraw.Draw(mask).text((x, top), text, font=title_font, fill=255, stroke_width=10)
    gradient = np.linspace(0, 1, WIDTH)[None, :, None]
    color = np.array(PINK, float) * (1 - gradient) + np.array(CYAN, float) * gradient
    glow = Glow()
    glow.layer = toImage(toArray(mask)[..., None] / 255 * color)
    image = glow.apply(image, 0.9, radii=(4, 14, 40, 90))

    result = toImage(image)
    ImageDraw.Draw(result).text((x, top), text, font=title_font, fill=(255, 255, 255), stroke_width=3, stroke_fill=(255, 255, 255))
    return toArray(result)


def roundCorners(image: np.ndarray) -> Image.Image:
    """RGBA image with transparent rounded corners (mask drawn 4 times larger for smooth edges)"""

    scale = 4
    mask = Image.new('L', (WIDTH * scale, HEIGHT * scale), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, WIDTH * scale - 1, HEIGHT * scale - 1], radius=CORNER_RADIUS * scale, fill=255)
    result = toImage(image).convert('RGBA')
    result.putalpha(mask.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS))
    return result


def createSplashImage() -> Image.Image:
    """Splash image without subtitle, version and signature (they are drawn by <SplashPixmap>)"""
    return roundCorners(title(spectrum(floorGrid(background()))))


def main():
    """Draws the splash image into splash.png next to this file (needs numpy and pillow, takes about 10 s)"""

    path = Path(__file__).resolve().parent / 'splash.png'
    createSplashImage().save(path, optimize=True)
    print(f'Splash image written to {path}')


if __name__ == '__main__':
    main()
