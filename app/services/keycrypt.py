"""Простое шифрование API-ключа: длина шифра = длине ключа, вид как у обычного sk-ключа.

Каждая буква/цифра сдвигается по алфавиту (62 знака) на значение из потока HMAC-SHA256,
построенного от встроенного секрета. Префикс «sk-» и разделители (-, _) остаются на местах.
Чужой (нешифрованный) ключ после расшифровки превращается в мусор, и провайдер его отклоняет.
"""
import hashlib
import hmac

_ALPHA = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
_N = len(_ALPHA)
_KEEP = "sk-"
# Встроенный секрет разбит на части; смените их перед сборкой (и перешифруйте ключ).
_PARTS = (b"IIS\x13ch0ol", b"\xa7k3y-v1:", b"9fQ2\x7e!zLm", b"\x00Xr8#Wd5")


def _shifts(n: int) -> list[int]:
    secret = hashlib.sha256(b"".join(_PARTS)).digest()
    out = bytearray()
    i = 0
    while len(out) < n:
        out += hmac.new(secret, i.to_bytes(4, "big"), hashlib.sha256).digest()
        i += 1
    return [b % _N for b in out[:n]]


def _shift(text: str, sign: int) -> str:
    text = text.strip()
    if any(not 0x21 <= ord(c) <= 0x7E for c in text):
        raise ValueError("invalid characters")
    head = _KEEP if text.startswith(_KEEP) else ""
    rest = text[len(head):]
    out = []
    for c, s in zip(rest, _shifts(len(rest))):
        out.append(_ALPHA[(_ALPHA.index(c) + sign * s) % _N] if c in _ALPHA else c)
    return head + "".join(out)


def encrypt_key(plain: str) -> str:
    return _shift(plain, 1)


def decrypt_key(token: str) -> str:
    return _shift(token, -1)
