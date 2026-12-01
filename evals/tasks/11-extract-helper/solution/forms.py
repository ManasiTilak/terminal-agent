import re

_EMAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}")


def normalize_email(email):
    email = email.strip().lower()
    if not _EMAIL.fullmatch(email):
        raise ValueError("invalid email")
    return email


def register(email, password):
    email = normalize_email(email)
    if len(password) < 8:
        raise ValueError("password too short")
    return {"email": email}


def invite(inviter, email):
    return {"from": inviter, "to": normalize_email(email)}


def change_email(user, new_email):
    return {**user, "email": normalize_email(new_email)}
