"""OpenCode arka plan servisine `opencode api` üzerinden erişim (servis keşfi ve kimlik doğrulamayı CLI yapar)."""

from __future__ import annotations

import base64
import errno
import http.client
import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request


class OpenCodeHata(Exception):
    def __init__(self, mesaj: str, etiket: str = ""):
        super().__init__(mesaj)
        self.etiket = etiket


class ServisHata(Exception):
    """OpenCode HTTP servisine erişilemedi. Mesaj bilerek geneldir: parola günlüğe/Telegram'a sızmasın."""


_SERVIS_YOLLARI = ("~/.local/state/opencode/service.json", "~/.config/opencode/service.json")
_SERVIS_KULLANICI = "opencode"
SERVIS_ZAMAN_ASIMI = 3.0
SERVIS_OTURUM_AZAMI = 40  # ayrıntısı okunacak en çok çalışan oturum (panel zaten kısaltır)


def _servis_bilgisi(yollar=None):
    """service.json'dan (url, parola); bulunamazsa None."""
    for yol in yollar or _SERVIS_YOLLARI:
        try:
            with open(os.path.expanduser(yol), encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        if (isinstance(d, dict) and isinstance(d.get("url"), str) and d["url"]
                and isinstance(d.get("password"), str) and d["password"]):
            return d["url"].rstrip("/"), d["password"]
    return None


class _YonlendirmeYok(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None  # Authorization başlığı yönlendirmeyle başka adrese taşınmaz


def _http_json(url: str, parola: str, yol: str, zaman_asimi: float) -> dict:
    kimlik = base64.b64encode(f"{_SERVIS_KULLANICI}:{parola}".encode()).decode()
    istek = urllib.request.Request(url + yol, headers={"Authorization": f"Basic {kimlik}",
                                                       "Accept": "application/json"})
    try:
        acici = urllib.request.build_opener(_YonlendirmeYok)
        with acici.open(istek, timeout=zaman_asimi) as y:
            ham = y.read(2_000_000)
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
        raise ServisHata(f"servis isteği başarısız ({type(e).__name__})") from None
    try:
        v = json.loads(ham.decode("utf-8", "replace"))
    except ValueError:
        raise ServisHata("servis yanıtı JSON değil") from None
    return v if isinstance(v, dict) else {}


def servis_aktif_listesi(ac=None, zaman_asimi: float = SERVIS_ZAMAN_ASIMI) -> list[dict]:
    """Doğrudan HTTP ile çalışan oturumlar (yalnız süreç içi `opencode api`'nin gördükleri değil; OpenChamber'da
    elle açılanlar da gelir). Her oturumun başlığı, modeli, klasörü ve zamanı ayrıca okunur. Erişilemezse ServisHata.

    `ac`: testler için `yol -> yanıt sözlüğü` işlevi; verilmezse service.json'daki adres ve parola kullanılır."""
    if ac is None:
        bilgi = _servis_bilgisi()
        if not bilgi:
            raise ServisHata("OpenCode servis bilgisi (service.json) bulunamadı")
        url, parola = bilgi

        def ac(yol: str):
            return _http_json(url, parola, yol, zaman_asimi)

    v = ac("/api/session/active")
    d = v.get("data") if isinstance(v, dict) else None
    if not isinstance(d, dict):
        raise ServisHata("/api/session/active: beklenmeyen yanıt")
    sonuc: list[dict] = []
    for sid in [k for k in d if isinstance(k, str) and k][:SERVIS_OTURUM_AZAMI]:
        tip = d[sid].get("type") if isinstance(d[sid], dict) else None
        try:
            sv = ac(f"/api/session/{_q(sid)}")
        except ServisHata:
            sonuc.append({"id": sid, "_aktif_tip": tip})
            continue
        o = sv.get("data") if isinstance(sv, dict) else None
        if isinstance(o, dict):
            o = dict(o, _aktif_tip=tip)
        else:
            o = {"id": sid, "_aktif_tip": tip}
        sonuc.append(o)
    return sonuc


def _ilk_json(metin: str):
    metin = metin.strip()
    if not metin:
        return None
    return json.JSONDecoder().raw_decode(metin)[0]


_PEM_BLOK_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----")
_PEM_ACIK_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----(?:\r?\n[A-Za-z0-9+/= \t:-]+)*")
_URL_KIMLIK_RE = re.compile(r"(\w+://)[^/\s@]+@")
_AUTH_BASLIK_RE = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{8,}")
_BOT_TOKEN_RE = re.compile(r"\bbot\d+:[A-Za-z0-9_-]{8,}\b")
_HAM_TG_TOKEN_RE = re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b")
_SAGLAYICI_TOKEN_RE = re.compile(
    r"\b(?:sk-ant-[A-Za-z0-9_-]{10,}|sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|AIza[0-9A-Za-z_-]{30,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b"
)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")
# Anahtar adı: alt çizgili ya da tireli (HTTP başlığı: X-API-Key, X-Auth-Token) biçimler.
_KV_AD = (r"""(?<![A-Za-z0-9_-])[A-Za-z0-9_-]*(?:API[-_]?KEY|SECRET[-_]?KEY|PRIVATE[-_]?KEY|ACCESS[-_]?TOKEN|"""
          r"""REFRESH[-_]?TOKEN|AUTH[-_]?TOKEN|BOT[-_]?TOKEN|SECRET|PASSWORD|PASSWD|TOKEN)[A-Za-z0-9_-]*""")
# Tırnak içi değer boşluk içerebilir (PASSWORD="iki kelime"): kapanış tırnağına kadar maskelenir.
_KV_TIRNAK_RE = re.compile(r"""(?i)(""" + _KV_AD + r"""["']?\s*[:=]\s*)(["'])([^"'\n]{4,}?)\2""")
_KV_GIZLI_RE = re.compile(r"""(?i)(""" + _KV_AD + r"""["']?\s*[:=]\s*["']?)([^\s"',;}{]{4,})""")
_COOKIE_RE = re.compile(r"(?i)\b((?:set-)?cookie\s*:\s*)[^\n'\"]+")
_SAYISAL_RE = re.compile(r"[+-]?\d+(?:\.\d+)?")
_KV_HARIC = frozenset({"true", "false", "null", "none"})


def _kv_maskele(m: re.Match) -> str:
    deger = m.group(2)
    if _SAYISAL_RE.fullmatch(deger) or deger.lower() in _KV_HARIC:
        return m.group(0)
    return m.group(1) + "***"


def _kv_tirnak_maskele(m: re.Match) -> str:
    deger = m.group(3).strip()
    if _SAYISAL_RE.fullmatch(deger) or deger.lower() in _KV_HARIC or deger == "***":
        return m.group(0)
    return f"{m.group(1)}{m.group(2)}***{m.group(2)}"


def _maskele(metin: str, ek_sirlar=()) -> str:
    """Telegram'a veya oturuma giden metinlerdeki gizli anahtar, token, parola ve PEM bloklarını gizler."""
    s = _PEM_BLOK_RE.sub("[PEM-MASKELENDI]", metin)
    s = _PEM_ACIK_RE.sub("[PEM-MASKELENDI]", s)
    s = _URL_KIMLIK_RE.sub(r"\1***@", s)
    s = _AUTH_BASLIK_RE.sub(r"\1 ***", s)
    s = _BOT_TOKEN_RE.sub("bot***", s)
    s = _HAM_TG_TOKEN_RE.sub("***", s)
    s = _SAGLAYICI_TOKEN_RE.sub("***", s)
    s = _JWT_RE.sub("***", s)
    s = _COOKIE_RE.sub(r"\1***", s)
    s = _KV_TIRNAK_RE.sub(_kv_tirnak_maskele, s)
    s = _KV_GIZLI_RE.sub(_kv_maskele, s)
    for sir in ek_sirlar or ():
        if isinstance(sir, str) and sir:
            s = s.replace(sir, "***")
    return s


def _q(parca) -> str:
    """Yol parçası (oturum/izin kimliği) URL'de kodlanır: "/", "?" ya da ".." başka uca gidemesin."""
    return urllib.parse.quote(str(parca), safe="")


def _veri(v, yol: str):
    if not isinstance(v, dict) or "data" not in v:
        raise OpenCodeHata(f"{yol}: beklenmeyen boş/bozuk yanıt")
    return v["data"]


class OpenCode:
    def __init__(self, calistir=None, ikili: str = "opencode"):
        self._calistir = calistir or self._alt_surec
        self._ikili = ikili
        self._klasor: dict[str, str | None] = {}  # oturum → klasör (bekleyen_formlar)

    def _alt_surec(self, arglar: list[str], zaman_asimi: float) -> tuple[int, str, str]:
        p = subprocess.run([self._ikili, "api", *arglar], capture_output=True, text=True, errors="replace",
                           timeout=zaman_asimi, stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout, p.stderr

    def api(self, yontem: str, yol: str, govde=None, sorgu: dict | None = None, zaman_asimi: float = 60):
        if sorgu:
            yol += "?" + urllib.parse.urlencode({k: v for k, v in sorgu.items() if v is not None})
        arglar = [yontem.lower(), yol]
        if govde is not None:
            arglar += ["--data", json.dumps(govde, ensure_ascii=False)]
        try:
            rc, out, err = self._calistir(arglar, zaman_asimi)
        except subprocess.TimeoutExpired:
            raise OpenCodeHata(f"{yontem} {yol}: zaman aşımı") from None
        except OSError as e:
            if e.errno == errno.E2BIG:  # gövde komut satırı sınırını aştı (ikili yok sanılmasın)
                raise OpenCodeHata(f"{yontem} {yol.split('?')[0]}: istek gövdesi çok büyük") from None
            # ikili yok / çalıştırılamıyor (servis PATH'i)
            raise OpenCodeHata(f"{self._ikili} çalıştırılamadı ({type(e).__name__}); servis PATH'ini denetleyin") from None
        try:
            veri = _ilk_json(out)
        except ValueError:
            veri = None
        if rc != 0:
            etiket = veri.get("_tag", "") if isinstance(veri, dict) else ""
            msj = veri.get("message", "") if isinstance(veri, dict) else ""
            ham = msj or err.strip() or out.strip() or "hata"
            # Önce maskele, sonra kısalt: sınırda bölünen bir anahtar desenden kaçmasın.
            raise OpenCodeHata(f"{yontem} {yol.split('?')[0]}: {_maskele(ham)[:200]}", etiket)
        return veri

    # --- oturumlar ---
    def oturumlar(self, dizin: str, sinir: int = 40) -> list[dict]:
        v = self.api("get", "/api/session", sorgu={"directory": dizin, "parentID": "null", "archived": "false",
                                                    "limit": str(sinir), "order": "desc"})
        d = _veri(v, "/api/session")
        if not isinstance(d, list):
            raise OpenCodeHata("/api/session: liste bekleniyordu")
        return d

    def oturum(self, sid: str) -> dict:
        d = _veri(self.api("get", f"/api/session/{_q(sid)}"), f"/api/session/{_q(sid)}")
        if not isinstance(d, dict):
            raise OpenCodeHata(f"/api/session/{_q(sid)}: nesne bekleniyordu")
        return d

    def oturum_ac(self, dizin: str, model: dict | None, ajan: str | None) -> dict:
        govde = {"location": {"directory": dizin}}
        if model:
            govde["model"] = model
        if ajan:
            govde["agent"] = ajan
        d = _veri(self.api("post", "/api/session", govde), "/api/session")
        if not isinstance(d, dict) or not d.get("id"):
            raise OpenCodeHata("/api/session: geçersiz oturum yanıtı")
        return d

    def modeller(self, dizin: str) -> list[dict]:
        """Oturumda kullanılabilen sohbet modelleri; her birinde `variants` (efor seçenekleri) olabilir."""
        d = _veri(self.api("get", "/api/model", sorgu={"location[directory]": dizin}), "/api/model")
        if not isinstance(d, list):
            raise OpenCodeHata("/api/model: liste bekleniyordu")
        return d

    def model_degistir(self, sid: str, ref: dict) -> None:
        """Oturumun modelini ve eforunu (`variant`) sonraki model çağrısından itibaren değiştirir."""
        self.api("post", f"/api/session/{_q(sid)}/model", {"model": ref})

    def baslik_ver(self, sid: str, baslik: str) -> None:
        self.api("patch", f"/api/session/{_q(sid)}", {"title": baslik})

    def gonder(self, sid: str, metin: str, mesaj_id: str | None = None, teslim: str | None = None) -> dict:
        """teslim: "steer" süren turun sonraki model çağrısından önce araya girer (sunucu varsayılanı), "queue" turun
        bitmesini bekler. Aynı `mesaj_id` ile yineleme ikinci mesaj eklemez."""
        govde = {"text": metin}
        if teslim:
            govde["delivery"] = teslim
        if mesaj_id:
            govde["id"] = mesaj_id
        d = _veri(self.api("post", f"/api/session/{_q(sid)}/prompt", govde), f"/api/session/{_q(sid)}/prompt")
        if not isinstance(d, dict) or not d.get("id"):
            raise OpenCodeHata(f"/api/session/{_q(sid)}/prompt: geçersiz mesaj yanıtı")
        return d

    def mesajlar(self, sid: str, sinir: int = 40, tur: str | None = None, sira: str = "desc") -> list[dict]:
        """Varsayılan en yeniden eskiye; `tur` ile yalnız bir mesaj türü (user, assistant, idle…)."""
        d = _veri(self.api("get", f"/api/session/{_q(sid)}/message",
                           sorgu={"limit": str(sinir), "order": sira, "type": tur}), f"/api/session/{_q(sid)}/message")
        if not isinstance(d, list):
            raise OpenCodeHata(f"/api/session/{_q(sid)}/message: liste bekleniyordu")
        return d

    def mesaj_sayfasi(self, sid: str, sinir: int = 100, imlec: str | None = None) -> tuple[list[dict], str | None]:
        """En yeniden eskiye bir sayfa ve daha eski sayfanın imleci (yoksa None)."""
        sorgu = {"limit": str(sinir), "cursor": imlec} if imlec else {"limit": str(sinir), "order": "desc"}
        v = self.api("get", f"/api/session/{_q(sid)}/message", sorgu=sorgu)
        if not isinstance(v, dict):
            raise OpenCodeHata(f"/api/session/{_q(sid)}/message: beklenmeyen yanıt")
        veri = v.get("data") or []
        if not isinstance(veri, list):
            raise OpenCodeHata(f"/api/session/{_q(sid)}/message: liste bekleniyordu")
        return veri, ((v.get("cursor") or {}).get("next") if len(veri) >= sinir else None)

    def calisanlar(self) -> set[str]:
        v = self.api("get", "/api/session/active")
        d = v.get("data") if isinstance(v, dict) else None
        if not isinstance(d, dict):
            raise OpenCodeHata("/api/session/active: beklenmeyen yanıt")
        sonuc: set[str] = set()
        for sid, bilgi in d.items():
            if not isinstance(sid, str) or not sid:
                continue
            tip = bilgi.get("type") if isinstance(bilgi, dict) else None
            if aktif_tip_calisiyor(tip):
                sonuc.add(sid)
        return sonuc

    def servis_aktif(self) -> list[dict]:
        """Çalışan oturumların ayrıntıları (doğrudan HTTP; OpenChamber'da elle açılanlar da gelir)."""
        return servis_aktif_listesi()

    def gelen_kutusu(self, sid: str) -> list[dict]:
        d = _veri(self.api("get", f"/api/session/{_q(sid)}/inbox"), f"/api/session/{_q(sid)}/inbox")
        return d if isinstance(d, list) else []

    def izinler(self, sid: str) -> list[dict]:
        d = _veri(self.api("get", f"/api/session/{_q(sid)}/permission"), f"/api/session/{_q(sid)}/permission")
        return d if isinstance(d, list) else []

    def izin_yanitla(self, sid: str, izin_id: str, karar: str) -> None:
        self.api("post", f"/api/session/{_q(sid)}/permission/{_q(izin_id)}/reply", {"decision": karar})

    def formlar(self, sid: str) -> list[dict]:
        d = _veri(self.api("get", f"/api/session/{_q(sid)}/form"), f"/api/session/{_q(sid)}/form")
        return d if isinstance(d, list) else []

    def form(self, sid: str, form_id: str) -> dict:
        """Tek form ve durumu (`state.status`: pending, answered, cancelled)."""
        yol = f"/api/session/{_q(sid)}/form/{_q(form_id)}"
        d = _veri(self.api("get", yol), yol)
        if not isinstance(d, dict):
            raise OpenCodeHata(f"{yol}: nesne bekleniyordu")
        return d

    def form_yanitla(self, sid: str, form_id: str, yanit: dict) -> None:
        self.api("post", f"/api/session/{_q(sid)}/form/{_q(form_id)}/reply", {"answer": yanit})

    def bekleyen_formlar(self, dizinler) -> list[dict]:
        """Yanıt bekleyen formlar. /api/form klasör başınadır: verilen klasörler ve çalışan oturumlarınkiler
        sorulur (soru bekleyen oturum çalışır sayılır; alt ajanlar da listededir)."""
        klasorler = dict.fromkeys(d for d in dizinler if d)
        for sid in self.calisanlar():
            if sid not in self._klasor:
                try:
                    self._klasor[sid] = (self.oturum(sid).get("location") or {}).get("directory")
                except OpenCodeHata:
                    continue
            if self._klasor[sid]:
                klasorler[self._klasor[sid]] = None
        sonuc: dict[str, dict] = {}
        for d in klasorler:
            v = _veri(self.api("get", "/api/form", sorgu={"location[directory]": d}), "/api/form")
            sonuc.update((f["id"], f) for f in v or [] if isinstance(f, dict) and f.get("id"))
        return list(sonuc.values())

    def durdur(self, sid: str) -> bool:
        """Oturumun çalışan turunu keser (session.interrupt). True: bir tur gerçekten durduruldu; False: çalışan
        bir şey yoktu. Yanıt beklenen biçimde değilse OpenCodeHata (sessizce "durdu" sanılmasın)."""
        v = self.api("post", f"/api/session/{_q(sid)}/interrupt", {})
        if not isinstance(v, dict) or not isinstance(v.get("interrupted"), bool):
            raise OpenCodeHata(f"/api/session/{_q(sid)}/interrupt: beklenmeyen yanıt")
        return v["interrupted"]


def hata_ozeti(mesaj: dict, azami: int = 300) -> str:
    """Bir OpenCode iletisinin hata nedenini kısa, maskelenmiş tek satır olarak döndürür (yoksa boş)."""
    if not isinstance(mesaj, dict):
        return ""
    e = mesaj.get("error")
    if not isinstance(e, dict) or not e:
        return ""
    tur = str(e.get("type") or "").strip()
    msj = str(e.get("message") or "").strip()
    durum = e.get("status")
    govde = (e.get("response") or {}).get("body") if isinstance(e.get("response"), dict) else None
    if isinstance(govde, str):
        try:
            v = json.loads(govde)
            ic = v.get("error") if isinstance(v, dict) else None
            if isinstance(ic, dict) and ic.get("message"):
                ic_tur = str(ic.get("type") or "").strip()
                if ic_tur and ic_tur != tur:
                    tur = f"{tur}/{ic_tur}" if tur else ic_tur
                msj = str(ic.get("message")).strip()
        except (ValueError, TypeError):
            pass
    baslik = tur + (f" (HTTP {durum})" if durum not in (None, "") else "")
    metin = f"{baslik}: {msj}" if baslik and msj else (baslik or msj)
    metin = " ".join(_maskele(metin).split())
    return metin if len(metin) <= azami else metin[: azami - 1] + "…"


def ucretsiz_model(m: dict) -> bool:
    """Ücretsiz sohbet modeli: opencode/opencode-go sağlayıcısında tüm ücret dilimleri sıfır (ya da adı -free)."""
    if not isinstance(m, dict):
        return False
    if m.get("providerID") not in ("opencode", "opencode-go"):
        return False
    if m.get("type", "chat") != "chat" or m.get("enabled", True) is False:
        return False
    cost = m.get("cost")
    if isinstance(cost, list) and cost:
        return all(isinstance(c, dict) and c.get("input") == 0 and c.get("output") == 0 for c in cost)
    return str(m.get("id") or "").endswith("-free")


def efor_duzelt(ref: dict, model: dict | None) -> tuple[dict, str | None]:
    """Model tanımındaki efor (variant) seçeneklerine göre ref'i düzeltir: desteklenmeyen efor GÖNDERİLMEZ.
    Geçersiz/olmayan efor sessizce atılmaz; ikinci değer olarak kullanıcıya söylenecek kısa uyarı döner."""
    r = {k: v for k, v in (ref or {}).items() if k in ("providerID", "id", "variant") and v}
    v = r.get("variant")
    if not v or not isinstance(model, dict):
        return r, None
    var = model.get("variants") or []
    if isinstance(var, dict):
        var = list(var)
    izin = [str(x.get("id") if isinstance(x, dict) else x) for x in var if x]
    if v == "default":
        if "default" not in izin:
            r.pop("variant", None)
        return r, None
    if v not in izin:
        r.pop("variant", None)
        sec = ", ".join(izin) if izin else "bu modelde efor seçeneği yok"
        return r, (f"{r.get('providerID')}/{r.get('id')} modelinde '{v}' eforu yok ({sec}); "
                   "varsayılan efor kullanılıyor.")
    return r, None


def son_metin(mesaj: dict) -> str:
    """Asistan mesajının metin parçaları (düşünme ve araç parçaları hariç)."""
    return "".join(p.get("text", "") for p in mesaj.get("content") or [] if p.get("type") == "text").strip()


def ozet(oturum: dict) -> str:
    oc = ((oturum.get("metadata") or {}).get("openchamber") or {})
    return ((oc.get("assist") or {}).get("recap") or "").strip()


def son_etkinlik(oturum: dict) -> float:
    """ms. OpenChamber'ın tur bitişi varsa o (time.updated meta güncellemelerinde de değişir), yoksa updated."""
    oc = ((oturum.get("metadata") or {}).get("openchamber") or {})
    t = oturum.get("time") or {}
    return max((oc.get("turn") or {}).get("endedAt") or 0, t.get("busy") or 0, t.get("created") or 0) or t.get("updated") or 0


def is_durumu(oturum: dict) -> str:
    return ((((oturum.get("metadata") or {}).get("openchamber") or {}).get("work") or {}).get("state") or "")


AKTIF_TIPLER = ("running", "busy", "working")


def aktif_tip_calisiyor(tip) -> bool:
    """/api/session/active kaydındaki tür çalışan mı? None (tür verilmemiş) çalışıyor sayılır."""
    return tip is None or tip in AKTIF_TIPLER


def oturum_calisiyor_mu(o: dict, *, servis_kaydi: bool = False, simdi: float | None = None,
                        bayat_sn: float | None = None) -> bool:
    """Oturum gerçekten çalışıyor mu? Telegram /calisan ile asistan-oc (liste/durum) aynı kuralı paylaşır.

    `servis_kaydi=True`: canlı aktif listeden (/api/session/active ya da CLI kilidi/kuyruğu) geldi.
    OpenCode'da `time.busy` turun başlangıç damgasıdır (uzun turlarda güncellenmez), bu nedenle canlı
    aktif kayıtta `busy` yaşı kesmesi uygulanmaz; yalnız pasif tip, bitmiş tur (`idle > busy`) veya
    kapalı OpenChamber durumu elenir.
    `servis_kaydi=False`: aktif listede olmayan yedek kayıt (ör. botun izlediği işler); taze `busy`
    damgası zorunludur ve `bayat_sn` verildiyse bundan eski damga bayat sayılır.
    """
    if not isinstance(o, dict) or not o.get("id"):
        return False
    if not aktif_tip_calisiyor(o.get("_aktif_tip")):
        return False
    if is_durumu(o) in ("done", "idle", "closed", "stopped"):
        return False
    t = o.get("time") if isinstance(o.get("time"), dict) else {}
    busy = t.get("busy") or 0
    idle = t.get("idle") or 0
    busy_var = isinstance(busy, (int, float)) and not isinstance(busy, bool) and busy > 0
    idle_var = isinstance(idle, (int, float)) and not isinstance(idle, bool) and idle > 0
    if busy_var and idle_var and idle > busy:
        return False  # tur bitti; busy damgası önceki tura ait
    if servis_kaydi:
        return True
    if not busy_var:
        return False
    if bayat_sn is not None and simdi is not None and simdi * 1000 - busy > bayat_sn * 1000:
        return False
    return True
