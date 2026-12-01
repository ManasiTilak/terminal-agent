import re


def register(email, password):
    email = email.strip().lower()
    if not re.fullmatch(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", email):
        raise ValueError("invalid email")
    if len(password) < 8:
        raise ValueError("password too short")
    return {"email": email}


def invite(inviter, email):
    email = email.strip().lower()
    if not re.fullmatch(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", email):
        raise ValueError("invalid email")
    return {"from": inviter, "to": email}


def change_email(user, new_email):
    new_email = new_email.strip().lower()
    if not re.fullmatch(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", new_email):
        raise ValueError("invalid email")
    return {**user, "email": new_email}
