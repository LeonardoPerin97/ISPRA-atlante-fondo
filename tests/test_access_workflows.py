"""Access boundaries and durable review, through the actual HTTP endpoints."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from http.cookies import SimpleCookie
from html import unescape
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import re
import json
import os
import sqlite3
import subprocess
import sys

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import event, func, insert, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import access_web, catalogue_merge, consultation, contributions, import_sources
from app.accounts import new_password
from app.config import settings
from app.database import ACCOUNT_TABLES, build_engine, init_db
from app.export_catalog import export_catalog
from app.factory import create_app
from app.import_validation import validate_workbook
from app.models import (
    Account, Base, Contribution, ContributionEvent, Document, DocumentLink, DocumentMerge,
    DocumentOrigin, DocumentRedirect, DocumentVisibilityEvent, ImportValidationGeneration,
)
from test_catalogue_workflows import xlsx

HOME = "/gestione-catalogo/importazioni"
VOCAB = "/gestione-catalogo/vocabolari"


class Hidden(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.values = {}
        self.textarea = None
        self.feed(page.text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        name = attrs.get("name")
        if tag == "textarea" and name and name.startswith("valore:"):
            self.textarea = name
            self.values[name] = ""
        if tag == "input" and name == "manuale" and attrs.get("value") and (
            "checked" in attrs or (attrs.get("type") == "hidden" and "disabled" not in attrs)):
            self.values[name] = attrs["value"]
        if tag == "input" and attrs.get("type") == "hidden" and name in {"csrf","revisione","impronta","conferma","confronto","anteprima","role","active","username"}:
            self.values.setdefault(attrs["name"], attrs.get("value", ""))


    def handle_data(self, data):
        if self.textarea:
            self.values[self.textarea] += data

    def handle_endtag(self, tag):
        if tag == "textarea":
            self.textarea = None


def form(page):
    return Hidden(page).values


class AccessWorkflows(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.password = "Una password personale di prova"
        cls.encoded = new_password(cls.password)

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.engine = build_engine(f"sqlite:///{Path(tmp.name)/'catalogo.sqlite3'}")
        self.addCleanup(self.engine.dispose)
        init_db(self.engine)
        with Session(self.engine) as db, db.begin():
            for name, role in (("ada","admin"), ("ugo","admin"), ("bea","contributore"),
                               ("lea","contributore"), ("leo","lettore")):
                db.add(Account(username=name,role=role,password_hash=self.encoded))
        self.app = create_app(self.engine)

    def client(self, name):
        client = TestClient(self.app)
        self.addCleanup(client.close)
        token = form(client.get("/accesso"))["csrf"]
        result = client.post("/accesso",data={"csrf":token,"username":name,"password":self.password})
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.url.path,"/")
        return client

    def upload(self, client, raw):
        response = client.post(HOME, data={"csrf":form(client.get(HOME))["csrf"]},
            files={"file":("contributo.xlsx", raw, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
        self.assertEqual(response.status_code,200,response.text[:100])
        return response.url.path

    def submit(self, client, path, **extras):
        return client.post(path+"/conferma",data=form(client.get(path))|extras)

    def document_count(self):
        with Session(self.engine) as db:
            return db.scalar(select(func.count()).select_from(Document))

    def test_browser_sources_with_separators_roundtrip_through_update_excel(self):
        admin = self.client("ada")
        title = "Documento con fonti"
        path = self.upload(admin, xlsx({"titolo": title, "area_regione": "Lazio"}))
        self.assertIn("Pubblicato", self.submit(admin, path).text)
        edit = "/gestione-catalogo/schede/AF-00001/modifica"
        target = "https://example.org/rapporto"
        label = "Report | Appendice :: Parte A"
        preview = admin.post(edit, data=form(admin.get(edit)) | {
            "titolo": title, "area_regione": "Lazio",
            "fonte_tipo": "pagina_pubblicazione", "fonte_etichetta": label, "fonte_destinazione": target,
        })
        self.assertIn("/anteprima/", preview.url.path)
        self.assertLess(admin.post(preview.url.path, data=form(preview)).status_code, 400)
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(select(DocumentLink.label)), label)
        with TemporaryDirectory() as folder:
            exported = Path(folder) / "aggiornamento.xlsx"
            self.assertEqual(export_catalog(exported, self.engine.url.render_as_string(hide_password=False), ["AF-00001"]), 1)
            checked = validate_workbook(exported.read_bytes(), exported.name, self.engine)
        self.assertTrue(checked.ok, checked.errors)
        self.assertEqual(checked.plans[0]["operazione"], "invariato")
        self.assertEqual(json.loads(checked.rows[0].data["_state"])["riferimenti"], [
            {"link_type": "pagina_pubblicazione", "label": label, "target": target},
        ])

    def test_confirmation_survives_an_unrelated_publication(self):
        admin, other, owner = (self.client(user) for user in ("ada", "ugo", "bea"))
        path = self.upload(owner, xlsx({"titolo": "Studio di Orvieto", "area_regione": "Umbria"}))
        self.assertIn("In attesa di approvazione", self.submit(owner, path).text)
        before = form(admin.get(path))
        separate = self.upload(other, xlsx({"titolo": "Studio vulcanologico dell’Etna", "area_regione": "Sicilia"}))
        self.assertIn("Pubblicato", self.submit(other, separate).text)
        self.assertEqual(form(admin.get(path))["impronta"], before["impronta"])
        self.assertIn("Pubblicato", admin.post(path + "/conferma", data=before).text)
        self.assertEqual(self.document_count(), 2)

    def test_confirmation_warns_when_the_plan_changes(self):
        admin = self.client("ada")
        path = self.upload(admin, xlsx({"titolo": "Titolo originale", "area_regione": "Lazio"}))
        shown = admin.get(path)
        field = re.search(r'name="valore:([^"]+:titolo)"', shown.text)[1]
        response = admin.post(path + "/conferma", data=form(shown) | {
            "manuale": field, f"valore:{field}": "Titolo aggiornato",
        })
        self.assertIn("L’anteprima è cambiata.", response.text)
        self.assertEqual(self.document_count(), 0)
        self.assertIn("Pubblicato", self.submit(admin, path).text)

    def test_public_excel_preserves_filter_order_and_links_across_batches(self):
        with self.engine.begin() as db:
            db.execute(insert(Document), [
                {"id": f"AF-{n:05d}", "title": f"Rilievo {n:03d}", "publication_year": 2020}
                for n in range(1, 261)
            ] + [{"id": "AF-00261", "title": "Rilievo escluso", "publication_year": 2019}])
            db.execute(insert(DocumentLink), [
                {"document_id": "AF-00001", "link_type": "pdf", "label": "Rapporto", "target": "https://example.org/fonte.pdf"},
            ])
        with TestClient(self.app) as guest:
            response = guest.get("/documenti/risultati.xlsx?year_from=2020&sort=title_desc")
        self.assertEqual(response.status_code, 200)
        book = load_workbook(BytesIO(response.content))
        self.addCleanup(book.close)
        sheet = book["Risultati"]
        self.assertEqual([cell.value for cell in sheet["B"][1:]], [f"Rilievo {n:03d}" for n in range(260, 0, -1)])
        self.assertEqual(sheet.auto_filter.ref, "A1:K261")
        self.assertEqual(sheet.freeze_panes, "C2")
        self.assertEqual(sheet["J261"].hyperlink.target, "https://example.org/fonte.pdf")
        with BytesIO(response.content) as stream:
            compact = load_workbook(stream, read_only=True)
            self.assertEqual(compact["Risultati"].max_row, 261)
            compact.close()

    def test_oversized_editor_form_returns_a_readable_page(self):
        admin = self.client("ada")
        path = self.upload(admin, xlsx({"titolo": "Studio in bozza", "area_regione": "Lazio"}))
        fields = form(admin.get(path))
        response = admin.post(path + "/rivalida", data=fields | {"nota": "a" * 1024 * 1024})
        self.assertEqual(response.status_code, 413)
        self.assertIn("text/html", response.headers["content-type"])
        self.assertIn("Apri e salva una riga alla volta", response.text)
        self.assertEqual(form(admin.get(path))["revisione"], fields["revisione"])

    def test_guest_reads_published_catalogue_and_workflows_require_login(self):
        admin, contributor = self.client("ada"), self.client("bea")
        original = xlsx({"titolo": "Indagine pubblicata", "area_regione": "Lazio", "riferimento_riga": "FZ_07"},
                        fields=("titolo", "area_regione", "riferimento_riga"))
        published = self.upload(admin, original)
        self.submit(admin, published)
        duplicate = self.upload(contributor, original)
        self.assertIn("File già importato", contributor.get(duplicate).text)
        detail = admin.get("/documents/AF-00001").text
        self.assertIn("Foglio Documenti · riga 2 ·", detail)
        self.assertNotIn("FZ_07", detail)
        self.assertIn("Caricato da <strong>ada</strong>", detail)
        pending = self.upload(contributor, xlsx({"titolo": "Scheda in revisione", "area_regione": "Lazio"}))
        self.submit(contributor, pending)
        with TestClient(self.app) as guest:
            for url in ("/", "/documents/AF-00001", "/filtri/comuni?q=Roma", "/documenti/risultati.xlsx"):
                with self.subTest(url=url):
                    self.assertEqual(guest.get(url, follow_redirects=False).status_code, 200)
            self.assertFalse(guest.cookies)
            self.assertEqual(self.document_count(), 1)
            self.assertNotIn("Scheda in revisione", guest.get("/").text)
            self.assertNotIn("Provenienza delle importazioni", guest.get("/documents/AF-00001").text)
            self.assertNotIn(">Vocabolari</a>", guest.get("/").text)
            for url in ("/api/documents", "/api/documents/AF-00001", "/api/stats", "/api/filters",
                        "/api/municipalities", "/api/territories/regione", "/docs", "/redoc", "/openapi.json"):
                with self.subTest(url=url):
                    self.assertEqual(guest.get(url).status_code, 404)
            for url in (VOCAB, "/gestione-catalogo/schede/territori/regione", HOME, pending, pending+"/originale", pending+"/rapporto", "/account",
                        "/gestione-catalogo/schede", "/gestione-catalogo/doppioni"):
                self.assertEqual(guest.get(url, follow_redirects=False).status_code, 303)
            for url in (HOME, pending+"/conferma", pending+"/rivalida", pending+"/decisione",
                        "/account/inviti", VOCAB, "/esci"):
                self.assertEqual(guest.post(url, follow_redirects=False).status_code, 303)
            self.assertEqual(self.document_count(), 1)

    def test_ownership_and_read_only_endpoints(self):
        reader, owner, colleague = self.client("leo"), self.client("bea"), self.client("lea")
        path = self.upload(owner,xlsx({"titolo":"Dati preliminari","area_regione":"Lazio"}))
        for suffix in ("","/originale","/rapporto","/vocabolari"):
            self.assertEqual(colleague.get(path+suffix).status_code,404)
            self.assertEqual(reader.get(path+suffix).status_code,403)
        self.assertNotIn("contributo.xlsx",colleague.get(HOME).text)
        self.assertEqual(reader.get(VOCAB).status_code, 403)
        self.assertNotIn(">Vocabolari</a>", reader.get("/").text)
        self.assertIn(">Vocabolari</a>", owner.get("/").text)
        self.assertEqual(owner.get(VOCAB).status_code, 200)
        self.assertNotIn("Aggiungi un parametro", owner.get(VOCAB).text)
        geo = "/gestione-catalogo/schede/territori/regione?q=Lazio"
        self.assertEqual(owner.get(geo).status_code, 403)
        self.assertEqual(self.client("ada").get(geo).status_code, 200)
        self.assertNotIn("Genera invito",owner.get("/").text)
        for url in ("/account",HOME,"/gestione-catalogo/schede","/gestione-catalogo/doppioni"):
            self.assertEqual(reader.get(url).status_code,403)
        for url in (VOCAB,"/account/inviti",path+"/decisione","/gestione-catalogo/doppioni/conferma"):
            self.assertEqual(owner.post(url,data={"csrf":form(owner.get(HOME))["csrf"]}).status_code,403)
        self.assertEqual(owner.post(path+"/conferma",data={"csrf":""}).status_code,403)
        self.assertEqual(reader.get("/documenti/risultati.xlsx").status_code,200)
        self.assertEqual(self.document_count(),0)
        update = xlsx({"id_catalogo":"AF-00001","titolo":"Cambio"},fields=("id_catalogo","titolo"))
        self.assertEqual(owner.post(HOME,data={"csrf":form(owner.get(HOME))["csrf"]},
                         files={"file":("agg.xlsx",update)}).status_code,403)

    def test_shared_web_link_is_visible_to_contributor_and_decided_by_admin(self):
        owner, admin, reader = self.client("bea"), self.client("ada"), self.client("leo")
        link = "https://example.org/studi/fondo"
        original = self.upload(admin, xlsx({"titolo": "Prima ricognizione", "area_regione": "Lazio",
                                           "link_documento": link}))
        self.assertIn("Pubblicato", self.submit(admin, original).text)
        path = self.upload(owner, xlsx({"titolo": "Indagine successiva", "area_regione": "Umbria",
                                       "link_documento": link, "anno": "2016-2018"}))
        preview = owner.get(path)
        self.assertIn("Stesso link alla fonte", preview.text)
        self.assertIn("AF-00001 · Prima ricognizione", preview.text)
        self.assertNotIn('name="doppione:', preview.text)
        self.assertEqual(reader.get(path).status_code, 403)
        correction = {"manuale": "2:anno", "valore:2:anno": "2021"}
        checked = owner.post(path + "/rivalida", data=form(preview) | correction)
        self.assertIn("Stesso link alla fonte", checked.text)
        self.assertNotIn('name="doppione:', checked.text)
        case, = owner.get(path + "/rapporto").json()["duplicati"]["casi"]
        self.assertEqual(case["candidati"][0]["segnali"], ["stesso_link"])
        choice = {"doppione:" + case["id"]: "mantieni_separato"}
        self.assertEqual(self.submit(owner, path, **(correction | choice)).status_code, 403)
        self.assertIn("In attesa di approvazione", self.submit(owner, path, **correction).text)
        self.assertEqual(self.document_count(), 1)
        unresolved = self.submit(admin, path, **correction)
        self.assertIn("Integra nel documento AF-00001", unresolved.text)
        self.assertEqual(self.document_count(), 1)
        admin.post(path + "/rivalida", data=form(unresolved) | correction | choice)
        self.assertIn("Pubblicato", self.submit(admin, path, **(correction | choice)).text)
        self.assertEqual(self.document_count(), 2)

    def test_restart_and_rejected_snapshot(self):
        owner, admin = self.client("bea"), self.client("ada")
        original = xlsx({"titolo":"Studio", "area_regione":"Lazio"})
        path = self.upload(owner,original)
        self.assertEqual(owner.get(path+"/originale").content,original)
        saved = owner.post(path+"/rivalida",data=form(owner.get(path))|{
            "manuale":"2:titolo","valore:2:titolo":"Studio riveduto"})
        self.assertIn("Studio riveduto", saved.text)
        self.app = create_app(self.engine)
        owner = self.client("bea")
        self.assertIn("Studio riveduto",owner.get(path).text)
        self.submit(owner,path,nota="Controllare i territori")
        report = owner.get(path+"/rapporto").json()
        self.assertEqual(report["rows"][0]["titolo"],"Studio riveduto")
        locked = owner.post(path+"/rivalida",data={"csrf":form(owner.get(HOME))["csrf"],"revisione":"precedente"})
        self.assertIn(locked.status_code,(403,409))
        self.assertEqual(admin.post(path+"/decisione",data=form(admin.get(path))|
                                    {"decisione":"rejected","nota":""}).status_code,422)
        closed = admin.post(path+"/decisione",data=form(admin.get(path))|{
            "decisione":"rejected","posizione":"Riga 2","nota":"Fuori ambito."})
        self.assertIn("Respinto",closed.text)
        self.assertEqual(owner.get(path+"/rapporto").json(),report)
        self.assertEqual(self.document_count(),0)

    def test_withdrawal_competes_with_publication(self):
        owner, admin, other = self.client("bea"), self.client("ada"), self.client("lea")
        path = self.upload(owner, xlsx({"titolo": "Ricerca pronta", "area_regione": "Lazio"}))
        self.submit(owner, path)
        withdrawal = owner.get(path + "/ritira")
        self.assertIn("Vuoi ritirare il contributo?", withdrawal.text)
        self.assertIn("In attesa di approvazione", owner.get(path).text)
        self.assertEqual(other.get(path + "/ritira").status_code, 404)
        self.assertEqual(owner.post(path + "/ritira", data=form(withdrawal) | {"csrf": ""}).status_code, 403)
        self.assertEqual(admin.post(path + "/ritira", data=form(admin.get(path))).status_code, 403)
        approval = form(admin.get(path))

        def post(operation):
            user, suffix, values = operation
            return user.post(path + suffix, data=values, follow_redirects=False)

        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(post, (
                (owner, "/ritira", form(withdrawal)), (admin, "/conferma", approval),
            )))
        self.assertCountEqual([response.status_code for response in result], [303, 409])
        with Session(self.engine) as db:
            state = db.get(Contribution, path.rsplit("/", 1)[-1]).state
        self.assertEqual(state, "draft" if result[0].status_code == 303 else "published")
        self.assertEqual(self.document_count(), int(state == "published"))
        self.assertEqual(owner.post(path + "/ritira", data=form(withdrawal)).status_code, 409)

    def test_filters_and_counts_cover_all_matching_contributions(self):
        admin, owner = self.client("ada"), self.client("bea")
        with Session(self.engine) as db, db.begin():
            ids = dict(db.execute(select(Account.username, Account.id)).all())
            for index in range(29):
                author = "bea" if index < 27 else "lea"
                state = "published" if index in {26, 28} else "pending"
                db.add(Contribution(id=f"test-{index:02d}", owner_id=ids[author], state=state,
                                    revision="versione-iniziale", filename=f"{author}-{index:02d}.xlsx",
                                    workbook=b"", decisions={}))
        status_path = f"{HOME}?autore={ids['bea']}&stato=pending"
        first = admin.get(status_path).text
        self.assertIn("<strong>1</strong>Contributi pubblicati", first)
        self.assertIn("<strong>26</strong>Contributi in attesa", first)
        self.assertIn(f"autore={ids['bea']}&amp;stato=pending&amp;pagina=2", first)
        self.assertNotIn("bea-26.xlsx", first)
        self.assertNotIn("lea-27.xlsx", first)
        self.assertIn("Contributi in attesa", admin.get(status_path + "&pagina=2").text)
        published = admin.get(f"{HOME}?stato=published").text
        self.assertIn("bea-26.xlsx", published)
        self.assertIn("lea-28.xlsx", published)
        self.assertNotIn("lea-27.xlsx", published)
        contributor = owner.get(f"{HOME}?autore={ids['lea']}&stato=published").text
        self.assertIn("bea-26.xlsx", contributor)
        self.assertNotIn("lea-28.xlsx", contributor)
        self.assertNotIn('name="autore"', contributor)

    def test_return_to_contributions_keeps_filters_and_list_page(self):
        owner, admin = self.client("bea"), self.client("ada")
        path = self.upload(owner, xlsx({"titolo": "Da ritrovare", "area_regione": "Lazio"}))
        self.submit(owner, path)
        with Session(self.engine) as db, db.begin():
            author = db.scalar(select(Account.id).where(Account.username == "bea"))
            for index in range(25):
                db.add(Contribution(id=f"recente-{index}", owner_id=author, state="pending",
                                    revision="iniziale", filename=f"recente-{index}.xlsx", workbook=b"", decisions={}))

        def link(page, label):
            match = re.search(r'href="([^"]+)">' + re.escape(label) + r'</a>', page.text)
            self.assertIsNotNone(match, label)
            return unescape(match[1])

        filters = {"stato": "pending", "autore": str(author), "pagina": "2"}
        listing = admin.get(HOME, params=filters)
        detail = admin.get(link(listing, "contributo.xlsx"))
        self.assertEqual(detail.url.path, path)
        # The same file can be open independently from another list view.
        other = admin.get(link(admin.get(HOME, params={"stato": "pending", "pagina": 2}), "contributo.xlsx"))
        self.assertNotIn("autore", parse_qs(urlsplit(link(other, "Torna ai contributi")).query))
        save = unescape(re.search(r'<form action="([^"]+/rivalida[^"]*)"', detail.text)[1])
        saved = admin.post(save, data=form(detail))
        back = urlsplit(link(saved, "Torna ai contributi"))
        self.assertEqual((back.path, back.fragment), (HOME, "elenco-contributi"))
        self.assertEqual(parse_qs(back.query), {k: [v] for k, v in filters.items()})
        self.assertIn("Pagina 2", admin.get(back.geturl()).text)
        fallback = owner.get(path, params={"elenco_autore": author, "elenco_pagina": "-2", "elenco_stato": "xyz"})
        self.assertEqual(urlsplit(link(fallback, "Torna ai contributi")).query, "")

    def test_reconciled_duplicate_summary_and_editorial_comparison(self):
        owner, admin = self.client("bea"), self.client("ada")
        row = {"titolo": "Rapporto sui valori di fondo", "anno": 2022, "tipologia_documento": "dataset",
               "tipo_fondo": "naturale", "matrice_1": "Rocce", "link_documento": "https://example.org/fondo.pdf",
               "note": "Nota nel catalogo", "area_regione": "Lazio"}
        self.submit(admin, self.upload(admin, xlsx(row)))
        for decision, source, updated, integrated in (
            ("published", "catalogo", 0, 1),
            ("published", "contributo", 1, 0),
            ("returned", "catalogo", 0, 0),
        ):
            with self.subTest(decision=decision, source=source):
                path = self.upload(owner, xlsx(row | {"note": f"Nota proposta {decision} {source}"}))
                self.submit(owner, path)
                preview = admin.get(path)
                key = re.search(r'name="doppione:(DUP-[a-f0-9]+)"', preview.text)[1]
                choices = {f"doppione:{key}": "scheda:0", f"scelta:{key}:0:note": source}
                checked = admin.post(path + "/rivalida", data=form(preview) | choices)
                if decision == "returned":
                    admin.post(path + "/decisione", data=form(checked) | {"decisione": decision, "nota": "Verifica la nota."})
                    self.assertIn("Integrazione proposta nel documento AF-00001.", owner.get(path).text)
                else:
                    self.submit(admin, path, **choices)
                    published = owner.get(path)
                    self.assertIn("Riga integrata nel documento AF-00001.", published.text)
                    summary = published.text.split('aria-label="Esito della pubblicazione">', 1)[1].split("\n</div>", 1)[0]
                    self.assertIn("<strong>0</strong>Documenti aggiunti", summary)
                    self.assertIn(f"<strong>{updated}</strong>Documenti aggiornati", summary)
                    self.assertIn(f"<strong>{integrated}</strong>Righe integrate senza modifiche", summary)
                    self.assertNotIn("<small>", summary)
                    self.assertEqual(self.document_count(), 1)
                    with Session(self.engine) as db:
                        self.assertEqual(db.scalar(select(func.count()).select_from(DocumentOrigin)), 2 + updated)

    def test_contribution_list_shows_published_updates_and_protects_corrections(self):
        admin, owner, other = (self.client(name) for name in ("ada", "bea", "lea"))
        original = self.upload(owner, xlsx({"titolo": "Studio originale", "area_regione": "Lazio"}))
        self.submit(owner, original)
        self.assertEqual(owner.get(original + "/correzioni").status_code, 404)
        self.submit(admin, original)
        reviewed = owner.get(original + "/correzioni")
        self.assertEqual(reviewed.status_code, 200)
        self.assertIn("Torna al contributo", reviewed.text)
        self.assertNotIn("Accorpamenti successivi", reviewed.text)
        self.assertEqual(other.get(original + "/correzioni").status_code, 404)
        self.assertIn("Accorpamenti successivi", admin.get(original + "/correzioni").text)
        update = self.upload(admin, xlsx({"id_catalogo": "AF-00001", "titolo": "Studio aggiornato"},
                                        fields=("id_catalogo", "titolo")))
        self.assertIn("Pubblicato", self.submit(admin, update).text)
        listing = admin.get(HOME + "?stato=published").text
        self.assertIn("<strong>2</strong>Contributi pubblicati", listing)
        self.assertNotIn('id="storico-importazioni"', listing)
        self.assertIn('data-label="Documenti aggiunti">0</td>', listing)
        self.assertIn('data-label="Documenti aggiornati">1</td>', listing)
        self.assertEqual(self.document_count(), 1)

    def test_published_warnings_are_linked_from_history_and_use_archived_report(self):
        owner, admin, other = (self.client(name) for name in ("bea", "ada", "lea"))
        path = self.upload(owner, xlsx(*(
            {"titolo": f"Scheda di prova {index}", "area_regione": "Lazio"} for index in range(1, 8)
        )))
        preview = owner.get(path).text
        self.assertIn("<h2>Documenti nel file</h2>", preview)
        self.assertEqual(
            re.findall(r'<span class="import-row-location">(.*?)</span>', preview),
            [f"<strong>Riga {line}</strong>" for line in range(2, 9)],
        )
        self.submit(owner, path)
        self.assertEqual(owner.get(path + "/avvisi").status_code, 404)
        self.assertIn("Pubblicato", self.submit(admin, path).text)
        archived = owner.get(path + "/rapporto").json()
        count = sum(issue["severity"] == "warning" for issue in archived["issues"])
        self.assertGreater(count, contributions.HISTORY_PAGE_SIZE)
        detail = owner.get(path, params={"elenco_stato": "published", "elenco_pagina": 2})
        self.assertIn("<p>7 documenti</p>", detail.text)
        self.assertNotIn("avvisi all’ultima verifica", detail.text)
        history = detail.text.split('id="cronologia-contributo"', 1)[1]
        link = unescape(re.search(r'href="([^"]+)">Vedi avvisi \(' + str(count) + r'\)</a>', history)[1])
        self.assertEqual(other.get(link).status_code, 404)
        with patch.object(contributions, "validate", side_effect=AssertionError("Avvisi da leggere dal rapporto")):
            first = owner.get(link)
            self.assertEqual(first.status_code, 200)
            self.assertIn(f"{count} avvisi registrati", first.text)
            self.assertIn("Nessun riferimento alla fonte indicato", first.text)
            self.assertIn("<h1>Avvisi</h1>", first.text)
            self.assertIn("Riga 2 · Colonna <code>", first.text)
            self.assertNotIn("Foglio Documenti", first.text)
            self.assertIn("Pagina 1 di 2", first.text)
            second = owner.get(link + "&pagina=2")
            self.assertIn("Pagina 2 di 2", second.text)
            self.assertIn("Riga 8 · Colonna <code>", second.text)
            back = urlsplit(unescape(re.search(r'href="([^"]+)">Torna al contributo</a>', second.text)[1]))
            self.assertEqual((back.path, back.fragment), (path, "cronologia-contributo"))
            self.assertEqual(parse_qs(back.query), {"elenco_stato": ["published"], "elenco_pagina": ["2"]})
            self.assertEqual(admin.get(link).status_code, 200)

    def test_simultaneous_approval_saves_once(self):
        owner, a, b = self.client("bea"), self.client("ada"), self.client("ugo")
        path = self.upload(owner,xlsx({"titolo":"Ricerca comune","area_regione":"Lazio"}))
        self.submit(owner,path)
        forms = [(c, form(c.get(path))) for c in (a,b)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda pair: pair[0].post(path+"/conferma",data=pair[1]), forms))
        self.assertTrue(any(r.status_code==200 and "Pubblicato" in r.text for r in results))
        with Session(self.engine) as db:
            events=db.scalars(select(ContributionEvent).where(ContributionEvent.action=="published")).all()
            self.assertEqual(len(events),1)
            snap=events[0].snapshot["rapporto"]
            self.assertEqual(snap["import"]["inserted"],1)
            self.assertEqual(snap["rows"][0]["id_catalogo"],"AF-00001")
            self.assertEqual(len(db.scalars(select(DocumentOrigin)).all()),1)
        self.assertEqual(self.document_count(),1)
        self.assertIn("Caricato da <strong>bea</strong>", a.get("/documents/AF-00001").text)

    def test_catalogue_changed_and_missing_parameter_require_admin(self):
        owner, admin = self.client("bea"), self.client("ada")
        raw=xlsx({"titolo":"Studio dei suoli regionali","area_regione":"Lazio","anno":2023,
                  "matrice_1":"Rocce","parametri_matrice_1":"TRACCIANTEQ"})
        path=self.upload(owner,raw)
        self.submit(owner,path,nota="Chiedo di registrare TRACCIANTEQ.")
        self.assertIn("In attesa di approvazione",owner.get(path).text)
        self.assertIn("TRACCIANTEQ",admin.get(path).text)
        actual=form(admin.get(VOCAB))
        answer=admin.post(VOCAB,data=actual|{"azione":"parametro","codice":"TRACCIANTEQ","etichetta":"Tracciante Q"})
        self.assertEqual(answer.status_code,200)
        checked=admin.post(path+"/rivalida",data=form(admin.get(path)))
        reviewed=form(checked)
        other=self.upload(admin,xlsx({"titolo":"Studio dei suoli regionali","area_regione":"Lazio","anno":2023}))
        self.submit(admin,other)
        refresh=admin.post(path+"/conferma",data=reviewed)
        self.assertIn("Possibile doppione",refresh.text)
        self.assertEqual(self.document_count(),1)
        case=admin.get(path+"/rapporto").json()
        # The submitted version keeps its diagnostic after the vocabulary has changed.
        self.assertIn("unknown_parameter",{i["code"] for i in case["issues"]})
        key=re.search(r'name="doppione:(DUP-[a-f0-9]+)"',admin.get(path).text).group(1)
        choice={"doppione:"+key:"mantieni_separato"}
        admin.post(path+"/rivalida",data=form(refresh)|choice)
        self.submit(admin,path,**choice)
        self.assertEqual(self.document_count(),2)
        comparison = owner.get(path).text
        self.assertIn("Modifiche prima della pubblicazione", comparison)
        self.assertIn("TRACCIANTEQ (da verificare)", comparison)
        self.assertIn("Riga pubblicata come documento distinto.", comparison)

    def test_revoked_sessions_invitations_and_last_admin(self):
        admin, reader = self.client("ada"), self.client("leo")
        with Session(self.engine) as db:
            rows = {a.username: a.id for a in db.scalars(select(Account))}
        csrf = form(admin.get("/account"))["csrf"]

        def review(name, role, active):
            url = f"/account/{rows[name]}/accesso"
            return url, admin.post(url, data={"csrf": csrf, "role": role, "active": active})

        for role, active in (("admin", "0"), ("lettore", "1")):
            self.assertEqual(review("ada", role, active)[1].status_code, 422)
        url, preview = review("leo", "lettore", "0")
        self.assertIn("Conferma modifica dei permessi", preview.text)
        self.assertNotIn(">Accedi</a>", reader.get("/").text)
        self.assertEqual(admin.post(url, data=form(preview) | {"role": "admin"}).status_code, 409)
        self.assertEqual(admin.post(url, data=form(preview)).status_code, 200)
        self.assertIn(">Accedi</a>", reader.get("/").text)
        self.assertEqual(reader.get(HOME, follow_redirects=False).status_code, 303)

        other = self.client("ugo")
        url, preview = review("ugo", "lettore", "1")
        previous = other.post(f"/account/{rows['ada']}/accesso", data={
            "csrf": form(other.get("/account"))["csrf"], "role": "contributore", "active": "1"
        })
        self.assertIn("Conferma modifica dei permessi", previous.text)
        self.assertIn("Permessi aggiornati.", admin.post(url, data=form(preview)).text)
        self.assertEqual(other.post(f"/account/{rows['ada']}/accesso", data=form(previous),
                                    follow_redirects=False).status_code, 303)
        self.assertEqual(review("ada", "lettore", "1")[1].status_code, 422)
        self.assertEqual(admin.get("/account").status_code, 200)

        def invitation(name="nuovo", role="admin"):
            return admin.post("/account/inviti", data={"csrf": csrf, "username": name, "role": role})

        def issue(preview):
            result = admin.post("/account/inviti", data=form(preview))
            self.assertEqual(result.status_code, 200)
            return result.text.split("data-invite-code>")[1].split("<")[0]

        initial = invitation()
        self.assertIn("Conferma invito", initial.text)
        self.assertNotIn("data-invite-code", initial.text)
        with Session(self.engine) as db:
            self.assertIsNone(db.scalar(select(Account).where(Account.username == "nuovo")))
        first = issue(initial)
        renewal = invitation()
        self.assertIn("Conferma rinnovo invito", renewal.text)
        second = issue(renewal)
        self.assertEqual(admin.post("/account/inviti", data=form(renewal)).status_code, 409)
        visitor = TestClient(self.app)
        self.addCleanup(visitor.close)

        def activate(code):
            return visitor.post("/attiva", data=form(visitor.get("/attiva")) | {"code": code, "password": self.password})

        self.assertEqual(activate(first).status_code, 422)
        with Session(self.engine) as db:
            rows["nuovo"] = db.scalar(select(Account.id).where(Account.username == "nuovo"))
        url, disable = review("nuovo", "admin", "0")
        self.assertIn("gli eventuali inviti revocati", disable.text)
        self.assertEqual(admin.post(url, data=form(disable)).status_code, 200)
        self.assertEqual(activate(second).status_code, 422)
        self.assertIn("nuovo invito", review("nuovo", "admin", "1")[1].text)
        third = issue(invitation())
        self.assertEqual(activate(third).status_code, 200)
        self.assertEqual(activate(third).status_code, 422)

    def test_concurrent_admin_confirmations_keep_an_active_admin(self):
        ada, ugo = self.client("ada"), self.client("ugo")
        with Session(self.engine) as db:
            ids = dict(db.execute(select(Account.username, Account.id)).all())
        operations = []
        for actor, target in ((ada, "ugo"), (ugo, "ada")):
            url = f"/account/{ids[target]}/accesso"
            csrf = form(actor.get("/account"))["csrf"]
            preview = actor.post(url, data={"csrf": csrf, "role": "admin", "active": "0"})
            self.assertIn("Conferma modifica dei permessi", preview.text)
            operations.append((actor, url, form(preview)))

        def confirm(operation):
            actor, url, data = operation
            return actor.post(url, data=data, follow_redirects=False)

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(confirm, operations))
        self.assertEqual(sum("salvato=1" in r.headers.get("location", "") for r in responses), 1)
        with Session(self.engine) as db:
            active_admins = db.scalars(select(Account).where(
                Account.active.is_(True), Account.role == "admin", Account.password_hash.is_not(None)
            )).all()
        self.assertEqual(len(active_admins), 1)

    def test_withdrawn_document_is_private_and_restore_preserves_identity(self):
        admin, contributor = self.client("ada"), self.client("bea")
        path = self.upload(admin, xlsx({
            "titolo": "Studio da ritirare", "area_regione": "Lazio",
            "matrice_1": "Suolo e sottosuolo", "parametri_matrice_1": "Arsenico",
            "link_documento": "https://example.org/studio",
        }))
        self.submit(admin, path)
        identity = "AF-00001"
        legacy = "AF-00999"
        with Session(self.engine) as db, db.begin():
            db.add(DocumentRedirect(source_id=legacy, target_id=identity))
        document = f"/documents/{identity}"
        edit = f"/gestione-catalogo/schede/{identity}"
        change = edit + "/visibilita"
        history = edit + "/storico-modifiche"
        data = form(admin.get(change))
        self.assertTrue(data["revisione"])
        with Session(self.engine) as db:
            checksum = db.scalar(select(DocumentOrigin.batch_sha256))
        traced_url = f"/?importazione={checksum}"
        self.assertEqual(contributor.get(change).status_code, 403)
        self.assertEqual(contributor.post(change, data=data | {"motivo": "Prova"}).status_code, 403)
        self.assertEqual(admin.post(change, data=data).status_code, 422)
        self.assertEqual(admin.post(change, data=data | {"csrf": "", "motivo": "Prova"}).status_code, 403)

        with TestClient(self.app) as guest:
            self.assertEqual(guest.get(f"/documents/{legacy}", follow_redirects=False).status_code, 307)
            self.assertIn("Studio da ritirare", guest.get("/").text)
            self.assertIn("Arsenico (As)", guest.get("/").text)
            withdrawn = admin.post(change, data=data | {"motivo": "Riferimento da verificare"})
            self.assertIn("Documento ritirato dal catalogo", withdrawn.text)
            self.assertEqual(admin.post(change, data=data | {"motivo": "Ritiro ripetuto"}).status_code, 409)

            for url in (document, f"/documents/{legacy}"):
                self.assertEqual(guest.get(url, follow_redirects=False).status_code, 404)
                self.assertEqual(contributor.get(url, follow_redirects=False).status_code, 404)
            home = guest.get("/").text
            self.assertNotIn("Studio da ritirare", home)
            self.assertNotIn("Arsenico (As)", home)
            traced = guest.get(traced_url)
            self.assertEqual(traced.status_code, 200)
            self.assertNotIn("contributo.xlsx", traced.text)
            match = re.search(r"areaCounts: (\{[^\n]+\})", home)
            self.assertIsNotNone(match)
            self.assertTrue(all(not counts for counts in json.loads(match[1]).values()))
            export = guest.get("/documenti/risultati.xlsx")
            with BytesIO(export.content) as stream:
                book = load_workbook(stream, read_only=True)
                self.assertEqual(book["Risultati"].max_row, 1)
                book.close()
            self.assertEqual(admin.get(edit + "/modifica").status_code, 409)
            self.assertEqual(contributor.get(history).status_code, 403)
            self.assertIn("Riferimento da verificare", admin.get(history).text)
            update = validate_workbook(xlsx({"id_catalogo": identity, "titolo": "Studio aggiornato"},
                                           fields=("id_catalogo", "titolo")), "aggiornamento.xlsx", self.engine)
            self.assertIn("withdrawn_catalogue_id", {issue.code for issue in update.errors})

            restored = admin.post(change, data=form(admin.get(change)) | {"motivo": "Fonte verificata"})
            self.assertIn("Documento ripristinato nel catalogo.", restored.text)
            self.assertIn("Studio da ritirare", guest.get(document).text)
            self.assertEqual(guest.get(f"/documents/{legacy}", follow_redirects=False).status_code, 307)
            self.assertIn("Arsenico (As)", guest.get("/").text)
            log = admin.get(history).text
            self.assertIn("Fonte verificata", log)
            self.assertIn("Riferimento da verificare", log)
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(select(DocumentOrigin.document_id)), identity)
        self.assertEqual(self.document_count(), 1)

    def test_upgrade_from_pre_account_catalogue_preserves_documents(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "precedente.sqlite3"
            legacy = build_engine(f"sqlite:///{path}")
            try:
                new_models = (*ACCOUNT_TABLES, DocumentVisibilityEvent, ImportValidationGeneration)
                new_tables = {model.__table__ for model in new_models}
                Base.metadata.create_all(legacy, tables=[
                    table for table in Base.metadata.sorted_tables if table not in new_tables
                ])
                with Session(legacy) as db, db.begin():
                    db.add(Document(id="AF-00001", title="Documento storico"))
                init_db(legacy)
                init_db(legacy)
                with sqlite3.connect(path) as db:
                    self.assertEqual(db.execute("select title from documents").fetchone()[0], "Documento storico")
                    self.assertEqual(db.execute("select count(*) from accounts").fetchone()[0], 0)
            finally:
                legacy.dispose()

    def test_note_delivery_and_return_comparison_survive_resubmission(self):
        author, admin = self.client("bea"), self.client("ada")
        path = self.upload(author, xlsx({"titolo": "Inviato", "area_regione": "Lazio"}))
        for note in ("Nota provvisoria", "", "Nota da consegnare"):
            response = author.post(path+"/rivalida", data=form(author.get(path)) | {"nota": note})
            self.assertIn(note + "</textarea>", response.text)
        self.submit(author, path)
        self.assertIn("Nota da consegnare", admin.get(path).text)
        admin.post(path+"/rivalida", data=form(admin.get(path)) |
                   {"manuale": "2:titolo", "valore:2:titolo": "Titolo verificato"})
        response = admin.post(path+"/decisione", data=form(admin.get(path)) |
                              {"decisione": "returned", "nota": "Controlla il titolo."})
        self.assertEqual(response.status_code, 200)
        response = author.get(path)
        self.assertIn("Versione restituita", response.text)
        returned = re.search(r'href="([^"]+/restituzioni/\d+)"', response.text)[1]
        self.assertIn("Titolo verificato", author.get(returned).text)
        self.assertEqual(self.client("lea").get(returned).status_code, 404)
        self.submit(author, path)
        self.submit(admin, path, nota="Verifica completata")
        self.assertIn("La pubblicazione riprende il contenuto dell’ultimo invio", author.get(path).text)
        self.assertIn("Verifica completata", author.get(path).text)
        self.assertIn("Versione restituita", author.get(returned).text)

    def test_years_expired_login_and_unchanged_update(self):
        guest = TestClient(self.app)
        self.addCleanup(guest.close)
        expired = guest.post("/accesso", data={"csrf": "precedente"})
        self.assertEqual(expired.status_code, 403)
        self.assertIn("Il modulo è scaduto", expired.text)
        self.assertTrue(form(expired)["csrf"])
        years = guest.get("/?q=latina&year_from=2024&year_to=2021")
        self.assertEqual(years.status_code, 422)
        self.assertIn('value="latina"', years.text)
        self.assertIn('aria-invalid="true"', years.text)
        self.assertNotIn("0 documenti catalogati", years.text)
        self.assertEqual(guest.get("/documenti/risultati.xlsx?year_from=2024&year_to=2021").status_code, 422)
        admin = self.client("ada")
        self.submit(admin, self.upload(admin, xlsx({"titolo":"Stabile", "area_regione":"Lazio"})))
        path = self.upload(admin, xlsx({"id_catalogo":"AF-00001", "titolo":"Stabile"}, fields=("id_catalogo","titolo")))
        result = self.submit(admin, path)
        self.assertIn("Verifica conclusa, nessuna modifica", result.text)
        self.assertIn('/documents/AF-00001"', result.text)
        self.assertNotIn("Vai ai documenti nell’elenco", result.text)
        self.assertIn('Verifica conclusa, nessuna modifica', admin.get(HOME+"?stato=unchanged").text)
        self.assertEqual(admin.get(path+"/rapporto").json()["import"]["committed"],0)

    def test_bibliographic_warning_is_optional_and_role_specific_blocks(self):
        admin, author = self.client("ada"), self.client("bea")
        row = {"titolo": "Studio idrico", "anno":"2020", "autore":"Ente", "area_regione":"Lazio"}
        path = self.upload(admin, xlsx(row | {"note": "Prima"}, row | {"note": "Seconda"}))
        self.assertIn("Avviso bibliografico",admin.get(path).text)
        self.assertIn("Pubblicato", self.submit(admin,path).text)
        self.assertEqual(self.document_count(),2)
        path = self.upload(author,xlsx(row | {"titolo":"Nuovo","matrice_1":"Rocce","parametri_matrice_1":"SCONOSCIUTO"}))
        page = author.get(path)
        self.assertIn('<span class="import-badge review">Verifica dell’amministratore</span>', page.text)
        self.assertIn("Parametro da verificare dall’amministratore", page.text)
        self.assertIn("Puoi inviare il contributo.", page.text)
        self.assertIn("<strong>1</strong> per l’amministratore", page.text)
        self.assertIn("<strong>0</strong> da rivedere", page.text)
        self.assertNotRegex(page.text, r'data-import-confirm\s+disabled')
        self.assertRegex(author.get(path + "?segnalate=1").text, r'data-review-row="Documenti:2"[^>]*hidden')
        self.submit(author,path)
        admin_view = admin.get(path).text
        self.assertNotIn("Parametro da verificare dall’amministratore", admin_view)
        mixed = self.upload(author, xlsx(row | {"titolo":"Caso misto", "anno":"incerto",
            "matrice_1":"Rocce", "parametri_matrice_1":"SCONOSCIUTO | " + "X" * 81}))
        mixed_page = author.get(mixed).text
        self.assertIn("Parametro da verificare dall’amministratore", mixed_page)
        self.assertIn("L’amministratore verificherà questo parametro dopo l’invio.", mixed_page)
        self.assertNotIn("Puoi inviare il contributo.", mixed_page)
        self.assertRegex(mixed_page, r'data-import-confirm\s+disabled')
        self.assertIn("<strong>1</strong> da rivedere", admin_view)
        self.assertRegex(admin_view, r'data-import-confirm\s+disabled')

    def test_filtered_excel_preview_and_jump_across_pages(self):
        admin = self.client("ada")
        for count in (3, 29):
            with self.subTest(count=count):
                rows = [{"titolo": f"Studio regionale {i}", "area_regione": "Lazio", "anno": 2020}
                        for i in range(count)]
                rows[-1].update(anno="incerto", area_regione="Lazio | Lazio")
                path = self.upload(admin, xlsx(*rows))
                page = admin.get(path, params={"segnalate": 1})
                line = count + 1
                self.assertIn('<span class="import-badge error">Da correggere</span>', page.text)
                self.assertNotIn("Blocca la pubblicazione", page.text)
                self.assertIn("<strong>1</strong> da rivedere", page.text)
                self.assertNotIn("Vai alla prima riga da rivedere", page.text)
                if count > 25:
                    self.assertNotIn('id="import-row-2"', page.text)
                else:
                    self.assertRegex(page.text, r'data-review-row="Documenti:2"[^>]*hidden')
                opened = admin.get(path, params={"vai_riga": line})
                self.assertRegex(opened.text, fr'id="import-row-{line}"[^>]*open')
                self.assertIn('Dati che saranno pubblicati', opened.text)
                self.assertIn('<span>errore nel campo</span> <strong><code>anno</code></strong>', opened.text)
                self.assertRegex(opened.text, (
                    r'<strong class="import-warning-label">Avviso</strong> campo</span> <strong><code>area_regione</code></strong></h3>'
                    r'\s*<p>Territorio ripetuto\. Verrà conservato una sola volta\.</p>'
                    r'\s*<p[^>]*>Valore letto · Lazio</p>'
                ))
                corrected = admin.post(path + "/rivalida", data=form(opened) | {
                    "riga_aperta": str(line), "segnalate": "1", "manuale": f"{line}:anno",
                    f"valore:{line}:anno": "2021",
                })
                self.assertEqual(corrected.status_code, 200)
                self.assertIn('<span class="import-badge ready">Pronto</span>', corrected.text)
                self.assertIn("<strong>0</strong> da rivedere", corrected.text)
                self.assertRegex(corrected.text, r'<mark class="diff-old">incerto</mark>')
                self.assertRegex(corrected.text, r'<mark class="diff-new">2021</mark>')

    def test_upgrade_from_editorial_database_restores_draft_note_and_no_write_outcome(self):
        with Session(self.engine) as db, db.begin():
            for identity, state in (("lavoro", "draft"), ("esito", "published")):
                db.add(Contribution(id=identity, filename="file.xlsx", owner_id=1, state=state,
                                    revision="precedente", workbook=b"file", decisions={}))
            db.flush()
            db.add(ContributionEvent(contribution_id="lavoro", actor_id=1, action="checked", note="Nota da consegnare"))
            db.add(ContributionEvent(contribution_id="esito", actor_id=1, action="published",
                                     snapshot={"rapporto":{"import":{"committed":0}}}))
        with self.engine.begin() as db:
            db.exec_driver_sql("ALTER TABLE contributions DROP COLUMN draft_note")
        init_db(self.engine)
        init_db(self.engine)
        with Session(self.engine) as db:
            self.assertEqual(db.get(Contribution, "lavoro").draft_note, "Nota da consegnare")
            self.assertEqual(db.get(Contribution, "esito").state, "unchanged")
            self.assertEqual(db.scalar(select(func.count()).select_from(ContributionEvent)), 2)

    def test_two_reviewers_field_authors_private_drafts_and_feedback(self):
        contributor, ada, ugo = (self.client(name) for name in ("bea", "ada", "ugo"))
        path = self.upload(contributor, xlsx({"titolo":"Prima", "area_regione":"Lazio"}))
        self.submit(contributor, path)
        start = form(ada.get(path))
        saved = ada.post(path+"/rivalida", data=start | {
            "manuale":"2:titolo", "valore:2:titolo":"Dopo", "bozza_motivo":"Accertamento privato",
            "bozza_posizione":"Riga 2, Titolo"})
        self.assertIn("Accertamento privato", saved.text)
        for client in (contributor, ugo):
            self.assertNotIn("Accertamento privato", client.get(path).text)
            self.assertNotIn("Accertamento privato", client.get(path+"/rapporto").text)
        # A different admin returns the checked draft.
        returned = ugo.post(path+"/decisione", data=form(ugo.get(path)) | {
            "decisione":"returned","nota":"Verifica il territorio.","posizione":"Riga 2, Territori"})
        self.assertEqual(returned.status_code, 200)
        shown = contributor.get(path)
        self.assertIn("Restituito da <strong>ugo</strong>", shown.text)
        self.assertIn("Modificato da ada", shown.text)
        self.assertIn("Apri la riga 2",shown.text)
        self.assertNotIn("Accertamento privato",shown.text)
        self.assertIn("Versione restituita", ugo.get(path+"?vai_riga=2").text)
        snapshot_link = re.search(r'href="([^"]+/restituzioni/\d+)"',shown.text)[1]
        self.submit(contributor, path)
        ugo.post(path+"/rivalida",data=form(ugo.get(path)) | {"manuale":"2:titolo","valore:2:titolo":"Pubblicazione"})
        self.submit(ada,path)
        self.assertIn("Modificato da ugo",contributor.get(path).text)
        self.assertIn("Modificato da ada",contributor.get(snapshot_link).text)
        self.assertNotIn("Modificato da ugo",contributor.get(snapshot_link).text)

    def test_independent_stale_edits_merge_without_approving(self):
        owner = self.client("bea")
        path = self.upload(owner, xlsx({"titolo":"Esempio", "area_regione":"Lazio"}))
        original = form(owner.get(path))
        owner.post(path+"/rivalida",data=original | {"manuale":"2:autore","valore:2:autore":"Primo autore"})
        resumed = owner.post(path+"/conferma",data=original | {"manuale":"2:note","valore:2:note":"Seconda nota"})
        self.assertEqual(resumed.status_code,200)
        self.assertIn("Modifiche riunite e salvate in bozza",resumed.text)
        row = owner.get(path+"/rapporto").json()["rows"][0]["normalizzato"]["scheda"]
        self.assertEqual((row["autore"],row["note"]),("Primo autore","Seconda nota"))
        self.submit(owner,path)
        late = owner.post(path+"/rivalida",data=original | {"manuale":"2:titolo","valore:2:titolo":"Dato recuperabile"})
        self.assertEqual(late.status_code,409)
        self.assertIn("Dato recuperabile",late.text)
        self.assertNotIn("Dato recuperabile",owner.get(path+"/rapporto").text)


    def test_new_writer_invalidates_pending_conflict_resolution(self):
        owner = self.client("bea")
        path = self.upload(owner, xlsx({"titolo": "Iniziale", "area_regione": "Lazio"}))
        original = form(owner.get(path))
        def edit(values, title):
            return values | {"manuale": "2:titolo", "valore:2:titolo": title}

        owner.post(path+"/rivalida", data=edit(original, "Primo salvataggio"))
        local = edit(original, "Titolo locale") | {"nota": "Una nota indipendente"}
        conflict = owner.post(path+"/rivalida", data=local)
        self.assertEqual(conflict.status_code, 409)
        token = re.search(r'name="(conflitto:[a-f0-9]+)"', conflict.text)[1]
        revision = re.search(r'name="confrontata" value="([^"]+)"', conflict.text)[1]
        owner.post(path+"/rivalida", data=edit(form(owner.get(path)), "Terza modifica"))
        newer = owner.post(path+"/rivalida", data=local | {"confrontata": revision, token: "mine"})
        self.assertEqual(newer.status_code, 409)
        self.assertIn("Terza modifica", newer.text)
        revision = re.search(r'name="confrontata" value="([^"]+)"', newer.text)[1]
        result = owner.post(path+"/rivalida", data=local | {"confrontata": revision, token: "saved"})
        self.assertEqual(result.status_code, 200)
        self.assertIn("Una nota indipendente", result.text)
        self.assertEqual(owner.get(path+"/rapporto").json()["rows"][0]["titolo"], "Terza modifica")

    def test_existing_database_retains_its_pending_contribution_after_upgrade(self):
        owner = self.client("bea")
        admin = self.client("ada")
        path = self.upload(owner, xlsx({"titolo": "Documento precedente", "area_regione": "Lazio"}))
        self.submit(owner, path, nota="Nota inviata con il documento")
        with self.engine.begin() as db:
            db.exec_driver_sql("ALTER TABLE contributions DROP COLUMN decision_drafts")
        init_db(self.engine)
        init_db(self.engine)
        self.assertIn("Nota inviata con il documento", admin.get(path).text)
        response = admin.post(path+"/decisione", data=form(admin.get(path)) | {
            "decisione": "decision_draft", "nota": "Bozza dopo aggiornamento"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("Bozza dopo aggiornamento", admin.get(path).text)
        self.assertNotIn("Bozza dopo aggiornamento", owner.get(path).text)
        self.assertEqual(owner.get(path+"/rapporto").json()["rows"][0]["titolo"], "Documento precedente")


    def test_withdrawal_comparison_archives_editorial_fields_and_survives_resubmission(self):
        owner, ada, ugo = (self.client(name) for name in ("bea", "ada", "ugo"))
        path = self.upload(owner, xlsx({"titolo": "Titolo spedito", "area_regione": "Lazio"}))
        self.submit(owner, path)
        ada.post(path+"/rivalida", data=form(ada.get(path)) | {
            "manuale": "2:titolo", "valore:2:titolo": "Titolo corretto da Ada", "bozza_motivo": "Appunto privato",
        })
        ugo.post(path+"/rivalida", data=form(ugo.get(path)) | {
            "manuale": "2:note", "valore:2:note": "Nota verificata da Ugo",
        })
        archived_submission = owner.get(path+"/rapporto").json()
        self.assertEqual(archived_submission["rows"][0]["titolo"], "Titolo spedito")
        draft = owner.post(path+"/ritira", data=form(owner.get(path+"/ritira")))
        self.assertIn("Confronta l’ultimo invio con la bozza riaperta", draft.text)
        link = re.search(r'href="([^"]+/ritiri/\d+)"', draft.text)[1]
        historical = owner.get(link)
        for value in ("Modifiche al ritiro", "Versione inviata", "Bozza riaperta", "Titolo spedito",
                      "Titolo corretto da Ada", "Modificato da ada", "Nota verificata da Ugo", "Modificato da ugo"):
            with self.subTest(value=value):
                self.assertIn(value, historical.text)
        self.assertNotIn("Appunto privato", historical.text)
        self.assertEqual(self.client("lea").get(link).status_code, 404)
        self.assertEqual(owner.get(link.replace("/ritiri/", "/restituzioni/")).status_code, 404)
        edited = owner.post(path+"/rivalida", data=form(owner.get(path)) | {
            "manuale": "2:titolo", "valore:2:titolo": "Titolo del nuovo invio",
        })
        self.assertIn("Titolo del nuovo invio", edited.text)
        self.submit(owner, path)
        result = self.submit(ada, path)
        self.assertIn("La pubblicazione riprende il contenuto dell’ultimo invio.", result.text)
        self.assertIn("Vedi i dati al ritiro", result.text)
        archived = owner.get(link).text
        self.assertIn("Titolo corretto da Ada", archived)
        self.assertNotIn("Titolo del nuovo invio", archived)

    def test_withdrawal_comparison_for_unchanged_and_older_drafts(self):
        owner = self.client("bea")
        path = self.upload(owner, xlsx({"titolo": "Pronto", "area_regione": "Lazio"}))
        self.submit(owner, path)
        draft = owner.post(path+"/ritira", data=form(owner.get(path+"/ritira")))
        link = re.search(r'href="([^"]+/ritiri/\d+)"', draft.text)[1]
        self.assertIn("La bozza riaperta coincide con la versione inviata prima del ritiro.", owner.get(link).text)
        with Session(self.engine) as db, db.begin():
            db.get(ContributionEvent, int(link.rsplit("/", 1)[1])).snapshot = None
        archived = owner.get(link)
        self.assertEqual(archived.status_code, 200)
        self.assertIn("Il confronto dei campi non è disponibile per questa versione.", archived.text)


    def test_stale_editorial_decisions_require_confirmation(self):
        owner, ada, ugo = (self.client(name) for name in ("bea", "ada", "ugo"))
        for action, notice, final_heading in (
            ("returned", "Richiesta di correzioni da confermare", "Correzioni richieste"),
            ("rejected", "Rifiuto da confermare", "Respinto"),
        ):
            with self.subTest(action=action):
                path = self.upload(owner, xlsx({"titolo": f"Studio {action}", "area_regione": "Lazio"}))
                self.submit(owner, path)
                old = form(ada.get(path))
                ugo.post(path+"/rivalida", data=form(ugo.get(path)) | {
                    "manuale": "2:titolo", "valore:2:titolo": f"Studio revisionato {action}",
                })
                reason = f"Motivo editoriale {action}"
                first = ada.post(path+"/decisione", data=old | {
                    "decisione": action, "posizione": "Riga 2, Titolo", "nota": reason,
                }, follow_redirects=False)
                self.assertEqual(first.status_code, 303)
                self.assertTrue(first.headers["location"].endswith("#decisione-contributo"))
                review = ada.get(first.headers["location"])
                self.assertIn(notice, review.text)
                self.assertIn(reason, review.text)
                self.assertIn("La pratica è ancora in attesa.", review.text)
                received = owner.get(path)
                self.assertIn("In attesa di approvazione", received.text)
                self.assertNotIn(reason, received.text)
                self.assertNotIn(notice, ugo.get(path).text)
                second = ada.post(path+"/decisione", data=form(review) | {
                    "decisione": action, "posizione": "Riga 2, Titolo", "nota": reason,
                })
                self.assertIn(final_heading, second.text)
                self.assertIn(reason, owner.get(path).text)

    def test_stale_editorial_decision_keeps_confirmation_notice_after_motive_conflict(self):
        owner, admin = self.client("bea"), self.client("ada")
        path = self.upload(owner, xlsx({"titolo": "Motivi concorrenti", "area_regione": "Lazio"}))
        self.submit(owner, path)
        original = form(admin.get(path))
        admin.post(path+"/decisione", data=original | {
            "decisione": "decision_draft", "nota": "Motivo già salvato",
        })
        conflict = admin.post(path+"/decisione", data=original | {
            "decisione": "returned", "nota": "Motivo dalla scheda precedente",
        })
        self.assertEqual(conflict.status_code, 409)
        self.assertIn("Richiesta di correzioni da confermare", conflict.text)
        choice = re.search(r'name="(conflitto:[a-f0-9]+)"', conflict.text)[1]
        revision = re.search(r'name="confrontata" value="([^"]+)"', conflict.text)[1]
        saved = admin.post(path+"/rivalida", data=original | {
            "bozza_motivo": "Motivo dalla scheda precedente", "bozza_posizione": "",
            "decisione_da_confermare": "returned", "confrontata": revision, choice: "mine",
        })
        self.assertIn("Richiesta di correzioni da confermare", saved.text)
        self.assertIn("Motivo dalla scheda precedente", saved.text)
        self.assertNotIn("Motivo dalla scheda precedente", owner.get(path).text)

    def test_rejected_report_links_to_last_submitted_version_with_its_date(self):
        owner, admin = self.client("bea"), self.client("ada")
        path = self.upload(owner, xlsx({"titolo": "Primo invio", "area_regione": "Lazio"}))
        self.submit(owner, path)
        owner.post(path+"/ritira", data=form(owner.get(path+"/ritira")))
        owner.post(path+"/rivalida", data=form(owner.get(path)) | {
            "manuale": "2:titolo", "valore:2:titolo": "Ultimo titolo inviato",
        })
        self.submit(owner, path)
        admin.post(path+"/rivalida", data=form(admin.get(path)) | {
            "manuale": "2:titolo", "valore:2:titolo": "Titolo in revisione",
        })
        rejection = admin.post(path+"/decisione", data=form(admin.get(path)) | {
            "decisione": "rejected", "nota": "Argomento fuori ambito.",
        })
        match = re.search(r'href="([^"]+/rapporto\?versione=\d+)">Rapporto dell’ultimo invio \(JSON\) · <time>([^<]+)</time>', rejection.text)
        self.assertIsNotNone(match)
        self.assertRegex(match[2], r"\d{2}/\d{2}/\d{4}")
        self.assertEqual(owner.get(match[1]).json()["rows"][0]["titolo"], "Ultimo titolo inviato")
        self.assertEqual(owner.get(path+"/rapporto").json(), owner.get(match[1]).json())
        self.assertNotIn("Titolo in revisione", owner.get(path+"/rapporto").text)


    def test_missing_session_inside_write_transaction_preserves_catalogue(self):
        admin, contributor = self.client("ada"), self.client("bea")
        path = self.upload(admin, xlsx(
            {"titolo": "Documento originale", "area_regione": "Lazio"},
            {"titolo": "Secondo documento", "area_regione": "Lazio"},
        ))
        self.submit(admin, path)
        pending = self.upload(contributor, xlsx({"titolo": "Da approvare", "area_regione": "Lazio"}))
        self.submit(contributor, pending)
        approval = form(admin.get(pending))
        edit = "/gestione-catalogo/schede/AF-00001/modifica"
        preview = admin.post(edit, data=form(admin.get(edit)) | {
            "titolo": "Modifica redazionale", "area_regione": "Lazio",
            "fonte_tipo": "auto", "fonte_etichetta": "", "fonte_destinazione": "",
        })
        self.assertIn("/anteprima/", preview.url.path)
        merge = "/gestione-catalogo/doppioni"
        comparison = admin.get(merge+"/confronta", params={"conserva": "AF-00001", "accorpa": "AF-00002"})
        merger = admin.post(merge+"/anteprima", data=form(comparison) | {
            "conserva": "AF-00001", "accorpa": "AF-00002", "scelta_0": "catalogo",
        })
        self.assertIn("anteprima", form(merger))

        original_session_lookup = access_web.current_session

        def session_unavailable_at_write(db, token):
            if db.in_transaction():
                connection = db.connection().connection.driver_connection
                self.assertTrue(connection.in_transaction)
                return None
            return original_session_lookup(db, token)

        vocabulary_data = form(admin.get(VOCAB)) | {
            "azione": "sinonimo", "codice": "AS", "sinonimo": "Arsenico di prova",
        }
        with patch.object(access_web, "current_session", side_effect=session_unavailable_at_write):
            for url, data in (
                (pending+"/conferma", approval),
                (preview.url.path, form(preview)),
                (merge+"/conferma", form(merger) | {"verificato": "si"}),
                (VOCAB, vocabulary_data),
            ):
                with self.subTest(url=url):
                    response = admin.post(url, data=data, follow_redirects=False)
                    self.assertEqual(response.status_code, 403)
                    self.assertIn("La sessione è scaduta o i permessi sono cambiati.", response.text)
        self.assertEqual(self.document_count(), 2)
        self.assertIn("Documento originale", admin.get("/documents/AF-00001").text)
        self.assertIn("In attesa di approvazione", contributor.get(pending).text)
        self.assertNotIn("Arsenico di prova", admin.get(VOCAB+"?q=AS").text)

        self.assertIn("Pubblicato", self.submit(admin, pending).text)
        self.assertEqual(self.document_count(), 3)

    def test_https_mode_requires_encrypted_access_and_sets_cookie_attributes(self):
        with patch("app.factory.settings", replace(settings, require_https=True)):
            secure_app = create_app(self.engine)
        with TestClient(secure_app, base_url="http://testserver") as plain:
            response = plain.get("/accesso")
            self.assertEqual(response.status_code, 400)
            self.assertNotIn("set-cookie", response.headers)
            self.assertEqual(plain.get("/health").status_code, 200)
            self.assertEqual(plain.get("/ready").json(), {"status": "ready"})

        with TestClient(secure_app, base_url="https://testserver") as https:
            entry = https.get("/accesso")
            cookies = SimpleCookie()
            for header in entry.headers.get_list("set-cookie"):
                cookies.load(header)
            self.assertTrue(cookies[access_web.PRELOGIN]["secure"])
            self.assertTrue(cookies[access_web.PRELOGIN]["httponly"])
            self.assertEqual(cookies[access_web.PRELOGIN]["samesite"], "strict")
            logged = https.post("/accesso", data={
                "csrf": form(entry)["csrf"], "username": "ada", "password": self.password,
            }, follow_redirects=False)
            self.assertEqual(logged.status_code, 303)
            self.assertEqual(logged.headers["location"], "https://testserver/")
            cookies = SimpleCookie()
            for header in logged.headers.get_list("set-cookie"):
                cookies.load(header)
            self.assertTrue(cookies[access_web.COOKIE]["secure"])
            self.assertTrue(cookies[access_web.COOKIE]["httponly"])
            self.assertEqual(cookies[access_web.COOKIE]["samesite"], "lax")
            self.assertEqual(https.get("/account").status_code, 200)


    def test_recent_preview_reuses_validation_and_workbook_reads(self):
        admin = self.client("ada")
        raw = xlsx({"titolo": "Studio iniziale", "area_regione": "Lazio"})
        import_sources.uploaded_excel_records.cache_clear()
        with (patch.object(contributions, "validate", wraps=contributions.validate) as validate,
              patch.object(import_sources, "open_workbook", wraps=import_sources.open_workbook) as read_book):
            path = self.upload(admin, raw)
            self.assertEqual(validate.call_count, 1)
            page = admin.get(path+"?vai_riga=2")
            self.assertEqual(validate.call_count, 1)
            saved = admin.post(path+"/rivalida", data=form(page) | {
                "manuale": "2:titolo", "valore:2:titolo": "Studio verificato",
            })
            self.assertIn("Studio verificato", saved.text)
            self.assertEqual(validate.call_count, 2)
            self.assertIn("Pubblicato", admin.post(path+"/conferma", data=form(saved)).text)
            self.assertEqual(validate.call_count, 3)
            self.assertEqual(read_book.call_count, 1)

    def test_recent_preview_expires_after_changes_from_another_catalogue_connection(self):
        admin = self.client("ada")
        link = "https://example.org/studi/caso-di-prova"
        first = self.upload(admin, xlsx({
            "titolo": "Documento in catalogo", "area_regione": "Lazio",
            "link_documento": link, "note": "Nota precedente",
        }))
        self.submit(admin, first)
        path = self.upload(admin, xlsx({
            "titolo": "Documento da confrontare", "area_regione": "Lazio",
            "link_documento": link, "note": "Nota del contributo",
            "matrice_1": "Rocce", "parametri_matrice_1": "TRACCIANTEZ",
        }))
        before = admin.get(path)
        self.assertIn("Parametro da verificare", before.text)

        other = build_engine(self.engine.url.render_as_string(hide_password=False))
        self.addCleanup(other.dispose)
        from app.parameter_admin import add_parameter
        with Session(other) as session, session.begin():
            add_parameter(session, "TRACCIANTEZ", "Tracciante Z")
        with patch.object(contributions, "validate", wraps=contributions.validate) as validate:
            updated = admin.get(path)
            self.assertEqual(validate.call_count, 1)
            self.assertNotIn("Parametro da verificare prima", updated.text)
            old_choice = re.search(r'name="doppione:(DUP-[a-f0-9]+)"', updated.text)[1]
            with Session(other) as session, session.begin():
                session.get(Document, "AF-00001").notes = "Testo della fonte aggiornato"
            revised = admin.get(path)
            self.assertEqual(validate.call_count, 2)
            new_choice = re.search(r'name="doppione:(DUP-[a-f0-9]+)"', revised.text)[1]
            self.assertNotEqual(new_choice, old_choice)
            self.assertIn("Testo della fonte aggiornato", revised.text)


    def test_process_health_and_catalogue_readiness_are_independent(self):
        with TestClient(self.app) as guest:
            self.assertEqual(guest.get("/ready").json(), {"status": "ready"})
            outage = OperationalError(None, None, sqlite3.OperationalError("database unavailable"))
            with patch.object(self.engine, "connect", side_effect=outage):
                self.assertEqual(guest.get("/health").json(), {"status": "ok"})
                unavailable = guest.get("/ready")
                self.assertEqual(unavailable.status_code, 503)
                self.assertEqual(unavailable.json(), {"status": "not_ready"})
            self.assertEqual(guest.get("/ready").status_code, 200)
            self.assertFalse(guest.cookies)

    def test_inactive_api_configuration_does_not_stop_catalogue_startup(self):
        with Session(self.engine) as db, db.begin():
            db.add(Document(id="AF-00001", title="Documento per la paginazione"))
        command = """
import re

from app.main import app
from fastapi.testclient import TestClient

with TestClient(app) as guest:
    page = guest.get("/")
    assert page.status_code == 200
    assert re.search(r'name="page_size"[^>]*value="10"', page.text)
    for path in ("/docs", "/openapi.json", "/api/documents"):
        assert guest.get(path).status_code == 404
"""
        completed = subprocess.run(
            [sys.executable, "-c", command],
            env=dict(os.environ, PAGE_SIZE="non-numerico", DATABASE_URL=str(self.engine.url), ATLANTE_REQUIRE_HTTPS="0"),
            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_excel_row_jump_accepts_whitespace_and_zeros_in_live_and_archived_reviews(self):
        owner, admin = self.client("bea"), self.client("ada")
        path = self.upload(owner, xlsx({"titolo": "Studio con riga da aprire", "area_regione": "Lazio"}))
        self.submit(owner, path)
        returned = admin.post(path+"/decisione", data=form(admin.get(path)) | {
            "decisione": "returned", "nota": "Verifica il titolo.", "posizione": "Riga 2",
        })
        self.assertEqual(returned.status_code, 200)
        for client, expected, missing in (
            (owner, r'id="import-row-2"[^>]*open', "Questa riga Excel non contiene un documento"),
            (admin, "Riga 2 · Versione restituita", "Riga non disponibile nella versione restituita"),
        ):
            with self.subTest(expected=expected):
                for value in ("2", " 02 ", "00000000000000000000002"):
                    response = client.get(path, params={"vai_riga": value})
                    self.assertEqual(response.status_code, 200)
                    self.assertRegex(response.text, expected)
                absent = client.get(path, params={"vai_riga": "0001"})
                self.assertEqual(absent.status_code, 200)
                self.assertIn(missing, absent.text)
                for value in ("", "0", "2e1", "due", "9999999999999"):
                    invalid = client.get(path, params={"vai_riga": value})
                    self.assertEqual(invalid.status_code, 200)
                    self.assertIn("Indica un numero di riga Excel valido.", invalid.text)

    def test_merge_preview_can_be_retried_after_rolled_back_write_and_used_once(self):
        admin = self.client("ada")
        path = self.upload(admin, xlsx(
            {"titolo": "Documento originale", "area_regione": "Lazio"},
            {"titolo": "Titolo da conservare", "area_regione": "Lazio"},
        ))
        self.submit(admin, path)
        merge = "/gestione-catalogo/doppioni"
        identities = {"conserva": "AF-00001", "accorpa": "AF-00002"}
        compare = admin.get(merge+"/confronta", params=identities)
        preview = admin.post(merge+"/anteprima", data=form(compare) | identities | {"scelta_0": "contributo"})
        confirmation = form(preview) | {"verificato": "si"}
        write = catalogue_merge.write_document_snapshot

        def interrupted(db, *args):
            write(db, *args)
            db.flush()
            raise OperationalError(None, None, sqlite3.OperationalError("temporary write error"))

        with patch.object(catalogue_merge, "write_document_snapshot", side_effect=interrupted), self.assertLogs(
            "app.catalogue_merge_web", level="ERROR",
        ):
            failed = admin.post(merge+"/conferma", data=confirmation)
        self.assertEqual(failed.status_code, 503)
        self.assertEqual(form(failed)["anteprima"], confirmation["anteprima"])
        self.assertIn("Puoi confermare di nuovo questa anteprima", failed.text)
        with Session(self.engine) as db:
            self.assertEqual(db.get(Document, "AF-00001").title, "Documento originale")
            self.assertIsNotNone(db.get(Document, "AF-00002"))
            self.assertEqual(db.scalar(select(func.count()).select_from(DocumentMerge)), 0)

        with TestClient(self.app) as other_tab, ThreadPoolExecutor(max_workers=2) as threads:
            other_tab.cookies.update(admin.cookies)
            attempts = [threads.submit(tab.post, merge+"/conferma", data=confirmation, follow_redirects=False)
                        for tab in (admin, other_tab)]
            self.assertEqual(sorted(attempt.result().status_code for attempt in attempts), [303, 409])
        with Session(self.engine) as db:
            self.assertEqual(db.get(Document, "AF-00001").title, "Titolo da conservare")
            self.assertIsNone(db.get(Document, "AF-00002"))
            self.assertEqual(db.scalar(select(func.count()).select_from(DocumentMerge)), 1)

    def test_temporary_review_bases_expire_with_phase_and_on_upgrade(self):
        owner, admin = self.client("bea"), self.client("ada")
        path = self.upload(owner, xlsx({"titolo": "Studio originale", "area_regione": "Lazio"}))
        self.submit(owner, path)
        admin.post(path+"/rivalida", data=form(admin.get(path)) | {
            "manuale": "2:titolo", "valore:2:titolo": "Studio aggiornato",
            "bozza_motivo": "Appunto riservato",
        })
        admin.post(path+"/decisione", data=form(admin.get(path)) | {
            "decisione": "decision_draft", "nota": "Secondo appunto riservato",
        })
        identity = path.rsplit("/", 1)[1]
        with Session(self.engine) as db:
            entries = db.scalars(select(ContributionEvent).where(
                ContributionEvent.contribution_id == identity, ContributionEvent.action == "checked",
            ).order_by(ContributionEvent.id)).all()
            first_id, last_id = entries[0].id, entries[-1].id
            old_snapshot = entries[0].snapshot
            base = entries[-1].snapshot["base"]
            self.assertIn("Appunto riservato", json.dumps(base["private"]))
            revision = base["revision"]
        init_db(self.engine)
        self.assertEqual(contributions.revision_base(self.engine, identity, revision), base)

        admin.post(path+"/decisione", data=form(admin.get(path)) | {
            "decisione": "returned", "nota": "Specifica il territorio.",
        })
        with Session(self.engine) as db, db.begin():
            first = db.get(ContributionEvent, first_id)
            last = db.get(ContributionEvent, last_id)
            self.assertEqual(first.snapshot, {"campi_modificati": old_snapshot["campi_modificati"]})
            self.assertNotIn("base", last.snapshot)
            self.assertIsNone(db.get(Contribution, identity).decision_drafts)
            # Simulate a completed phase saved by v4.0.19 before startup cleanup.
            first.snapshot = old_snapshot
        init_db(self.engine)
        with Session(self.engine) as db:
            self.assertNotIn("base", db.get(ContributionEvent, first_id).snapshot)
        page = owner.get(path).text
        self.assertIn("Studio aggiornato", page)
        self.assertIn("Modificato da ada", page)
        self.assertIn("Specifica il territorio.", page)

    def test_timeline_pages_and_archived_views_do_not_fetch_the_workbook(self):
        owner, admin = self.client("bea"), self.client("ada")
        raw = xlsx({"titolo": "Documento a più revisioni", "area_regione": "Lazio"})
        path = self.upload(owner, raw)
        self.submit(owner, path)
        admin.post(path+"/decisione", data=form(admin.get(path)) | {
            "decisione": "returned", "nota": "Richiesta originale visibile nella cronologia.",
        })
        identity = path.rsplit("/", 1)[1]
        with Session(self.engine) as db, db.begin():
            editor = db.scalar(select(Account.id).where(Account.username == "ada"))
            returned = db.scalar(select(ContributionEvent.id).where(
                ContributionEvent.contribution_id == identity, ContributionEvent.action == "returned"))
            db.add_all(ContributionEvent(contribution_id=identity, actor_id=editor, action="clarified",
                                        note=f"Precisazione numero {i:02d}") for i in range(1, 32))

        queried = []
        def track(_connection, _cursor, statement, _parameters, _context, _multiple):
            if statement.lstrip().upper().startswith("SELECT"):
                queried.append(statement.lower())

        event.listen(self.engine, "before_cursor_execute", track)
        try:
            first = admin.get(path).text
            self.assertIn("Pagina 1 di 2", first)
            self.assertEqual(first.count("<li><strong>Precisazione aggiunta"), 25)
            self.assertNotIn("Precisazione numero 01", first)
            second = admin.get(path+"?pagina_cronologia=2").text
            self.assertIn("Pagina 2 di 2", second)
            self.assertIn("Precisazione numero 31", second)  # current note remains visible at the top
            self.assertIn("Richiesta originale visibile nella cronologia.", second)
            snapshot = owner.get(path+f"/restituzioni/{returned}")
            self.assertIn("Richiesta originale visibile nella cronologia.", snapshot.text)
            self.assertEqual(owner.get(path+f"/rapporto?versione={returned}").status_code, 200)
            self.assertEqual(admin.get(path+"/vocabolari").status_code, 200)
            self.assertFalse(any("contributions.workbook" in sql for sql in queried))
            self.assertEqual(owner.get(path+"/originale").content, raw)
            self.assertEqual(sum("contributions.workbook" in sql for sql in queried), 1)
        finally:
            event.remove(self.engine, "before_cursor_execute", track)

    def test_catalogue_statistics_reuse_by_filters_and_refresh_after_writes(self):
        admin = self.client("ada")
        path = self.upload(admin, xlsx(*(
            {"titolo": f"Studio territoriale {i:02d}", "area_regione": "Lazio", "anno": 2020+i}
            for i in range(12)
        )))
        self.submit(admin, path)
        queried = []
        def track(_connection, _cursor, statement, _parameters, _context, _multiple):
            queried.append(statement.lower())

        event.listen(self.engine, "before_cursor_execute", track)
        try:
            with patch.object(consultation, "statistics", wraps=consultation.statistics) as aggregate:
                first = admin.get("/?region=Lazio&page_size=5").text
                self.assertIn("12 documenti catalogati", first)
                self.assertEqual(aggregate.call_count, 1)
                queried.clear()
                second = admin.get("/?region=Lazio&page_size=5&page=2").text
                self.assertIn("12 documenti catalogati", second)
                self.assertNotIn("Studio territoriale 11", second)
                self.assertEqual(aggregate.call_count, 1)
                self.assertFalse(any("count(" in sql and "documents" in sql for sql in queried))
                admin.get("/?region=Lazio&page_size=4&sort=title_asc")
                self.assertEqual(aggregate.call_count, 1)
                self.assertIn("1 documento catalogato", admin.get("/?region=Lazio&year_from=2031").text)
                self.assertEqual(aggregate.call_count, 2)

                change = "/gestione-catalogo/schede/AF-00001/visibilita"
                admin.post(change, data=form(admin.get(change)) | {"motivo": "Verifica della fonte"})
                after = admin.get("/?region=Lazio&page_size=5").text
                self.assertIn("11 documenti catalogati", after)
                self.assertEqual(aggregate.call_count, 3)
        finally:
            event.remove(self.engine, "before_cursor_execute", track)
