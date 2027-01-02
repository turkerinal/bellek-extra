import re

KACIS = re.compile(
    r"(?:\x1b[\]PX^_]|[\x90\x98\x9d-\x9f])[^\x07\x1b\x90\x98\x9c-\x9f\r\n]*(?:\x07|\x1b\\|\x9c)"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|\x1b[ -/]*[0-~]")
_BOSLUK = re.compile(r"[\t-\r\x1c-\x1e\x85\u2028\u2029]+")
_GORUNMEZ = re.compile(
    r"[\x00-\x1f\x7f-\x9f"
    r"\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069"
    r"\u00ad\u034f\u180e\u200b-\u200d\u2060-\u2065\u206a-\u206f\u3164\ufeff\ufff9-\ufffb"
    r"\U000e0000-\U000e0fff]")
_VEKIL = re.compile(r"[\ud800-\udfff]")

_MD_OZEL = re.compile(r"[\\`*_\[\]|~]")
_MD_BAS = re.compile(r"^(?:(?=[#+=-])|(\d{1,9})(?=[.)](?:\s|$)))")


def metin(deger, azami: int = 2000) -> str:
    if deger is None:
        return ""
    m = KACIS.sub("", str(deger))
    m = _GORUNMEZ.sub("", _BOSLUK.sub(" ", m))
    m = _VEKIL.sub("\ufffd", m).strip()
    return m if len(m) <= azami else m[: max(azami - 1, 0)] + "…"


def md(deger, azami: int = 2000) -> str:
    m = _MD_OZEL.sub(r"\\\g<0>", metin(deger, azami))
    m = re.sub(r"&(?=#?\w+;)", "&amp;", m).replace("<", "&lt;").replace(">", "&gt;")
    m = re.sub(r"(?i)\b(www)\.", r"\1\\.", m.replace("://", r":\//"))
    return _MD_BAS.sub(lambda e: (e.group(1) or "") + "\\", m)


def md_kod(deger, azami: int = 2000) -> str:
    m = metin(deger, azami)
    if not m:
        return ""
    sinir = "`" * (max(map(len, re.findall(r"`+", m)), default=0) + 1)
    ara = " " if m[0] == "`" or m[-1] == "`" else ""
    return f"{sinir}{ara}{m}{ara}{sinir}"
