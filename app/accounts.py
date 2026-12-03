"""Personal accounts, expiring invitations and revocable sessions."""
import argparse
import hashlib
import re
import secrets
import time
from getpass import getpass

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .database import build_engine, init_db, lock_catalogue_write
from .models import Account, LoginSession

ROLES = {"lettore": "Lettore", "contributore": "Contributore", "admin": "Amministratore"}
SESSION_SECONDS = 12 * 3600


def username_key(value):
    value = value.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._@+-]{1,99}", value):
        raise ValueError("Usa da 2 a 100 caratteri per il nome utente, senza spazi.")
    return value


def fingerprint(value):
    return hashlib.sha256(value.encode()).hexdigest()


def derive(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**17,
                          r=8, p=1, dklen=32, maxmem=256 * 1024**2).hex()


def new_password(password):
    if not 12 <= len(password) <= 256:
        raise ValueError("Scegli una password da 12 a 256 caratteri.")
    salt = secrets.token_hex(16)
    return f"scrypt1:{salt}:{derive(password, salt)}"


def verify_password(password, encoded):
    if not encoded or not 1 <= len(password) <= 256:
        return False
    method, salt, expected = encoded.split(":")
    return method == "scrypt1" and secrets.compare_digest(derive(password, salt), expected)


def authenticate(engine, username, password):
    now = int(time.time())
    with Session(engine) as db:
        row = db.scalar(select(Account).where(Account.username == username.strip().lower()))
        if not row or not row.active or row.blocked_until > now or not row.password_hash:
            return None
        identity, previous = row.id, row.password_hash
    valid = verify_password(password, previous)
    with Session(engine) as db, db.begin():
        lock_catalogue_write(db)
        row = db.get(Account, identity)
        if not row.active or row.password_hash != previous or row.blocked_until > now:
            return None
        if not valid:
            row.attempts += 1
            if row.attempts >= 8:
                row.blocked_until, row.attempts = now + 600, 0
            return None
        row.attempts = row.blocked_until = 0
        db.execute(delete(LoginSession).where(LoginSession.expires <= now))
        token = secrets.token_urlsafe(32)
        db.add(LoginSession(token_hash=fingerprint(token), account_id=row.id,
                            csrf=secrets.token_urlsafe(32), expires=now + SESSION_SECONDS))
        return token


def invite_target(db, name, role):
    if role not in ROLES:
        raise ValueError("Seleziona un ruolo disponibile.")
    row = db.scalar(select(Account).where(Account.username == name))
    if row and row.password_hash:
        raise ValueError("Questo nome utente è già in uso.")
    return row


def issue_invitation(db, row, name, role):
    if not row:
        row = Account(username=name, role=role)
        db.add(row)
    code = secrets.token_urlsafe(32)
    row.active = True
    row.role, row.invitation, row.invite_until = role, fingerprint(code), int(time.time()) + 48 * 3600
    return code


def activate(engine, code, password):
    key = fingerprint(code.strip())
    with Session(engine) as db:
        account = db.scalar(select(Account.id).where(Account.invitation == key, Account.active.is_(True),
                                                      Account.invite_until > int(time.time())))
    if account is None:
        raise ValueError("Il codice di invito è scaduto o è già stato utilizzato.")
    encoded = new_password(password)
    with Session(engine) as db, db.begin():
        lock_catalogue_write(db)
        row = db.get(Account, account)
        if not row.active or row.invitation != key or row.invite_until <= int(time.time()):
            raise ValueError("Il codice di invito è scaduto o è già stato utilizzato.")
        row.password_hash, row.invitation, row.invite_until = encoded, None, 0


def check_access(db, row, actor_id, role, active):
    if not row or role not in ROLES:
        raise ValueError("Account o ruolo non disponibile.")
    if row.id == actor_id and (not active or role != row.role):
        raise ValueError("Per modificare i permessi del tuo account serve un altro amministratore.")
    if active and not row.active and not row.password_hash:
        raise ValueError("Per riabilitare questo account occorre generare un nuovo invito.")
    if row.active and row.role == "admin" and row.password_hash and (not active or role != "admin"):
        count = db.scalar(select(func.count()).select_from(Account).where(
            Account.active.is_(True), Account.role == "admin", Account.password_hash.is_not(None)))
        if count <= 1:
            raise ValueError("Serve almeno un amministratore attivo con una password impostata.")


def set_access(db, row, role, active):
    if row.role != role or row.active != active:
        db.execute(delete(LoginSession).where(LoginSession.account_id == row.id))
        row.role, row.active = role, active
        if not active:
            row.invitation, row.invite_until = None, 0


def local_account(engine, command, username, password):
    name, encoded = username_key(username), new_password(password)
    with Session(engine) as db, db.begin():
        lock_catalogue_write(db)
        row = db.scalar(select(Account).where(Account.username == name))
        if command == "create-admin":
            if row:
                raise ValueError("Esiste già un account con questo nome.")
            db.add(Account(username=name, password_hash=encoded, role="admin"))
        else:
            if not row or not row.active:
                raise ValueError("Account attivo non trovato.")
            row.password_hash, row.invitation, row.attempts, row.blocked_until = encoded, None, 0, 0
            db.execute(delete(LoginSession).where(LoginSession.account_id == row.id))


def main():
    parser = argparse.ArgumentParser(description="Gestione locale degli account dell’Atlante")
    parser.add_argument("azione", choices=("create-admin", "reset-password"))
    parser.add_argument("utente")
    args = parser.parse_args()
    pw = getpass("Nuova password (almeno 12 caratteri): ")
    if pw != getpass("Ripeti la password: "):
        parser.exit(1, "Le password non coincidono.\n")
    engine = build_engine()
    init_db(engine)
    try:
        local_account(engine, args.azione, args.utente, pw)
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
    print("Account aggiornato.")


if __name__ == "__main__":
    main()
