"""billwatch: watch federal bills and flag coercive powers, with clause citations."""


def main() -> None:
    from .cli import app

    app()
