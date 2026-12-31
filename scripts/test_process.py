"""Tests du robot, sans réseau ni vraies données : python scripts/test_process.py"""
import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import process as p
import sources
from PIL import Image

MOI = {"login": "neocpt"}
PAGE = """<html><head><meta property="og:image" content="/plat.jpg"><title>x</title>
<script type="application/ld+json">{"@graph":[{"@type":"WebSite"},{"@type":["Recipe"],"name":"Gratin d&#39;hiver",
"recipeYield":"6","recipeIngredient":["1 kg de pommes de terre"],"recipeInstructions":[{"@type":"HowToSection",
"itemListElement":[{"@type":"HowToStep","text":"Cuire 1 h."}]}]}]}</script></head><body>pub</body></html>"""
REPONSE = {"est_recette": True, "titre": "Gratin", "type": "plat", "temps_min": 60, "portions": 6, "confiance": "haute",
           "ingredients": [{"nom": "1 kg de pommes de terre", "base": "Pomme de terre"}], "etapes": ["Cuire."]}


def jpeg(couleur):
    b = io.BytesIO()
    Image.new("RGB", (900, 1200), couleur).save(b, "JPEG")
    return b.getvalue()


def commentaires(photos, taille=3000):
    out = []
    for i, ph in enumerate(photos, 1):
        d = base64.b64encode(ph).decode()
        m = [d[k:k + taille] for k in range(0, len(d), taille)]
        out += [f"photo {i}/{len(photos)} {j}/{len(m)}\n{x}" for j, x in enumerate(m, 1)]
    return out


class Reponse:
    def __init__(self, text="", status=200, content=b"", url="https://www.marmiton.org/r_1.aspx"):
        self.text, self.status_code, self.content, self.url = text, status, content or text.encode(), url
        self.ok, self.headers = status < 400, {"content-type": "text/html; charset=utf-8"}

    def raise_for_status(self):
        if not self.ok:
            raise p.requests.HTTPError(self.status_code)


class Robot(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        d = Path(t.name)
        self.issues, self.comments, self.gemini = {}, {}, []
        for vu in (p.TOUCHED, p.DELETED, p.OLD_IMAGES):
            vu.clear()
        self.reponse, self.page = dict(REPONSE), Reponse(PAGE)
        env = {k: v for k, v in os.environ.items() if k != "GITHUB_ACTIONS"}
        env.update(GITHUB_REPOSITORY="neocpt/recettes", GEMINI_API_KEY="faux", GITHUB_TOKEN="faux")
        for m in (mock.patch.dict(os.environ, env, clear=True), mock.patch.object(p, "gh", self.gh),
                  mock.patch.object(p, "ROOT", d), mock.patch.object(p, "DATA", d / "r.json"),
                  mock.patch.object(p, "IMG_DIR", d / "img"), mock.patch.object(p, "DONE_FILE", d / "done.json"),
                  mock.patch.object(p, "gemini_call", self.appel), mock.patch.object(p.time, "sleep"),
                  mock.patch.object(p, "log"), mock.patch.object(p.requests, "request", side_effect=AssertionError("réseau")),
                  mock.patch.object(p.requests, "post", side_effect=AssertionError("réseau")),
                  mock.patch.object(p.requests, "get", self.get)):
            m.start()
            self.addCleanup(m.stop)

    def appel(self, key, parts):
        self.gemini.append(parts)
        if isinstance(self.reponse, Exception):
            raise self.reponse
        return self.reponse

    def get(self, url, **kw):
        return Reponse(content=jpeg("red")) if url.endswith(".jpg") else self.page

    def gh(self, method, path, json=None, params=None):
        bouts = path.split("/")[5:]
        if method == "DELETE":
            for l in self.comments.values():
                l[:] = [c for c in l if c["id"] != int(bouts[1])]
        elif method == "PATCH":
            self.issues[int(bouts[0])]["state"] = json["state"]
        elif not bouts:
            return [{**i, "comments": len(self.comments.get(i["number"], []))} for i in self.issues.values()
                    if params["state"] in ("all", i["state"])]
        elif len(bouts) == 1:
            return self.issues[int(bouts[0])]
        else:
            k = (params.get("page", 1) - 1) * 100
            return self.comments.get(int(bouts[0]), [])[k:k + 100]

    def issue(self, titre, corps, date="2099-01-01T00:00:00Z"):
        n = len(self.issues) + 1
        self.issues[n] = {"number": n, "title": titre, "body": corps, "user": MOI, "created_at": date, "state": "open"}
        return n

    def photo(self, photos, **kw):
        n = self.issue("[photo] données", "x")
        self.comments[n] = [{"id": n * 1000 + k, "body": c, "user": MOI} for k, c in enumerate(commentaires(photos))]
        self.issue("[recette] photo", json.dumps({"action": "photo", "par": "Néo", "source": n}), **kw)
        return n

    def modif(self, data, photo=None, **kw):
        """Même forme que les demandes envoyées par les deux applis."""
        cmd = {"action": "modif", "id": "x_1", "v": 5, "data": data, **kw}
        if photo:
            cmd["source"] = n = self.issue("[photo] données", "x")
            self.comments[n] = [{"id": n * 1000 + k, "body": c, "user": MOI} for k, c in enumerate(commentaires([photo]))]
        self.issue("[recette] modif", json.dumps(cmd))

    def recette(self):
        p.IMG_DIR.mkdir(parents=True, exist_ok=True)
        (p.IMG_DIR / "x_1.jpg").write_bytes(jpeg("red"))
        r = {"id": "x_1", "url": "https://site.fr/a", "plateforme": "site", "par": ["Néo"], "ajoute_le": "2026-01-01",
             **p.new_fiche("Soupe", "", "img/x_1.jpg")}
        p.save_recipes([r])
        return r

    def lancer(self):
        p.run_issues()
        p.close_issues()
        return p.load_recipes()

    def test_lien_de_site(self):
        self.issue("[recette] ajout", "par: Néo\nhttps://www.marmiton.org/r_1.aspx?utm_source=app#avis")
        r, = self.lancer()
        self.assertEqual((r["plateforme"], r["statut"], r["auteur_video"]), ("site", "ok", "marmiton.org"))
        self.assertEqual(r["url"], "https://www.marmiton.org/r_1.aspx")
        self.assertTrue((p.ROOT / r["image"]).exists())
        self.assertIn("Gratin d'hiver", self.gemini[0][-1]["text"])
        self.assertIn("Cuire 1 h.", self.gemini[0][-1]["text"])
        self.assertEqual(self.issues[1]["state"], "closed")

    def test_site_qui_refuse(self):
        self.page = Reponse("non", 403)
        self.issue("[recette] ajout", "par: Néo\nhttps://site.fr/a")
        r, = self.lancer()
        self.assertEqual(r["statut"], "a_completer")
        self.assertIn("capture d'écran", r["note"])

    def test_photos_lues_puis_effacees(self):
        photos = [os.urandom(200000), jpeg("green")]
        n = self.photo(photos)
        self.assertGreater(len(self.comments[n]), 80)
        self.reponse["photo_du_plat"] = 2
        r, = self.lancer()
        lues = [base64.b64decode(x["inline_data"]["data"]) for x in self.gemini[0][:-1]]
        self.assertEqual(lues, photos)
        self.assertEqual((r["plateforme"], r["statut"], r["url"]), ("photo", "ok", ""))
        self.assertTrue((p.ROOT / r["image"]).exists())
        self.assertEqual(self.comments[n], [])
        self.assertEqual({i["state"] for i in self.issues.values()}, {"closed"})

    def test_plus_de_100_morceaux(self):
        photo = os.urandom(500000)
        n = self.photo([photo])
        self.assertGreater(len(self.comments[n]), 200)
        self.lancer()
        self.assertEqual(base64.b64decode(self.gemini[0][0]["inline_data"]["data"]), photo)
        self.assertEqual(self.comments[n], [])

    def test_page_de_livre_jamais_publiee(self):
        self.photo([jpeg("white")])
        r, = self.lancer()
        self.assertIsNone(r["image"])

    def test_photo_renvoyee_deux_fois(self):
        self.photo([jpeg("blue")])
        self.photo([jpeg("blue")])
        self.assertEqual(len(self.lancer()), 1)

    def test_quota_garde_les_photos(self):
        self.reponse = p.Transient("quota")
        n = self.photo([jpeg("blue")])
        self.assertEqual(self.lancer(), [])
        self.assertTrue(self.comments[n])
        self.assertEqual(self.issues[n + 1]["state"], "open")

    def test_envoi_coupe_nettoye(self):
        vieux, ferme, recent = (self.issue("[photo] données", "x", date=d) for d in
                                ("2020-01-01T00:00:00Z", "2020-01-01T00:00:00Z", "2099-01-01T00:00:00Z"))
        self.issues[ferme]["state"] = "closed"
        self.reponse = p.Transient("quota")
        attendu = self.photo([jpeg("blue")])
        self.issues[attendu]["created_at"] = "2020-01-01T00:00:00Z"
        for n in (vieux, ferme, recent):
            self.comments[n] = [{"id": n * 1000, "body": "photo 1/1 1/2\nAAAA", "user": MOI}]
        self.lancer()
        self.assertEqual([bool(self.comments[n]) for n in (vieux, ferme, recent, attendu)], [False, False, True, True])
        self.assertEqual(self.issues[vieux]["state"], "closed")

    def test_photo_incomplete_reste_visible(self):
        n = self.photo([jpeg("blue")])
        self.comments[n].pop()
        r, = self.lancer()
        self.assertEqual(r["statut"], "a_completer")
        self.assertIn("renvoie-la", r["note"])

    def test_abandon_reste_visible(self):
        self.reponse = p.Transient("quota")
        self.photo([jpeg("blue")], date="2020-01-01T00:00:00Z")
        self.issue("[recette] ajout", "par: Néo\nhttps://site.fr/a", date="2020-01-01T00:00:00Z")
        self.assertEqual([r["statut"] for r in self.lancer()], ["a_completer"] * 2)

    def test_modifier_tout(self):
        self.recette()
        data = {"titre": "Velouté", "temps_min": 20, "portions": 2, "type": "entrée", "etapes": ["Mixer."],
                "ingredients": [{"nom": "2 courges", "base": "courge"}], "id": "pirate"}
        self.modif(data, jpeg("green"))
        r, = self.lancer()
        self.assertEqual({k: r[k] for k in data}, {**data, "id": "x_1"})
        self.assertEqual((r["statut"], r["version"], self.gemini), ("ok", 5, []))
        self.assertRegex(r["image"], r"^img/x_1-[0-9a-f]{8}\.jpg$")
        self.assertEqual([f.name for f in p.IMG_DIR.iterdir()], [Path(r["image"]).name])
        self.assertEqual({i["state"] for i in self.issues.values()}, {"closed"})
        self.assertFalse(any(self.comments.values()))

    def test_modifier_sans_toucher_la_photo(self):
        self.recette()
        self.modif({"titre": "Velouté"})
        self.assertEqual(self.lancer()[0]["image"], "img/x_1.jpg")

    def test_retirer_la_photo(self):
        self.recette()
        self.modif({"titre": "Velouté", "image": None})
        self.assertIsNone(self.lancer()[0]["image"])
        self.assertEqual(list(p.IMG_DIR.iterdir()), [])

    def test_nouvelle_photo_incomplete(self):
        self.recette()
        self.modif({"titre": "Velouté"}, jpeg("green"))
        self.comments[1].pop()
        r, = self.lancer()
        self.assertEqual((r["titre"], r["image"]), ("Velouté", "img/x_1.jpg"))
        self.assertIn("renvoie-la", r["note"])

    def test_reanalyse_garde_la_photo_choisie(self):
        self.recette()
        self.modif({}, jpeg("green"))
        self.issue("[recette] réanalyse", json.dumps({"action": "reessayer", "id": "x_1"}))
        r, = self.lancer()
        self.assertEqual(r["titre"], "Gratin")
        self.assertIn("x_1-", r["image"])

    def test_publication_remplace_la_photo(self):
        def git(ou, *a):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=ou, check=True,
                                  capture_output=True, text=True, encoding="utf-8").stdout
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        git(t.name, "init", "-q", "--bare", "-b", "main", "en-ligne.git")
        git(t.name, "clone", "-q", "en-ligne.git", "copie")
        d = Path(t.name) / "copie"
        git(d, "config", "user.name", "t")
        git(d, "config", "user.email", "t@t")
        with mock.patch.object(p, "ROOT", d), mock.patch.object(p, "DATA", d / "data" / "recipes.json"), \
                mock.patch.object(p, "IMG_DIR", d / "img"):
            self.recette()
            git(d, "add", ".")
            git(d, "commit", "-qm", "départ")
            git(d, "push", "-q", "origin", "HEAD:main")
            self.modif({"titre": "Velouté"}, jpeg("green"))
            with mock.patch.dict(os.environ, GITHUB_ACTIONS="1"):
                r, = self.lancer()
        fichiers = git(Path(t.name) / "en-ligne.git", "ls-tree", "-r", "--name-only", "main").split()
        self.assertEqual(sorted(fichiers), ["data/recipes.json", r["image"]])
        self.assertIn("Velouté", git(Path(t.name) / "en-ligne.git", "show", "main:data/recipes.json"))

    def test_identifiants_des_videos_inchanges(self):
        self.assertEqual(p.canonical("https://www.instagram.com/reel/ABC/?igsh=x")[0], "ig_ABC")
        self.assertEqual(p.canonical("https://www.tiktok.com/@a/video/12?x=1")[0], "tt_12")
        self.assertEqual(sources.lien_propre("https://A.fr/?id=12&utm_source=x#h"), "https://a.fr/?id=12")


if __name__ == "__main__":
    unittest.main()
