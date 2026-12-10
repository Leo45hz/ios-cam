"""Entry point for iOS Cam Windows desktop application."""

from ioscam.gui import IOSCamApp


def main() -> None:
    app = IOSCamApp()
    app.mainloop()


if __name__ == "__main__":
    main()
