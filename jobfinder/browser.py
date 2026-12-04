"""Lancement de Chromium (Playwright), au même endroit pour le crawler et l'analyse par lien.

 - Toutes les requêtes du navigateur passent par un proxy local (egressproxy) qui résout chaque nom UNE fois, refuse les adresses non
   publiques et se connecte à l'adresse validée : le navigateur ne peut donc pas être détourné vers le réseau local (DNS rebinding).
 - Dans un conteneur Docker, Chromium ne peut pas créer son bac à sable (CHROMIUM_NO_SANDBOX=true) ; en contrepartie le conteneur est
   sans privilèges (utilisateur non-root, toutes les capacités retirées, no-new-privileges).
"""
from .config import get_settings
from .egressproxy import EgressProxy


def launch_kwargs(proxy_url: str | None = None) -> dict:
    cfg = get_settings()
    args = ["--disable-dev-shm-usage", "--disable-gpu"]          # /dev/shm est petit dans Docker ; pas de GPU sur un serveur
    if cfg.chromium_no_sandbox:
        args.append("--no-sandbox")
    kwargs = {"args": args, "chromium_sandbox": not cfg.chromium_no_sandbox}
    if proxy_url:
        args.append("--proxy-bypass-list=<-loopback>")           # même le « localhost » passe par le proxy (qui le refuse)
        kwargs["proxy"] = {"server": proxy_url}
    return kwargs


async def launch_browser(playwright):
    """Renvoie (navigateur, proxy). Appeler `await close_browser(browser, proxy)` à la fin."""
    proxy = await EgressProxy().start()
    try:
        return await playwright.chromium.launch(**launch_kwargs(proxy.url)), proxy
    except BaseException:
        await proxy.stop()
        raise


async def close_browser(browser, proxy):
    try:
        if browser is not None:
            await browser.close()
    finally:
        if proxy is not None:
            await proxy.stop()
