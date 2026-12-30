"""Capture d'écran du bureau virtuel local pour Telegram.

Le navigateur est lancé une seule fois par mission puis réutilisé : chaque
capture se contente de photographier la page déjà ouverte, qui se met à jour
toute seule via le flux SSE du bureau. Aucun serveur n'est exposé.
"""

from __future__ import annotations


class OfficeCapturer:
    """Photographie une page du bureau virtuel dans un navigateur headless."""

    def __init__(
        self,
        url: str,
        *,
        width: int = 1280,
        height: int = 760,
        quality: int = 58,
    ) -> None:
        self.url = url
        self.width = width
        self.height = height
        self.quality = quality
        self._playwright = None
        self._browser = None
        self._page = None

    def start(self) -> None:
        from playwright.sync_api import sync_playwright

        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch(
            headless=True,
            args=["--disable-gpu", "--no-sandbox"],
        )
        self._page = self._browser.new_page(
            viewport={"width": self.width, "height": self.height},
            locale="fr-FR",
        )
        self._page.goto(
            self.url,
            wait_until="domcontentloaded",
            timeout=15000,
        )
        try:
            self._page.wait_for_selector("#scene", timeout=5000)
        except Exception:
            pass
        self._page.wait_for_timeout(700)

    def capture(self) -> bytes:
        if self._page is None:
            raise RuntimeError("Capture non démarrée.")
        return self._page.screenshot(type="jpeg", quality=self.quality)

    def close(self) -> None:
        for target in (self._page, self._browser):
            if target is not None:
                try:
                    target.close()
                except Exception:
                    pass
        if self._playwright is not None:
            try:
                self._playwright.stop()
            except Exception:
                pass
        self._page = None
        self._browser = None
        self._playwright = None
