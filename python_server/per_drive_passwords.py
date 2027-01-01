"""Design 182.5: what a password of the management API may not be.

Three rules, the same for the API, tools/etape_users.py and the installer: a
least length, which the configuration may raise ("security"), not the name of
its user, and not one of the few that anybody would try first, with that name
among its words or not.  That list is ours and short on purpose: with a throttle
on the failures (design 182.3) it only has to stop the first handful of guesses,
not every bad idea.

They hold when a password is set.  One that was set before is never looked
at: the server does not have it, only its hash.
"""
import re
from typing import NamedTuple
import unicodedata

MIN_PASSWORD, MAX_MIN_PASSWORD = 12, 128
MAX_PASSWORD_DAYS = 3650
# The words of the obvious ones: a password that is only these, with figures
# and signs around them or in the place of their letters, is refused.
OBVIOUS = ('password', 'passwd', 'passphrase', 'contrasena', 'clave', 'secret', 'secreto',
           'admin', 'administrator', 'administrador', 'root', 'user', 'usuario', 'operator',
           'operador', 'system', 'sistema', 'server', 'servidor', 'etape', 'tape', 'tapes',
           'cinta', 'cintas', 'library', 'libreria', 'storage', 'mainframe', 'welcome',
           'bienvenido', 'hello', 'hola', 'change', 'changeme', 'cambiame', 'letmein', 'login',
           'test', 'testing', 'prueba', 'temporary', 'temporal', 'default', 'company', 'empresa',
           'qwerty', 'asdfgh', 'abc', 'my', 'mi', 'the', 'new', 'nueva', 'iloveyou')
# And what is one key after another, forwards or backwards.
ROWS = ('01234567890123456789', 'abcdefghijklmnopqrstuvwxyz', 'qwertyuiopasdfghjklzxcvbnm')
LEAST_ROW = 6                           # letters of a row that are too many
LEAST_DIFFERENT = 5                     # characters
_AS_LETTERS = str.maketrans({'0': 'o', '1': 'i', '3': 'e', '4': 'a', '5': 's', '7': 't',
                             '@': 'a', '$': 's', '!': 'i'})


class PasswordRules(NamedTuple):
    """days: after how many a password has to be changed; 0, never."""
    min_length: int = MIN_PASSWORD
    days: int = 0


def _letters(text):
    return ''.join(c for c in text if c.isalpha())


def _only_obvious(text, more=()):
    """Whether these letters are words of OBVIOUS, or of these, one after another."""
    ends, words = {0}, (*OBVIOUS, *more)
    for at in range(len(text)):
        if at in ends:
            ends.update(at + len(word) for word in words if text.startswith(word, at))
    return bool(text) and len(text) in ends


def _in_a_row(text):
    return len(text) >= LEAST_ROW and any(text in row or text[::-1] in row for row in ROWS)


def _spelled(text):
    """The letters of a text whose figures stand for some of them; those at its
    ends stand for nothing."""
    text = text.strip(''.join({c for c in text if not c.isalpha()}))
    return _letters(text.translate(_AS_LETTERS))


def _plain(password):
    """In small letters and without accents."""
    return ''.join(c for c in unicodedata.normalize('NFKD', password.casefold())
                   if not unicodedata.combining(c))


def problem(password, name, rules):
    """Why this is not a password for the user `name`, or None."""
    if not isinstance(password, str) or len(password) < rules.min_length:
        return f'A password has {rules.min_length} characters at least'
    plain = _plain(password)
    if name and name in plain and not _letters(plain.replace(name, '')):
        return 'A password is not the name of its user, with or without figures and signs'
    own = re.findall('[a-z]+', name or '')              # maria.lopez: two words
    if (len(set(plain)) < LEAST_DIFFERENT or _in_a_row(plain) or _in_a_row(_letters(plain))
            or _only_obvious(_letters(plain), own) or _only_obvious(_spelled(plain), own)):
        return 'That password is one of the first that anybody would try: choose another'
    return None
