"""Autres sources que les vidéos : pages de sites (Marmiton…) et photos envoyées par l'appli."""
from __future__ import annotations

import base64
import html
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

TEXTE_MAX = 20000
SUIVI = re.compile(r"^(utm_.*|fbclid|gclid|igsh|mc_[ce]id|xtor)$", re.I)
PART_RE = re.compile(r"^photo (\d+)/(\d+) (\d+)/(\d+)\n([A-Za-z0-9+/=\s]+)$")


def lien_propre(url: str) -> str:
    """Enlève l'ancre et les paramètres de suivi (mais garde ?id=12, utile sur certains sites)."""
    u = urlsplit(url)
    q = urlencode([(k, v) for k, v in parse_qsl(u.query) if not SUIVI.match(k)])
    return urlunsplit((u.scheme, u.netloc.lower(), u.path, q, ""))


# ---------------------------------------------------------------- pages web
def _fiche_structuree(page: str) -> dict | None:
    """La plupart des sites de cuisine publient une fiche « Recipe » (schema.org) lisible telle quelle."""
    def cherche(n):
        if isinstance(n, list):
            return next((r for r in map(cherche, n) if r), None)
        if isinstance(n, dict):
            t = n.get("@type")
            if "Recipe" in (t if isinstance(t, list) else [t]):
                return n
            return next((r for r in map(cherche, n.values()) if r), None)
        return None

    for bloc in re.findall(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", page, re.S | re.I):
        try:
            r = cherche(json.loads(bloc, strict=False))
        except ValueError:
            continue
        if r:
            return r
    return None


def _textes(n) -> list[str]:
    """Aplati les étapes : texte simple, HowToStep, ou sections HowToSection."""
    if isinstance(n, str):
        return [html.unescape(re.sub(r"<[^>]+>", " ", n)).strip()]
    if isinstance(n, list):
        return [t for x in n for t in _textes(x)]
    if isinstance(n, dict):
        return _textes(n.get("itemListElement") or n.get("text") or n.get("name") or "")
    return []


def _image(n) -> str:
    if isinstance(n, list):
        n = n[0] if n else ""
    if isinstance(n, dict):
        n = n.get("url") or n.get("contentUrl") or ""
    return n if isinstance(n, str) else ""


class _Visible(HTMLParser):
    IGNORE = {"script", "style", "noscript", "nav", "footer", "svg", "template"}

    def __init__(self):
        super().__init__()
        self.niveau, self.morceaux = 0, []

    def handle_starttag(self, tag, attrs):
        if tag in self.IGNORE:
            self.niveau += 1

    def handle_endtag(self, tag):
        if tag in self.IGNORE and self.niveau:
            self.niveau -= 1

    def handle_data(self, data):
        if not self.niveau and data.strip():
            self.morceaux.append(data.strip())


def lire_page(page: str, url: str) -> dict:
    """Renvoie {titre, texte, image, auteur} à partir du HTML d'une page."""
    og = {}
    for balise in re.findall(r"<meta\b[^>]*>", page, re.I):
        a = {k.lower(): v for k, _, v in re.findall(r"""([\w:-]+)\s*=\s*(["'])(.*?)\2""", balise, re.S)}
        nom = a.get("property") or a.get("name")
        if nom and a.get("content"):
            og.setdefault(nom.lower(), html.unescape(a["content"]))
    m = re.search(r"<title[^>]*>(.*?)</title>", page, re.S | re.I)
    titre = og.get("og:title") or (html.unescape(m.group(1)).strip() if m else "")
    image = og.get("og:image", "")
    r = _fiche_structuree(page)
    if r:
        titre = html.unescape(str(r.get("name") or titre))
        image = _image(r.get("image")) or image
        lignes = [f"Titre : {titre}"]
        for nom, cle in (("Portions", "recipeYield"), ("Préparation", "prepTime"), ("Cuisson", "cookTime"),
                         ("Temps total", "totalTime"), ("Catégorie", "recipeCategory")):
            if r.get(cle):
                lignes.append(f"{nom} : {r[cle]}")
        lignes += ["Ingrédients :"] + [f"- {t}" for t in _textes(r.get("recipeIngredient") or r.get("ingredients"))]
        lignes += ["Étapes :"] + [f"- {t}" for t in _textes(r.get("recipeInstructions")) if t]
        texte = "\n".join(lignes)
    else:
        v = _Visible()
        v.feed(page)
        texte = "\n".join(v.morceaux)
    return {"titre": titre, "texte": texte[:TEXTE_MAX], "image": urljoin(url, image) if image else "",
            "auteur": urlsplit(url).netloc.removeprefix("www.")}


# ---------------------------------------------------------------- photos
def recoller_photos(commentaires: list[str], dossier: Path) -> list[Path]:
    """L'appli découpe chaque photo en commentaires « photo 1/2 3/7 » + base64 : on recolle les morceaux."""
    parts: dict[int, dict[int, str]] = {}
    nb_photos, nb_parts = 0, {}
    for c in commentaires:
        m = PART_RE.match(c.replace("\r\n", "\n"))
        if not m:
            continue
        i, n, j, total = map(int, m.groups()[:4])
        nb_photos, nb_parts[i] = n, total
        parts.setdefault(i, {})[j] = re.sub(r"\s", "", m.group(5))
    if not nb_photos or any(len(parts.get(i, {})) != nb_parts.get(i) for i in range(1, nb_photos + 1)):
        raise RuntimeError("photo incomplète")
    chemins = []
    for i in range(1, nb_photos + 1):
        p = dossier / f"photo{i}.jpg"
        p.write_bytes(base64.b64decode("".join(parts[i][j] for j in range(1, nb_parts[i] + 1))))
        chemins.append(p)
    return chemins
