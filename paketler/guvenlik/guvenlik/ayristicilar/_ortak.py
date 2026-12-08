"""Ayrıştırıcıların ortak yardımcıları."""

import json
import os
import re
from html import unescape


def json_coz(metin):
    try:
        return json.loads(metin)
    except (TypeError, ValueError):
        return None


def jsonl_coz(metin):
    sonuc = []
    for satir in str(metin or "").splitlines():
        satir = satir.strip()
        if not satir:
            continue
        try:
            v = json.loads(satir)
        except ValueError:
            continue
        if isinstance(v, dict):
            sonuc.append(v)
    return sonuc


def goreli(yol, kok):
    yol = str(yol or "")
    if kok and yol:
        try:
            g = os.path.relpath(yol, kok) if os.path.isabs(yol) else yol
            if not g.startswith(".."):
                return g
        except ValueError:
            pass
    return yol


def html_temizle(metin):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", str(metin or "")))).strip()


def liste(v):
    if v is None:
        return []
    if isinstance(v, list):
        return v
    return [v]


def cwe_bicimle(v):
    """78, '78', 'CWE-78', 'CWE-78: OS Command...' -> 'CWE-78'."""
    m = re.search(r"(\d+)", str(v or ""))
    return f"CWE-{m.group(1)}" if m and str(v).strip() not in ("0", "-1") else ""
