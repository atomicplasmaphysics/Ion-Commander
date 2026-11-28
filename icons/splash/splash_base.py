from pathlib import Path


from splash_gen import createSplashImage


def main():
    """Draws the splash image into splash.png next to this file (needs numpy and pillow, takes about 10 s)"""

    path = Path(__file__).resolve().parent / 'splash.png'
    createSplashImage().save(path, optimize=True)
    print(f'Splash image written to {path}')


if __name__ == '__main__':
    main()
