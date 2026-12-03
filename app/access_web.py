"""Server-side permissions shared by the HTML pages, downloads and catalogue API."""
import hmac
import json
import secrets
import time
from contextlib import contextmanager

from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .accounts import (
    ROLES, SESSION_SECONDS, activate, authenticate, check_access, fingerprint, invite_target,
    issue_invitation, set_access, username_key,
)
from .database import lock_catalogue_write
from .excel_upload import import_form
from .models import Account, LoginSession
from .web_previews import same_token

COOKIE = "atlante_sessione"
PRELOGIN = "atlante_ingresso"
PROBES = {"health", "ready"}
PUBLIC = PROBES | {"login", "login_submit", "activate_account", "activate_submit"}
READ = {"dashboard", "document_detail", "export_results", "filter_municipalities"}
CONTRIBUTE = {"import_home", "import_template", "import_upload", "import_preview", "import_editor_vocabulary",
              "import_recheck", "import_confirm", "import_preview_report", "contribution_file", "vocabulary_home",
              "contribution_withdraw_review", "contribution_withdraw", "return_comparison", "withdrawal_comparison",
              "contribution_corrections", "contribution_warnings"}
MANAGE = {"accounts_home", "account_invite", "account_access", "contribution_review", "contribution_clarify",
          "archived_import", "import_history_report", "document_edit_list", "document_edit", "document_edit_preview",
          "document_edit_review", "document_edit_confirm", "document_edit_history",
          "document_visibility_review", "document_visibility_save", "merge_home",
          "merge_compare", "merge_preview", "merge_confirm", "merge_event", "merge_report", "vocabulary_save",
          "redirect_legacy_management", "edit_territory_suggestions"}


class AccessError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def current_session(db, token):
    return db.execute(select(Account, LoginSession.csrf).join(
        LoginSession, Account.id == LoginSession.account_id).where(
            LoginSession.token_hash == fingerprint(token), Account.active.is_(True),
            LoginSession.expires > int(time.time()))).first()


def account_status(row, now):
    if not row.active:
        return "Disattivato", "inactive"
    if row.password_hash:
        return "Attivo", "active"
    if row.invitation and row.invite_until > now:
        return "Invito in attesa", "review"
    return "Invito scaduto", "review"


def account_confirmation(csrf, row, details):
    # Tie the user's confirmation to this session, these values and the current account.
    current = (row.id, row.role, row.active, bool(row.password_hash), row.invitation) if row else None
    message = json.dumps([current, details], sort_keys=True).encode()
    return hmac.digest(csrf.encode(), message, "sha256").hex()


def access_guard(engine, *, require_https=False):
    def require(request: Request):
        name = request.scope["route"].name
        request.state.user = None
        request.state.csrf = ""
        if require_https and name not in PROBES and request.url.scheme != "https":
            raise AccessError(400, "Questa installazione richiede HTTPS. Apri l’indirizzo HTTPS del catalogo.")
        if name in PUBLIC:
            return
        token = request.cookies.get(COOKIE)
        found = None
        if token:
            with Session(engine) as db:
                found = current_session(db, token)
            if found:
                request.state.user, request.state.csrf = found
        if name in READ and request.method in {"GET", "HEAD"}:
            return
        if not found:
            raise AccessError(401, "La sessione è scaduta. Accedi di nuovo." if token else "Accedi per continuare.")
        role = request.state.user.role
        if not (name == "logout" or (name in CONTRIBUTE and role in {"admin", "contributore"})
                or (name in MANAGE and role == "admin")):
            raise AccessError(403, "Il tuo account non ha accesso a questa funzione.")
    return require


def guard_form(request, form):
    if not same_token(request.state.csrf, form.get("csrf")):
        raise AccessError(403, "Il modulo è scaduto. Riapri la pagina e riprova.")
    return request.state.csrf


def require_current_session(db, request, csrf):
    """Recheck the request's identity, role and CSRF token under the write lock."""
    actor = request.state.user
    token = request.cookies.get(COOKIE)
    active = current_session(db, token) if token else None
    if (active is None or actor is None or active[0].id != actor.id
            or active[0].role != actor.role or not same_token(active[1], csrf)):
        raise AccessError(403, "La sessione è scaduta o i permessi sono cambiati. Accedi di nuovo.")
    return active[0]


@contextmanager
def authorized_write(engine, request, csrf):
    with Session(engine) as db, db.begin():
        lock_catalogue_write(db)
        require_current_session(db, request, csrf)
        yield db


def register_access(app, templates, engine):
    def page(request, template, *, status=200, **context):
        return templates.TemplateResponse(request=request, name=template, context=context, status_code=status,
                                          headers={"Cache-Control": "no-store", "Referrer-Policy": "same-origin"})

    def go(request, route):
        return RedirectResponse(request.url_for(route), status_code=303)

    @app.exception_handler(AccessError)
    async def access_error(request: Request, exc):
        if request.url.path.startswith("/api/") or request.url.path.endswith("/openapi.json"):
            return JSONResponse({"detail": exc.message}, status_code=exc.status, headers={"Cache-Control":"no-store"})
        if exc.status == 401:
            return RedirectResponse(request.url_for("login").include_query_params(sessione=1), status_code=303)
        return page(request, "access_error.html", status=exc.status, error=exc.message)

    def entry(request, activate_mode=False, error="", status=200, notice="", renew=False):
        token = (None if renew else request.cookies.get(PRELOGIN)) or secrets.token_urlsafe(32)
        response = page(request, "login.html", activate_mode=activate_mode, csrf=token, error=error,
                        notice=notice, status=status)
        response.set_cookie(PRELOGIN, token, max_age=1800, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https")
        return response

    @app.get("/accesso", name="login", include_in_schema=False)
    def login(request: Request, sessione: bool = False):
        with Session(engine) as db:
            configured = db.scalar(select(Account.id).where(Account.active.is_(True),
                                    Account.role == "admin", Account.password_hash.is_not(None)).limit(1))
        if not configured:
            return entry(request, notice="Primo avvio: chi gestisce l’installazione deve creare il primo amministratore con il comando create-admin indicato nel README.")
        return entry(request, notice="Accedi per usare questa funzione riservata." if sessione else "")

    @app.get("/attiva", name="activate_account", include_in_schema=False)
    def activate_form(request: Request):
        return entry(request, True)

    async def submit_entry(request, activation):
        async with import_form(request) as form:
            if not same_token(request.cookies.get(PRELOGIN), form.get("csrf")):
                return entry(request, activation, "Il modulo è scaduto. Puoi riprovare da qui.", 403, renew=True)
            if activation:
                try:
                    await run_in_threadpool(activate, engine, form.get("code", ""), form.get("password", ""))
                except ValueError as exc:
                    return entry(request, True, str(exc), 422)
                return entry(request, notice="Account attivato. Accedi con il tuo nome utente.")
            token = await run_in_threadpool(authenticate, engine, form.get("username", ""), form.get("password", ""))
        if not token:
            return entry(request, False, "Accesso non riuscito. Verifica le credenziali o riprova tra poco.", 401)
        response = go(request, "dashboard")
        response.delete_cookie(PRELOGIN, httponly=True, samesite="strict", secure=request.url.scheme == "https")
        response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True, samesite="lax",
                            secure=request.url.scheme == "https")
        return response

    @app.post("/accesso", name="login_submit", include_in_schema=False)
    async def login_submit(request: Request):
        return await submit_entry(request, False)

    @app.post("/attiva", name="activate_submit", include_in_schema=False)
    async def activate_submit(request: Request):
        return await submit_entry(request, True)

    @app.post("/esci", name="logout", include_in_schema=False)
    async def logout(request: Request):
        async with import_form(request) as form:
            guard_form(request, form)
        with Session(engine) as db, db.begin():
            lock_catalogue_write(db)
            db.execute(delete(LoginSession).where(LoginSession.token_hash == fingerprint(request.cookies[COOKIE])))
        response = go(request, "dashboard")
        response.delete_cookie(COOKIE, httponly=True, samesite="lax", secure=request.url.scheme == "https")
        return response

    def accounts(request, **context):
        with Session(engine) as db:
            rows = db.scalars(select(Account).order_by(Account.username)).all()
        now = int(time.time())
        return page(request, "accounts.html", rows=[(row, *account_status(row, now)) for row in rows],
                    roles=ROLES, **context)

    @app.get("/account", name="accounts_home", include_in_schema=False)
    def accounts_home(request: Request, salvato: bool = False):
        return accounts(request, saved=salvato)

    def change(request, form, identity=None):
        csrf = guard_form(request, form)
        role = form.get("role", "")
        confirmation = form.get("conferma")
        try:
            with Session(engine) as db, db.begin():
                if confirmation is not None:
                    lock_catalogue_write(db)
                actor = require_current_session(db, request, csrf)
                if identity is None:
                    name = username_key(form.get("username", ""))
                    row = invite_target(db, name, role)
                    details = {"username": name, "role": role}
                else:
                    row = db.get(Account, identity)
                    access = form.get("active")
                    if access not in {"0", "1"}:
                        raise ValueError("Seleziona se abilitare o disabilitare l’accesso.")
                    active = access == "1"
                    check_access(db, row, actor.id, role, active)
                    name = row.username
                    if (row.role, row.active) == (role, active) and confirmation is None:
                        return accounts(request, unchanged=True)
                    details = {"role": role, "active": "1" if active else "0"}
                expected = account_confirmation(csrf, row, details)
                if confirmation is None:
                    return page(request, "account_confirmation.html", details=details, token=expected,
                                name=name, roles=ROLES, role_label=ROLES[role], row=row, invitation=identity is None)
                if not same_token(expected, confirmation):
                    return accounts(request, error="I dati sono cambiati. Controlla i valori attuali e riprova.",
                                    status=409)
                if identity is None:
                    code = issue_invitation(db, row, name, role)
                else:
                    set_access(db, row, role, active)
        except ValueError as exc:
            return accounts(request, error=str(exc), status=422)
        if identity is None:
            return accounts(request, code=code, invited=name)
        return RedirectResponse(request.url_for("accounts_home").include_query_params(salvato=1), status_code=303)

    @app.post("/account/inviti", name="account_invite", include_in_schema=False)
    async def invitation(request: Request):
        async with import_form(request) as form:
            return await run_in_threadpool(change, request, form)

    @app.post("/account/{identity}/accesso", name="account_access", include_in_schema=False)
    async def edit_access(request: Request, identity: int):
        async with import_form(request) as form:
            return await run_in_threadpool(change, request, form, identity)
