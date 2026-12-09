"""Real browser regressions. Run with unittest discovery and the browser_*.py pattern."""
from io import BytesIO
import os
import socket
import sqlite3
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest import TestCase
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

from openpyxl import load_workbook
from playwright.sync_api import expect, sync_playwright

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Document
from app.accounts import local_account
from app.database import build_engine, init_db
from test_catalogue_workflows import xlsx


ROOT = Path(__file__).resolve().parents[1]
IMPORT_PATH = "/gestione-catalogo/importazioni"


class BrowserWorkflows(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "catalogo.sqlite3"
        self.engine = build_engine(f"sqlite:///{self.database}")
        self.addCleanup(self.engine.dispose)
        init_db(self.engine)
        local_account(self.engine, "create-admin", "amministratore", "Password browser di prova")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        self.base = f"http://127.0.0.1:{port}"
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port), "--log-level", "warning"],
            cwd=ROOT, env={**os.environ, "DATABASE_URL": f"sqlite:///{self.database.as_posix()}"},
        )
        self.addCleanup(server.wait, 15)
        self.addCleanup(server.terminate)
        deadline = monotonic() + 20
        while True:
            try:
                with urlopen(self.base + "/health", timeout=1):
                    break
            except URLError:
                if server.poll() is not None or monotonic() > deadline:
                    self.fail("Il server di test non si è avviato.")
                sleep(0.1)
        playwright = sync_playwright().start()
        self.addCleanup(playwright.stop)
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_EXECUTABLE_PATH"))
        self.addCleanup(browser.close)
        self.browser = browser
        self.page = browser.new_page(viewport={"width": 1366, "height": 900})
        self.login(self.page, "amministratore", "Password browser di prova")

    def login(self, page, name, password):
        page.goto(self.base + "/accesso")
        page.get_by_label("Nome utente").fill(name)
        page.get_by_label("Password", exact=True).fill(password)
        page.get_by_role("button", name="Accedi", exact=True).click()
        expect(page.locator(".session-identity strong")).to_have_text(name)

    def document_count(self):
        with Session(self.engine) as db:
            return db.scalar(select(func.count()).select_from(Document))

    def upload(self, raw):
        self.page.goto(self.base + IMPORT_PATH)
        self.page.locator("#excel-file").set_input_files({
            "name": "prova.xlsx",
            "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "buffer": raw,
        })
        self.page.get_by_role("button", name="Controlla il file").click()
        expect(self.page.get_by_role("heading", name="Anteprima dell’importazione")).to_be_visible()

    def confirm(self):
        self.page.locator("[data-import-confirm]").click()
        expect(self.page.get_by_role("heading", name="Pubblicato", exact=True)).to_be_visible()

    def test_row_badge_tracks_the_last_unsaved_correction_and_undo(self):
        self.upload(xlsx({"titolo": "Metalli nei comuni del Lazio", "area_regione": "Lazio",
                          "area_comune": "Frascat", "anno": "incerto"}))
        row = self.page.locator("[data-review-row]")
        row.locator("summary").first.click()
        badge = row.locator(".import-row-status .import-badge")
        suggestion = row.get_by_role("button", name="Sostituisci con Frascati / Roma / Lazio")
        suggestion.click()
        expect(row.get_by_role("heading", name="Correzione da salvare · area_comune")).to_be_visible()
        expect(badge).to_have_text("Da correggere")
        row.get_by_role("button", name="Apri Anno di pubblicazione in Modifica i dati").click()
        row.get_by_role("spinbutton", name="Anno di pubblicazione", exact=True).fill("2022")
        expect(badge).to_have_text("Correzione da salvare")
        row.get_by_role("button", name="Annulla", exact=True).click()
        expect(badge).to_have_text("Da correggere")
        suggestion.click()
        expect(badge).to_have_text("Correzione da salvare")
        self.page.get_by_role("button", name="Salva e verifica").click()
        expect(badge).to_have_text("Pronto")

    def test_long_excel_text_can_be_saved_without_javascript(self):
        text = "Informazioni di dettaglio sul documento. " * 720
        self.upload(xlsx(*({"titolo": f"Rilievo territoriale {n:02d}", "area_regione": "Lazio",
                            "note": text, "sintesi": text} for n in range(25))))
        context = self.browser.new_context(java_script_enabled=False, storage_state=self.page.context.storage_state())
        self.addCleanup(context.close)
        page = context.new_page()
        page.goto(self.page.url)
        expect(page.locator("a#import-row-2")).to_be_visible()
        page.locator("a#import-row-2").click()
        row = page.locator("#import-row-2")
        row.get_by_text("Modifica i dati", exact=True).click()
        row.locator('textarea[name$=":titolo"]').fill("Titolo aggiornato senza JavaScript")
        with page.expect_response(lambda response: response.url.endswith("/rivalida")) as saved:
            page.get_by_role("button", name="Salva e verifica").click()
        self.assertEqual(saved.value.status, 303)
        expect(page.locator("#import-row-2[open]")).to_contain_text("Titolo aggiornato senza JavaScript")
        expect(page.locator("a#import-row-3")).to_be_visible()

    def test_explicit_clear_matches_preview_and_saved_document(self):
        self.upload(xlsx({"titolo": "Prima", "note": "Nota precedente", "autore": "Ente",
                          "area_regione": "Lazio"}))
        self.confirm()
        self.upload(xlsx({"id_catalogo": "AF-00001", "titolo": "Dopo", "note": "Nota precedente"},
                         fields=("id_catalogo", "titolo", "note", "autore")))
        row = self.page.locator("[data-review-row]")
        row.locator("summary").first.click()
        row.get_by_text("Modifica i dati", exact=True).click()
        row.locator('textarea[name$=":note"]').fill("")
        self.page.locator("[data-import-recheck]").click()
        compare = row.locator("[data-update-changes]")
        compare.locator("summary").click()
        note = compare.get_by_role("row").filter(has=self.page.get_by_role("rowheader", name="Note"))
        expect(note.get_by_role("cell").first).to_have_text("Nota precedente")
        expect(note.get_by_role("cell").last).to_have_text("Campo svuotato")
        self.confirm()
        with Session(self.engine) as db:
            saved = db.get(Document, "AF-00001")
            self.assertEqual(saved.title, "Dopo")
            self.assertFalse(saved.notes)
            self.assertEqual(saved.authors, "Ente")

    def test_applied_corrections_share_one_preview_and_keep_their_origin(self):
        self.upload(xlsx({"titolo": "Studio iniziale", "area_regione": "Lazio",
                          "tipo_fondo": "Rocce", "matrice_1": "Rocce"}))
        expect(self.page.locator("#review-note")).to_have_count(0)
        row = self.page.locator("[data-review-row]")
        row.locator("summary").first.click()
        choose = row.get_by_text("Applica la proposta", exact=True)
        address = self.page.url
        choose.click()
        expect(self.page.locator("[data-import-status-title]")).to_have_text("Modifiche non salvate")
        expect(self.page.locator("[data-import-status-title]")).to_be_visible()
        row.get_by_text("Annulla", exact=True).click()
        expect(choose).to_be_visible()
        expect(row.locator(".applied-correction")).to_have_count(0)
        expect(self.page.locator("[data-import-status-title]")).not_to_have_text("Modifiche non salvate")
        self.assertEqual(self.page.url, address)
        choose.click()
        row.get_by_text("Modifica i dati", exact=True).click()
        row.locator('textarea[name$=":titolo"]').fill("Studio corretto")
        self.page.locator("[data-import-recheck]").click()
        box = row.locator(".applied-correction")
        expect(box).to_have_count(1)
        expect(box.locator("summary")).to_have_text("Correzione applicata")
        box.locator("summary").click()
        expect(box.locator("dt")).to_have_text(["Valore nel file", "Valore corretto"] * 2)
        expect(box.locator("dd")).to_have_text(["Rocce", "—", "Studio iniziale", "Studio corretto"])
        self.confirm()
        expect(self.page.get_by_role("link", name="Scarica il rapporto JSON")).to_have_count(0)
        expect(self.page.get_by_role("link", name="Rapporto JSON di questa versione")).to_have_count(1)
        self.page.get_by_role("link", name="Vedi correzioni").click()
        self.page.locator("details").filter(has_text="Riga 2").locator("summary").click()
        table = self.page.get_by_role("table")
        expect(table.get_by_role("row").filter(has_text="Proposta accettata")).to_contain_text("Rocce")
        manual = table.get_by_role("row").filter(has_text="Modifica del campo")
        expect(manual).to_contain_text("Studio iniziale")
        expect(manual).to_contain_text("Studio corretto")

    def test_long_import_history_paginates_and_wraps_on_mobile(self):
        from app.database import build_engine
        from app.import_assistance import ReviewDecisions
        from app.import_validation import validate_workbook
        from app.importer import commit_import

        engine = build_engine(f"sqlite:///{self.database}")
        self.addCleanup(engine.dispose)
        note = "Valore " + "lunghissimo" * 65
        raw = xlsx(*({"titolo": f"Indagine {n}", "area_regione": "Lazio", "note": note}
                     for n in range(27)))
        initial = validate_workbook(raw, "storico-lungo.xlsx", engine)
        manual = {("Documenti", line): ({"note": note + " verificato"}, "Verifica") for line in range(2, 29)}
        checked = validate_workbook(raw, "storico-lungo.xlsx", engine,
                                   decisions=ReviewDecisions(initial.sha256, "", frozenset(), manual))
        self.assertTrue(checked.ok, checked.errors)
        commit_import(checked, None, approved_plan=checked.approval_hash, engine=engine)
        self.page.goto(self.base + IMPORT_PATH + "?stato=published")
        expect(self.page.get_by_role("heading", name="Storico delle importazioni")).to_have_count(0)
        self.page.get_by_role("link", name="storico-lungo.xlsx").click()
        expect(self.page.get_by_role("heading", name="Pubblicato", exact=True)).to_be_visible()
        self.page.get_by_role("link", name="Vedi correzioni e doppioni").click()
        rows = self.page.locator(".audit-row")
        expect(rows).to_have_count(25)
        rows.first.locator(":scope > summary").click()
        details = rows.first.locator(".history-value")
        expect(details).to_have_count(2)
        for width in (1280, 390, 320):
            self.page.set_viewport_size({"width": width, "height": 800})
            details.last.locator("summary").click()
            expect(details.last.locator("div")).to_have_text(note + " verificato")
            self.assertTrue(self.page.locator(".audit-history").evaluate(
                "el => el.scrollWidth <= el.clientWidth + 1 && el.getBoundingClientRect().right <= innerWidth + 1"))
            details.last.locator("summary").click()
        self.page.get_by_role("link", name="Successiva").click()
        expect(rows).to_have_count(2)
        expect(rows.first.locator("summary").first).to_contain_text("Riga 27")
        self.page.get_by_role("link", name="Accorpamenti successivi").click()
        expect(self.page.get_by_text("Nessun accorpamento successivo registrato per questo file.")).to_be_visible()
        self.page.get_by_role("link", name="Righe con correzioni o doppioni").click()
        expect(rows).to_have_count(25)
        self.page.get_by_role("link", name="Torna all’importazione").click()
        self.page.get_by_role("link", name="Torna ai contributi").click()
        expect(self.page.locator('select[name="stato"]')).to_have_value("published")
        self.assertTrue(self.page.url.endswith("#elenco-contributi"))

    def test_only_available_parameter_filters_list_and_export(self):
        self.upload(xlsx(
            {"titolo": "Studio con arsenico", "area_regione": "Lazio", "matrice_1": "Rocce",
             "parametri_matrice_1": "AS"},
            {"titolo": "Studio senza parametri", "area_regione": "Umbria"},
        ))
        self.confirm()
        self.page.goto(self.base)
        control = self.page.locator('[data-filter-name="parameter"]')
        control.locator("[data-multi-trigger]").click()
        control.get_by_role("checkbox", name="Arsenico (As)").check()
        control.locator("[data-multi-trigger]").click()
        self.page.locator(".filter-form button[type=submit]").click()
        expect(self.page.locator("#elenco-documenti .document-title")).to_have_text(["Studio con arsenico"])
        expect(control.locator("[data-multi-summary]")).to_have_text("Arsenico (As)")
        self.assertIn("parameter=AS", self.page.url)
        export = self.page.locator("#elenco-documenti").get_by_role("link", name="Scarica risultati Excel")
        href = export.get_attribute("href")
        self.assertIn("parameter=AS", href)
        download = self.page.request.get(href)
        self.assertTrue(download.ok)
        book = load_workbook(BytesIO(download.body()), read_only=True)
        try:
            titles = [row[1] for row in book["Risultati"].iter_rows(min_row=2, values_only=True)]
            self.assertEqual(titles, ["Studio con arsenico"])
        finally:
            book.close()
        self.page.reload()
        expect(self.page.locator("#elenco-documenti .document-title")).to_have_count(1)

        self.page.goto(self.base)
        matrices = self.page.locator('[data-filter-name="matrix"]')
        matrices.locator("[data-multi-trigger]").click()
        for checkbox in matrices.get_by_role("checkbox").all():
            checkbox.check()
        matrices.locator("[data-multi-trigger]").click()
        self.page.locator(".filter-form button[type=submit]").click()
        expect(self.page.locator("#elenco-documenti .document-title")).to_have_text(["Studio con arsenico"])
        self.assertIn("matrix=", self.page.url)

    def test_document_returns_to_a_search_with_hundreds_of_municipalities(self):
        self.upload(xlsx(
            {"titolo": "Studio Alfa", "area_regione": "Piemonte", "anno": 2020},
            {"titolo": "Studio Beta", "area_regione": "Piemonte", "anno": 2021},
        ))
        self.confirm()
        self.page.goto(self.base + "/?page_size=1")
        municipalities = self.page.locator('[data-filter-name="municipality"]')
        municipalities.locator("[data-multi-trigger]").click()
        municipalities.get_by_role("searchbox").fill("mont")
        expect(municipalities.locator("[data-multi-empty]")).to_contain_text(" di ")
        municipalities.get_by_role("button", name="Seleziona tutto").click()
        expect(municipalities.locator("[data-multi-select-all]")).to_be_enabled()
        self.page.get_by_role("button", name="Cerca documenti").click()
        results = self.page.locator("#elenco-documenti")
        expect(results).to_be_focused()
        results.get_by_role("link", name="Successiva").click()
        document = results.get_by_role("link", name="Studio Alfa")
        expect(document).to_be_visible()
        search = parse_qs(urlsplit(self.page.url).query)
        self.assertGreater(len(search["municipality"]), 300)
        self.assertLess(len(document.get_attribute("href")), 4096)
        document.click()
        expect(self.page.get_by_role("heading", name="Studio Alfa")).to_be_visible()
        self.page.get_by_role("link", name="Torna alla ricerca").click()
        self.assertEqual(parse_qs(urlsplit(self.page.url).query), search)
        expect(results.get_by_role("link", name="Studio Alfa")).to_be_visible()

    def test_year_errors_keep_the_research_form_and_results_get_focus(self):
        self.page.goto(self.base)
        search = self.page.get_by_role("button", name="Cerca documenti")
        year_from = self.page.get_by_role("textbox", name="Anno da")
        year_to = self.page.get_by_role("textbox", name="Anno a", exact=True)
        keyword = self.page.get_by_role("searchbox", name="Parola chiave")
        tracked_fields = self.page.locator(".filter-period input, [data-filter-name='region'] [data-multi-trigger]")
        field_tops = "fields => fields.map(field => field.getBoundingClientRect().top + scrollY)"
        initial_positions = tracked_fields.evaluate_all(field_tops)
        keyword.fill("acque")
        year_from.fill("2e3")
        year_to.fill("2022")
        search.click()
        expect(year_from).to_be_focused()
        expect(year_from).to_have_value("2e3")
        expect(year_to).to_have_value("2022")
        expect(keyword).to_have_value("acque")
        message = self.page.get_by_text("Inserisci un anno di quattro cifre.")
        expect(message).to_be_visible()
        expect(year_from).to_have_css("border-top-color", "rgb(223, 27, 45)")
        self.assertGreater(message.bounding_box()["y"], year_from.bounding_box()["y"] + year_from.bounding_box()["height"])
        self.assertEqual(tracked_fields.evaluate_all(field_tops), initial_positions)
        year_from.fill("2023")
        search.click()
        expect(year_to).to_be_focused()
        expect(self.page.get_by_text("L’anno finale deve essere uguale o successivo all’anno iniziale.")).to_be_visible()
        self.assertEqual(tracked_fields.evaluate_all(field_tops), initial_positions)
        year_from.fill("2020")
        search.click()
        expect(self.page.locator("#elenco-documenti")).to_be_focused()
        expect(self.page.get_by_text("I colori indicano il numero di documenti", exact=False)).to_be_visible()

    def test_regional_chart_shows_all_and_only_regions_with_results(self):
        regions = ["Abruzzo", "Calabria", "Campania", "Lazio", "Liguria", "Lombardia",
                   "Piemonte", "Puglia", "Sicilia", "Toscana"]
        self.upload(xlsx(*({"titolo": f"Studio geochimico {region}", "area_regione": region}
                           for region in regions)))
        self.confirm()
        self.page.goto(self.base)
        chart = self.page.locator(".chart-panel").filter(
            has=self.page.get_by_role("heading", name="Documenti per regione"),
        )
        expect(chart.locator(".bar-label span")).to_have_text(regions)
        expect(chart.locator(".bar-label strong")).to_have_text(["1"] * len(regions))

        keyword = self.page.get_by_role("searchbox", name="Parola chiave")
        search = self.page.get_by_role("button", name="Cerca documenti")
        keyword.fill("Sicilia")
        search.click()
        expect(chart.locator(".bar-label span")).to_have_text(["Sicilia"])
        keyword.fill("xxxxxxxx")
        search.click()
        expect(chart.locator(".bar-row")).to_have_count(0)
        expect(chart.get_by_text("Nessun dato per i filtri selezionati.")).to_be_visible()

    def test_catalogue_home_links_and_responsive_map_update_results(self):
        self.upload(xlsx(
            {"titolo": "Studio sulle acque del Lazio", "area_regione": "Lazio", "anno": 2022,
             "tipo_fondo": "naturale", "matrice_1": "Acque sotterranee",
             "sottotitolo": "Indagine regionale", "tipologia_documento": "rapporto", "sintesi": "Sintesi di prova"},
            {"titolo": "Studio sulle rocce dell’Umbria", "area_regione": "Umbria", "anno": 2021,
             "tipologia_documento": "rapporto", "sintesi": "Altra sintesi di prova"},
        ))
        self.confirm()
        self.page.goto(self.base)
        expect(self.page.get_by_role("heading", name="Trova studi e documenti sui valori di fondo geochimico")).to_be_visible()
        navigation = self.page.get_by_role("navigation", name="Esplora il catalogo")
        for button in navigation.get_by_role("link").all():
            expect(button).to_have_css("background-color", "rgb(255, 255, 255)")
        navigation.get_by_role("link", name="Vai ai filtri").click()
        self.assertTrue(self.page.url.endswith("#filtri-territoriali"))
        navigation.get_by_role("link", name="Vai alla dashboard").click()
        self.assertTrue(self.page.url.endswith("#dashboard"))
        expect(self.page.locator("#dashboard .metrics")).to_be_visible()

        results = self.page.locator("#elenco-documenti")
        map_panel = self.page.locator("#mappa")
        table = results.locator(".results-table")
        self.page.set_viewport_size({"width": 1359, "height": 900})
        stacked_results, stacked_map = results.bounding_box(), map_panel.bounding_box()
        self.assertAlmostEqual(stacked_results["x"], stacked_map["x"], delta=2)
        self.assertAlmostEqual(stacked_results["width"], stacked_map["width"], delta=2)
        self.assertLess(stacked_results["y"] + stacked_results["height"], stacked_map["y"])
        map_width = map_panel.locator("#italy-map").bounding_box()["width"]

        expect(table).to_have_css("font-size", "15px")

        sections = self.page.locator(".header-inner, .catalogue-intro, #filtri-territoriali, #dashboard, .site-footer > .container")
        for width in (1360, 1920):
            self.page.set_viewport_size({"width": width, "height": 900})
            wide_results, wide_map = results.bounding_box(), map_panel.bounding_box()
            self.assertAlmostEqual(wide_results["y"], wide_map["y"], delta=2)
            self.assertAlmostEqual(wide_results["width"], wide_map["width"], delta=2)
            self.assertLess(wide_results["x"] + wide_results["width"], wide_map["x"])
            self.assertGreaterEqual(wide_results["width"], 640)
            self.assertAlmostEqual(map_panel.locator("#italy-map").bounding_box()["width"], map_width, delta=2)
            expect(table).to_have_css("font-size", "14px")
            expect(table.get_by_role("columnheader")).to_have_text(["Documento", "Anno", "Fondo", "Matrici", "Regione", "Fonte"])
            source = table.get_by_role("columnheader", name="Fonte").bounding_box()
            self.assertLessEqual(source["x"] + source["width"], wide_results["x"] + wide_results["width"])
            self.assertTrue(results.evaluate("element => element.clientWidth === element.scrollWidth"))
            self.assertTrue(self.page.evaluate(
                "() => { const root = document.documentElement; return root.scrollWidth <= Math.ceil(root.getBoundingClientRect().width); }"))
            content_width = wide_map["x"] + wide_map["width"] - wide_results["x"]
            viewport_width = self.page.evaluate("document.documentElement.getBoundingClientRect().width")
            self.assertAlmostEqual(content_width, min(viewport_width - 40, 1400), delta=2)
            for section in sections.all():
                bounds = section.bounding_box()
                self.assertAlmostEqual(bounds["x"], wide_results["x"], delta=2)
                self.assertAlmostEqual(bounds["width"], content_width, delta=2)
            dashboard = self.page.locator("#dashboard").bounding_box()
            self.assertLess(max(wide_results["y"] + wide_results["height"], wide_map["y"] + wide_map["height"]), dashboard["y"])
        expect(table.locator(".document-id")).to_have_text(["AF-00001", "AF-00002"])
        expect(table.locator(".result-document small")).to_have_text(["Indagine regionale"])

        self.page.set_viewport_size({"width": 360, "height": 800})
        results.get_by_role("link", name="Vai alla mappa").click()
        self.assertTrue(self.page.url.endswith("#mappa"))
        narrow_results, narrow_map = results.bounding_box(), map_panel.bounding_box()
        self.assertAlmostEqual(narrow_results["x"], narrow_map["x"], delta=2)
        self.assertLess(narrow_results["y"] + narrow_results["height"], narrow_map["y"])
        self.assertTrue(self.page.evaluate(
            "() => { const root = document.documentElement; return root.scrollWidth <= Math.ceil(root.getBoundingClientRect().width); }"))
        region = map_panel.get_by_role("button", name="Lazio · 1 documento")
        region.focus()
        region.press("Enter")
        map_panel.get_by_role("button", name="Applica aree selezionate").click()
        expect(results).to_be_focused()
        self.assertTrue(self.page.url.endswith("#elenco-documenti"))
        expect(results.locator(".document-title")).to_have_text(["Studio sulle acque del Lazio"])
        expect(self.page.locator("#dashboard .metric-card strong").first).to_have_text("1")

    def test_mobile_import_status_and_pending_shortcut(self):
        self.page.set_viewport_size({"width": 320, "height": 800})
        self.upload(xlsx({"titolo": "Studio senza regione"}))
        row = self.page.locator(".import-row > summary").first
        location = row.locator(".import-row-location")
        status = row.locator(".import-row-status")
        self.assertGreaterEqual(status.bounding_box()["y"],
                                location.bounding_box()["y"] + location.bounding_box()["height"])
        self.page.goto(self.base + IMPORT_PATH)
        shortcut = self.page.get_by_role("link", name="Contributi in attesa", exact=True)
        for field, label in (("stato", "Tutti gli stati"), ("autore", "Tutti gli autori")):
            menu = self.page.locator(f'.contribution-filters select[name="{field}"]')
            expect(menu.locator("option:checked")).to_have_text(label)
            expect(menu).to_have_css("font-weight", "400")
        self.assertLess(shortcut.bounding_box()["y"], self.page.get_by_role("heading", name="Carica un Excel").bounding_box()["y"])
        shortcut.click()
        expect(self.page.locator('select[name="stato"]')).to_have_value("pending")
        self.assertTrue(self.page.url.endswith("#elenco-contributi"))

    def test_file_header_and_expired_form_report_errors_in_the_app(self):
        self.upload(xlsx({"titolo": "Studio", "area_regione": "Lazio", "colonna_errata": "x"},
                         fields=("titolo", "area_regione", "colonna_errata")))
        banner = self.page.get_by_role("alert")
        expect(banner).to_contain_text("intestazione")
        expect(banner).to_contain_text("colonna_errata")
        expect(self.page.locator("[data-import-confirm]")).to_be_disabled()
        self.page.context.clear_cookies()
        self.page.locator("[data-import-recheck]").click()
        expect(self.page.get_by_role("heading", name="Accedi all’Atlante")).to_be_visible()
        self.login(self.page, "amministratore", "Password browser di prova")
        self.page.goto(self.base + IMPORT_PATH)
        expect(self.page.get_by_role("link", name="prova.xlsx")).to_be_visible()
        self.upload(xlsx({"titolo": "File corretto", "area_regione": "Lazio"}))
        self.confirm()

    def test_busy_catalogue_keeps_draft_for_retry(self):
        self.upload(xlsx({"titolo": "Studio da salvare", "area_regione": "Lazio"}))
        lock = sqlite3.connect(self.database)
        try:
            lock.execute("BEGIN IMMEDIATE")
            self.page.locator("[data-import-confirm]").click()
            expect(self.page.get_by_role("alert")).to_contain_text("temporaneamente occupato", timeout=12000)
            expect(self.page.locator("[data-import-confirm]")).to_be_disabled()
            self.assertEqual(self.document_count(), 0)
        finally:
            lock.close()
        self.page.locator("[data-import-recheck]").click()
        self.confirm()
        self.assertEqual(self.document_count(), 1)

    def test_invite_return_correct_and_publish_with_three_roles(self):
        guest = self.browser.new_page(viewport={"width": 390, "height": 844})
        guest.goto(self.base)
        expect(guest.get_by_role("link", name="Accedi", exact=True)).to_be_visible()
        expect(guest.get_by_role("link", name="Utenti e permessi", exact=True)).to_have_count(0)
        expect(guest.locator(".header-management")).to_have_count(0)
        other = {}
        for name, role in (("maria", "contributore"), ("paolo", "lettore")):
            self.page.goto(self.base + "/account")
            invitation = self.page.locator(".account-invite")
            invitation.get_by_label("Nome utente").fill(name)
            invitation.get_by_label("Ruolo").select_option(role)
            invitation.get_by_role("button", name="Verifica invito").click()
            expect(self.page.get_by_role("heading", name="Conferma invito")).to_be_visible()
            self.page.get_by_role("button", name="Genera invito").click()
            code = self.page.locator("[data-invite-code]").inner_text()
            user = self.browser.new_page(viewport={"width":390, "height":844})
            user.goto(self.base + "/attiva")
            user.get_by_label("Codice di invito").fill(code)
            user.get_by_label("Nuova password").fill("Credenziale personale di prova")
            user.get_by_role("button", name="Attiva account").click()
            user.get_by_label("Nome utente").fill(name)
            user.get_by_label("Password", exact=True).fill("Credenziale personale di prova")
            user.get_by_role("button", name="Accedi", exact=True).click()
            expect(user.get_by_role("button", name="Esci")).to_be_visible()
            other[role] = user
        contributor, reader = other["contributore"], other["lettore"]
        expect(reader.get_by_role("link", name="Importa e verifica Excel")).to_have_count(0)
        expect(reader.locator(".header-management")).to_have_count(0)
        contributor.locator(".header-management > summary").click()
        expect(contributor.get_by_role("navigation", name="Gestione del catalogo").get_by_role("link")).to_have_text(
            ["Importa e verifica Excel", "Vocabolari"],
        )
        contributor.get_by_role("link", name="Importa e verifica Excel").click()
        expect(contributor.get_by_role("heading", name="Importa e verifica Excel")).to_be_visible()
        contributor.locator("#excel-file").set_input_files({
            "name":"studio.xlsx", "mimeType":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "buffer":xlsx({"titolo":"Ricognizione regionale","area_regione":"Lazio"})})
        contributor.get_by_role("button", name="Controlla il file").click()
        contribution_url = contributor.url
        contributor.get_by_text("Nota per l’amministratore (facoltativa)", exact=True).click()
        expect(contributor.get_by_label("Testo della nota")).to_be_visible()
        contributor.get_by_role("button", name="Invia per approvazione").click()
        expect(contributor.get_by_role("heading", name="In attesa di approvazione")).to_be_visible()
        self.assertEqual(self.document_count(), 0)
        contributor.get_by_role("link", name="Ritira per correggere").click()
        expect(contributor.get_by_role("heading", name="Vuoi ritirare il contributo?")).to_be_visible()
        contributor.get_by_role("link", name="Annulla", exact=True).click()
        expect(contributor.get_by_role("heading", name="In attesa di approvazione")).to_be_visible()
        original_report = contributor.get_by_role("link", name="Rapporto JSON di questa versione").get_attribute("href")
        original_title = contributor.request.get(original_report).json()["rows"][0]["titolo"]
        contributor.get_by_role("link", name="Ritira per correggere").click()
        contributor.get_by_role("button", name="Conferma ritiro").click()
        expect(contributor.get_by_text("Contributo ritirato.", exact=False)).to_be_visible()
        expect(contributor.get_by_text("Ritirato per correzioni", exact=True)).to_be_visible()
        expect(contributor.get_by_role("button", name="Invia per approvazione")).to_be_visible()
        self.page.get_by_role("link", name="Importa e verifica Excel").click()
        self.page.get_by_role("link", name="0 Contributi in attesa di approvazione").click()
        expect(self.page.get_by_text("Nessun contributo corrisponde ai filtri.")).to_be_visible()
        expect(self.page.get_by_role("combobox", name="Stato", exact=True)).to_have_value("pending")

        contributor.get_by_role("button", name="Invia per approvazione").click()
        expect(contributor.get_by_role("heading", name="In attesa di approvazione")).to_be_visible()
        self.page.reload()
        self.page.get_by_role("combobox", name="Autore del contributo", exact=True).select_option(label="maria")
        self.page.get_by_role("button", name="Applica filtri").click()
        expect(self.page.get_by_role("link", name="1 Contributi in attesa di approvazione")).to_be_visible()
        self.page.get_by_role("link", name="studio.xlsx", exact=True).click()
        self.page.get_by_label("Riga e campo").fill("Riga 2, Titolo")
        self.page.get_by_label("Motivo della decisione").fill("Precisa il territorio nel titolo.")
        self.page.get_by_role("button", name="Richiedi correzioni").click()
        self.page.get_by_label("Precisazione").fill("Usa il nome completo della regione.")
        self.page.get_by_role("button", name="Aggiungi una precisazione").click()
        expect(self.page.get_by_text("Precisazione aggiunta alla richiesta di correzioni.")).to_be_visible()
        contributor.goto(contribution_url)
        expect(contributor.locator(".contribution-feedback")).to_contain_text("Usa il nome completo della regione.")
        expect(contributor.locator("#cronologia-contributo")).to_contain_text("Precisa il territorio nel titolo.")
        row = contributor.locator("[data-review-row]")
        row.locator("summary").first.click()
        row.get_by_text("Modifica i dati",exact=True).click()
        row.locator('[name$=":titolo"]').fill("Ricognizione regionale del Lazio")
        contributor.locator("[data-import-recheck]").click()
        contributor.get_by_role("button", name="Invia per approvazione").click()
        self.page.goto(contribution_url)
        self.page.get_by_text("Nota per il contributore (facoltativa)", exact=True).click()
        expect(self.page.get_by_label("Testo della nota")).to_be_visible()
        admin_row = self.page.locator("[data-review-row]")
        admin_row.locator("summary").first.click()
        admin_row.get_by_text("Modifica i dati", exact=True).click()
        admin_row.locator('[name$=":note"]').fill("È stato verificato il riferimento alla fonte.")
        self.page.locator("[data-import-recheck]").click()
        self.page.get_by_role("button", name="Approva e pubblica nel catalogo").click()
        expect(self.page.get_by_role("heading", name="Pubblicato", exact=True)).to_be_visible()
        reader.reload()
        expect(reader.locator(".document-title")).to_have_text("Ricognizione regionale del Lazio")
        guest.reload()
        guest.locator(".document-title").click()
        expect(guest.get_by_role("heading", name="Ricognizione regionale del Lazio")).to_be_visible()
        expect(guest.get_by_role("link", name="Modifica documento")).to_have_count(0)
        contributor.goto(contribution_url)
        expect(contributor.get_by_role("heading", name="Pubblicato", exact=True)).to_be_visible()
        delta = contributor.get_by_role("region", name="Modifiche prima della pubblicazione")
        expect(delta.get_by_role("rowheader", name="Note", exact=True)).to_be_visible()
        expect(delta.get_by_role("cell", name="È stato verificato il riferimento alla fonte.")).to_be_visible()
        expect(delta.get_by_role("rowheader", name="Titolo", exact=True)).to_have_count(0)
        response = contributor.request.get(contribution_url + "/rapporto")
        self.assertIn('\n  "schema_version": 1,\n', response.text())
        self.assertIn("È stato verificato", response.text())
        expect(contributor.get_by_role("link", name="Rapporto JSON di questa versione")).to_have_count(4)
        self.assertEqual(contributor.request.get(original_report).json()["rows"][0]["titolo"], original_title)
        self.page.get_by_role("link", name="Importa e verifica Excel").click()
        expect(self.page.get_by_role("link", name="1 Contributi pubblicati")).to_be_visible()
        table = self.page.get_by_role("table", name="Elenco dei contributi")
        expect(table.get_by_role("columnheader")).to_have_text(
            ["File", "Autore", "Stato", "Documenti aggiunti", "Documenti aggiornati", "Ultima attività"])
        expect(table.locator('[data-label="Documenti aggiunti"]')).to_have_text("1")
        expect(table.locator('[data-label="Documenti aggiornati"]')).to_have_text("0")
        self.page.get_by_role("link", name="studio.xlsx").click()
        expect(self.page.get_by_role("heading", name="Pubblicato", exact=True)).to_be_visible()
        contributor.get_by_role("link", name="Vedi correzioni e doppioni").click()
        expect(contributor.get_by_role("heading", name="Correzioni e doppioni dell’importazione")).to_be_visible()
        expect(contributor.get_by_role("link", name="Torna al contributo")).to_be_visible()
        contributor.get_by_role("button", name="Esci", exact=True).click()
        contributor.get_by_role("dialog").get_by_role("button", name="Conferma uscita").click()
        expect(contributor.get_by_role("link", name="Accedi", exact=True)).to_be_visible()
        expect(contributor.locator(".document-title")).to_have_text("Ricognizione regionale del Lazio")

    def test_admin_can_withdraw_and_restore_document_from_editor(self):
        title = "Indagine da ritirare"
        self.upload(xlsx({"titolo": title, "area_regione": "Lazio"}))
        self.confirm()
        admin = self.page
        guest = self.browser.new_page()
        admin.get_by_role("link", name="Modifica documenti", exact=True).click()
        admin.get_by_role("link", name=title, exact=True).click()
        admin.get_by_role("link", name="Ritira dal catalogo").click()
        expect(admin.get_by_role("heading", name="Ritira dal catalogo")).to_be_visible()
        admin.get_by_role("link", name="Annulla").click()
        document = admin.url
        self.assertTrue(guest.request.get(document).ok)
        admin.get_by_role("link", name="Modifica documento", exact=True).click()
        admin.get_by_role("link", name="Ritira dal catalogo").click()
        admin.get_by_role("textbox", name="Motivazione").fill("Scheda pubblicata per errore.")
        admin.get_by_role("button", name="Conferma ritiro").click()
        expect(admin.get_by_role("status")).to_contain_text("Documento ritirato dal catalogo")
        self.assertEqual(guest.request.get(document).status, 404)
        admin.get_by_role("link", name="Torna ai documenti ritirati").click()
        expect(admin.get_by_role("link", name="Ritirati", exact=True)).to_have_attribute("aria-current", "page")
        admin.get_by_role("link", name=title, exact=True).click()
        admin.get_by_role("link", name="Storico modifiche").click()
        expect(admin.get_by_role("heading", name="Ritiri e ripristini")).to_be_visible()
        expect(admin.get_by_text("Scheda pubblicata per errore.", exact=True)).to_be_visible()
        admin.get_by_role("link", name="Torna al documento").click()
        admin.get_by_role("link", name="Ripristina nel catalogo").click()
        admin.get_by_role("button", name="Conferma ripristino").click()
        expect(admin.get_by_role("status")).to_have_text("Documento ripristinato nel catalogo.")
        self.assertTrue(guest.request.get(document).ok)

    def test_account_table_and_confirmation_on_mobile(self):
        username = "nome." + "l" * 90
        local_account(self.engine, "create-admin", username, "Password browser di prova")
        self.page.goto(self.base + "/account")
        table = self.page.get_by_role("table", name="Utenti del catalogo")
        row = table.get_by_role("row").filter(has_text=username)
        for width in (1280, 940, 800, 390, 320):
            self.page.set_viewport_size({"width": width, "height": 800})
            self.assertTrue(table.evaluate("el => el.scrollWidth <= el.clientWidth + 1"))
        own_row = table.get_by_role("row").filter(has_text="Il tuo account")
        expect(own_row.get_by_role("combobox")).to_have_count(0)
        row.get_by_label("Accesso di " + username).select_option("0")
        row.get_by_role("button", name="Verifica modifiche").click()
        expect(self.page.get_by_role("heading", name="Conferma modifica dei permessi")).to_be_visible()
        self.page.get_by_role("link", name="Annulla", exact=True).click()
        expect(row.get_by_label("Accesso di " + username)).to_have_value("1")
        row.get_by_label("Accesso di " + username).select_option("0")
        row.get_by_role("button", name="Verifica modifiche").click()
        self.page.get_by_role("button", name="Conferma modifiche").click()
        expect(self.page.get_by_role("status")).to_contain_text("Permessi aggiornati")
        expect(row.get_by_label("Accesso di " + username)).to_have_value("0")
        expect(row.get_by_text("Disattivato", exact=True)).to_be_visible()

    def test_header_highlight_and_mobile_catalogue_management(self):
        self.upload(xlsx({"titolo": "Studio a Savogna", "area_comune": "Savogna d'Isonzo-Sovodnje ob Soči"}))
        self.confirm()
        self.page.set_viewport_size({"width": 1600, "height": 900})
        self.page.goto(self.base + "/?q=Savogna")
        brand = self.page.get_by_role("link", name="Atlante del Fondo", exact=True)
        expect(brand).to_have_attribute("aria-current", "page")
        expect(brand).to_have_css("box-shadow", "rgb(115, 184, 177) 0px 0px 0px 1px inset")
        home_brand = brand.bounding_box()
        desktop_menu = self.page.get_by_role("navigation", name="Servizi del catalogo")
        expect(desktop_menu.get_by_role("link")).to_have_text(
            ["Importa e verifica Excel", "Modifica documenti", "Vocabolari"],
        )
        desktop_users = self.page.locator(".account-session").get_by_role("link", name="Utenti e permessi")
        desktop_users.click()
        expect(desktop_users).to_have_attribute("aria-current", "page")
        self.assertIsNone(brand.get_attribute("aria-current"))
        self.assertAlmostEqual(brand.bounding_box()["x"], home_brand["x"], delta=1)

        brand.click()
        self.page.get_by_role("link", name="Studio a Savogna", exact=True).click()
        title = self.page.get_by_role("heading", level=1, name="Studio a Savogna")
        expect(title).to_have_css("font-size", "38px")
        expect(self.page.locator(".area-group p").filter(has_text="Savogna d'Isonzo-Sovodnje ob Soči")).to_be_visible()
        self.assertIsNone(brand.get_attribute("aria-current"))
        self.assertAlmostEqual(brand.bounding_box()["x"], home_brand["x"], delta=1)

        self.page.set_viewport_size({"width": 320, "height": 800})
        expect(title).to_have_css("font-size", "26px")
        expect(desktop_menu).not_to_be_visible()
        mobile_menu = self.page.get_by_role("navigation", name="Gestione del catalogo")
        expect(mobile_menu).not_to_be_visible()
        self.page.locator(".header-management > summary").press("Enter")
        expect(mobile_menu.get_by_role("link")).to_have_text(
            ["Importa e verifica Excel", "Modifica documenti", "Vocabolari", "Utenti e permessi"],
        )
        self.assertTrue(self.page.evaluate(
            "() => { const root = document.documentElement; return root.scrollWidth <= Math.ceil(root.getBoundingClientRect().width); }"))
        mobile_menu.get_by_role("link", name="Vocabolari").click()
        self.page.locator(".header-management > summary").click()
        expect(mobile_menu.get_by_role("link", name="Vocabolari")).to_have_attribute("aria-current", "page")

    def test_logout_dialog_keeps_page_until_confirmed(self):
        self.page.goto(self.base + "/account")
        username = self.page.get_by_role("textbox", name="Nome utente")
        username.fill("nuovo.contributore")
        exit_button = self.page.get_by_role("button", name="Esci", exact=True)
        dialog = self.page.get_by_role("dialog", name="Vuoi uscire dall’account?")
        for width in (1280, 390, 320):
            self.page.set_viewport_size({"width": width, "height": 800})
            header = self.page.locator(".header-inner")
            self.assertTrue(header.evaluate("el => el.scrollWidth <= el.clientWidth + 1"))
            exit_button.click()
            expect(dialog).to_be_visible()
            cancel = dialog.get_by_role("button", name="Annulla")
            expect(cancel).to_be_focused()
            if width == 390:
                self.page.keyboard.press("Escape")
            else:
                cancel.click()
            expect(dialog).not_to_be_visible()
            expect(exit_button).to_be_focused()
            expect(username).to_have_value("nuovo.contributore")
        exit_button.click()
        dialog.get_by_role("button", name="Conferma uscita").click()
        expect(self.page.get_by_role("link", name="Accedi", exact=True)).to_be_visible()
        self.page.goto(self.base + "/account")
        expect(self.page.get_by_role("heading", name="Accedi all’Atlante")).to_be_visible()

    def test_logout_without_javascript_still_needs_confirmation(self):
        page = self.browser.new_page(java_script_enabled=False, viewport={"width": 320, "height": 800})
        self.login(page, "amministratore", "Password browser di prova")
        disclosure = page.locator("#session-exit > summary")
        confirm = page.get_by_role("button", name="Conferma uscita")
        disclosure.click()
        expect(confirm).to_be_visible()
        expect(disclosure.get_by_text("Annulla", exact=True)).to_be_visible()
        disclosure.click()
        expect(confirm).not_to_be_visible()
        page.locator(".header-management > summary").click()
        expect(page.get_by_role("link", name="Utenti e permessi", exact=True)).to_be_visible()
        page.locator(".header-management > summary").click()
        disclosure.click()
        confirm.click()
        expect(page.get_by_role("link", name="Accedi", exact=True)).to_be_visible()

    def test_source_link_visible_while_correcting_and_can_keep_both(self):
        link = "https://example.org/bibliografia"
        self.upload(xlsx({"titolo":"Studio regionale","area_regione":"Lazio","link_documento":link}))
        self.confirm()
        self.upload(xlsx({"titolo":"Scheda indipendente","area_regione":"Umbria","link_documento":link,
                          "anno":"2016-2018"}))
        row = self.page.locator("[data-review-row]")
        expect(row.locator("summary").first).to_contain_text("Possibile doppione")
        row.locator("summary").first.click()
        expect(row.get_by_text("Possibile doppione nel catalogo", exact=True)).to_be_visible()
        expect(row.get_by_text("Stesso link alla fonte", exact=False).first).to_be_visible()
        expect(row.locator("[data-import-target]")).to_have_count(0)
        expect(self.page.locator("[data-import-confirm]")).to_be_disabled()
        row.get_by_text("Modifica i dati", exact=True).click()
        row.get_by_role("spinbutton").fill("2021")
        self.page.locator("[data-import-recheck]").click()
        row.locator("[data-import-target]").select_option("mantieni_separato")
        self.page.locator("[data-import-recheck]").click()
        self.confirm()
        self.assertEqual(self.document_count(), 2)
        self.page.goto(self.base)
        expect(self.page.get_by_text("Province e comuni si restringono", exact=False)).to_have_count(0)
        expect(self.page.locator('[data-filter-name="municipality"]')).to_be_visible()

    def test_dirty_page_choices_and_paginated_file(self):
        rows = [{"titolo": f"Studio {n}", "area_regione": "Lazio"} for n in range(30)]
        for n in (0, 28):
            rows[n]["link_documento"] = "https://example.org/studio"
        self.upload(xlsx(*rows))
        page = self.page
        base = page.url
        self.assertEqual(page.locator(".import-row-link").count(), 25)
        group = page.locator(".import-file-duplicate")
        group.locator("summary").click()
        group.locator("select").select_option("2")
        page.locator("[data-import-recheck]").click()
        for n, title in ((3, "Prima correzione"), (31, "Ultima correzione")):
            if n == 31:
                page.get_by_role("link", name="Successiva").click()
            page.locator(f"#import-row-{n}").click()
            row = page.locator("[data-review-row]")
            row.get_by_text("Modifica i dati", exact=True).click()
            row.locator('textarea[name$=":titolo"]').fill(title)
            expect(page.locator("[data-import-status-title]")).to_have_text("Modifiche non salvate")
            page.get_by_role("link",name="Torna ai contributi").click()
            dialog = page.locator("[data-review-exit]")
            expect(dialog).to_be_visible()
            dialog.get_by_text("Resta qui").click()
            expect(dialog).not_to_be_visible()
            page.get_by_role("link",name="Torna ai contributi").click()
            dialog.get_by_text("Salva e prosegui").click()
            expect(page.locator("#elenco-contributi")).to_be_visible()
            page.goto(base)
        self.confirm()
        with Session(self.engine) as db:
            self.assertEqual(set(db.scalars(select(Document.title).where(
                Document.title.in_(("Prima correzione","Ultima correzione"))))), {"Prima correzione","Ultima correzione"})
        self.assertEqual(self.document_count(),29)

    def test_two_document_edit_previews_and_expired_confirmation(self):
        self.upload(xlsx({"titolo":"Primo","area_regione":"Lazio"},
                         {"titolo":"Secondo","area_regione":"Lazio"}))
        self.confirm()
        context = self.browser.new_context(storage_state=self.page.context.storage_state())
        tabs = [context.new_page(), context.new_page()]
        for iteration, order in enumerate(((0,1),(1,0)), 1):
            for n,page in enumerate(tabs,1):
                page.goto(self.base + f"/gestione-catalogo/schede/AF-{n:05d}/modifica")
                page.locator('[name="titolo"]').fill(f"Titolo {n} versione {iteration}")
                page.get_by_role("button",name="Controlla modifiche").click()
                expect(page.get_by_role("button",name="Conferma modifiche")).to_be_visible()
            expired_url=tabs[0].url
            csrf=tabs[0].locator(".edit-confirm [name=csrf]").input_value()
            for n in order:
                tabs[n].get_by_role("button",name="Conferma modifiche").click()
                expect(tabs[n].get_by_role("heading",name=f"Titolo {n+1} versione {iteration}")).to_be_visible()
            replay=tabs[0].request.post(expired_url,form={"csrf":csrf})
            self.assertEqual(replay.status,409)
            self.assertIn("Riapri la modifica", replay.text())

    def test_reconcile_two_tabs_preserves_both_titles_until_choice(self):
        self.upload(xlsx({"titolo":"Titolo originale","area_regione":"Lazio"}))
        base = self.page.url
        context = self.browser.new_context(storage_state=self.page.context.storage_state())
        mine, other = context.new_page(), context.new_page()
        def edit(tab, title, extra_field, value):
            tab.goto(base)
            row = tab.locator("[data-review-row]")
            row.locator("summary").first.click()
            row.get_by_text("Modifica i dati",exact=True).click()
            row.locator('textarea[name$=":titolo"]').fill(title)
            row.locator(f'textarea[name$=":{extra_field}"]').fill(value)
        edit(mine, "Titolo locale", "note", "Nota da mantenere")
        edit(other, "Titolo salvato", "autore", "Ente da mantenere")
        other.locator("[data-import-recheck]").click()
        mine.locator("[data-import-recheck]").click()
        expect(mine.get_by_role("heading",name="La bozza è cambiata")).to_be_visible()
        expect(mine.locator(".conflict-values")).to_contain_text("Titolo salvato")
        expect(mine.locator(".conflict-values")).to_contain_text("Titolo locale")
        mine.get_by_role("radio",name="Valore di questa scheda",exact=False).check()
        mine.get_by_role("button",name="Salva le scelte in bozza").click()
        expect(mine.locator("[data-import-confirm]")).to_be_enabled()
        state=mine.request.get(base+"/rapporto").json()["rows"][0]["normalizzato"]["scheda"]
        self.assertEqual((state["titolo"],state["autore"],state["note"]),
                         ("Titolo locale","Ente da mantenere","Nota da mantenere"))

    def test_decision_draft_and_jump_to_feedback_row(self):
        from app.accounts import new_password
        from app.models import Account
        with Session(self.engine) as db,db.begin():
            db.add(Account(username="autrice",role="contributore",password_hash=new_password("Password browser di prova")))
        author=self.browser.new_page(viewport={"width":390,"height":820})
        self.login(author,"autrice","Password browser di prova")
        author.goto(self.base+IMPORT_PATH)
        raw=xlsx(*({"titolo":f"Documento {n}","area_regione":"Lazio"} for n in range(55)))
        author.locator("#excel-file").set_input_files({"name":"richiesta.xlsx","buffer":raw,
            "mimeType":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"})
        author.get_by_role("button",name="Controlla il file").click()
        base=author.url
        author.get_by_role("button",name="Invia per approvazione").click()
        admin=self.page
        admin.goto(self.base + IMPORT_PATH + "?stato=pending")
        admin.get_by_role("link", name="richiesta.xlsx").click()
        decision=admin.locator("[data-editorial-decision]")
        decision.get_by_label("Riga e campo").fill("Riga 53, Titolo")
        decision.get_by_label("Motivo della decisione").fill("Verifica la denominazione.")
        admin.get_by_role("link",name="Torna ai contributi").click()
        dialog=admin.locator("[data-review-exit]")
        expect(dialog).to_be_visible()
        dialog.get_by_text("Salva e prosegui").click()
        expect(admin.locator("#elenco-contributi")).to_be_visible()
        expect(admin.locator('select[name="stato"]')).to_have_value("pending")
        admin.get_by_role("link", name="richiesta.xlsx").click()
        expect(decision.get_by_label("Motivo della decisione")).to_have_value("Verifica la denominazione.")
        author.reload()
        self.assertNotIn("Verifica la denominazione.",author.locator("main").inner_text())
        decision.get_by_role("button",name="Richiedi correzioni").click()
        author.goto(self.base + IMPORT_PATH + "?stato=returned")
        author.get_by_role("link", name="richiesta.xlsx").click()
        author.get_by_role("link",name="Apri la riga 53").click()
        expect(author.locator("#import-row-53[open]")).to_be_visible()
        expect(author.locator('nav[aria-label="Pagine delle righe Excel"]')).to_contain_text("Pagina 3 di 3")
        author.get_by_label("Vai alla riga Excel").fill("500")
        author.get_by_role("button",name="Apri riga",exact=True).click()
        expect(author.get_by_text("Questa riga Excel non contiene un documento del contributo.")).to_be_visible()
        self.assertIn("elenco_stato=returned", author.url)
        author.get_by_role("button",name="Invia per approvazione").click()
        admin.goto(base)
        decision.get_by_label("Motivo della decisione").fill("Documento fuori ambito.")
        decision.get_by_text("Respingi e chiudi la pratica").click()
        fresh_context = self.browser.new_context(storage_state=admin.context.storage_state())
        fresh = fresh_context.new_page()
        fresh.goto(base)
        fresh.locator("[data-import-recheck]").click()
        expect(fresh.get_by_text("Scelte salvate.", exact=False)).to_be_visible()
        decision.get_by_role("button",name="Conferma rifiuto definitivo").click()
        expect(admin.locator("#decisione-contributo")).to_contain_text("Rifiuto da confermare")
        self.assertTrue(admin.url.endswith("#decisione-contributo"))
        expect(decision.get_by_role("button",name="Conferma rifiuto definitivo")).to_be_visible()
        expect(decision.get_by_label("Motivo della decisione")).to_have_value("Documento fuori ambito.")
        author.goto(base)
        expect(author.get_by_role("heading", name="In attesa di approvazione")).to_be_visible()
        decision.get_by_role("button",name="Conferma rifiuto definitivo").click()
        author.goto(base)
        expect(author.get_by_role("link", name="Rapporto dell’ultimo invio (JSON)", exact=False)).to_be_visible()
        expect(author.locator(".contribution-feedback")).to_contain_text("Documento fuori ambito.")
        expect(author.locator(".contribution-feedback")).to_contain_text("amministratore")
