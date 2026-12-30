"""CLI arka uçları: Claude Code (`claude -p`) ve Antigravity CLI (`agy -p`) oturumları, OpenCode arayüzüyle.

Bot ve `asistan-oc` OpenCode HTTP API'sinin oturum/mesaj/izin biçimini kullanır. Bu modül aynı yöntemleri
(`oturum_ac`, `gonder`, `mesajlar`, `izinler`, `izin_yanitla`, `durdur` …) ve aynı veri biçimini yerel bir depoyla
sunar; böylece OpenCode'u olmayan biri de botu yalnız Claude Code ya da yalnız agy ile kullanabilir.

Depo: `<durum dizini>/cli/<oturum>/` — `meta.json` (oturum), `mesajlar.jsonl` (user/assistant/idle), `izin/`
(bekleyen izin istekleri), `yanit/` (izin yanıtları), `isci.kilit` (tek işçi).

Bir mesaj gönderilince (`gonder`) ayrık bir işçi süreci (`python -m yonlendirici.cli_oturum isci <oturum>`)
başlar; kuyruktaki kullanıcı mesajlarını sırayla CLI'ye verir, yanıtı ve tur sonunu (`idle`) yazar.

İzinler:
- Claude Code iş oturumu: `--permission-prompt-tool` ile `izin_mcp` sunucusu; araç izni tur sürerken bekleyen
  izin olarak görünür, bot Telegram'da düğmeyle sorar, yanıt gelene dek tur bekler (OpenCode'daki gibi).
- agy iş oturumu: başsız agy onay soramaz, reddettiği ilk eylemde turu `denied_actions` ile bitirir. İşçi bunu
  bekleyen izin olarak yazar; onaylanırsa konuşma o eylem türüne izinle kaldığı yerden sürer. `--sandbox` ve yıkıcı
  komut reddi her zaman açıktır (reddetme kuralı izinden önce gelir).
- Asistan (ajan `asistan`): soru sorulmaz. Yalnız `asistan-oc` komutu çalışır (Claude: `--tools Bash` +
  `Bash(asistan-oc *)`, `--permission-prompts none`; agy: `accept-edits` kipi + `command(asistan-oc)` izni, ayrı
  boş çalışma dizini). Bellek komutları `asistan-oc bellek …` üzerinden geçer.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import agy_kafes
from . import ayar as A
from .opencode import _SERVIS_YOLLARI, OpenCodeHata, _maskele

CLAUDE_SAGLAYICI = "claude-code"
AGY_SAGLAYICI = "agy"
ONEK = {CLAUDE_SAGLAYICI: "cc_", AGY_SAGLAYICI: "agy_"}
SAGLAYICI_ONEK = {v: k for k, v in ONEK.items()}

# Claude Code takma adları (her zaman o ailenin en yeni modeli) ve efor seçenekleri (`claude --effort`).
CLAUDE_MODELLERI = ("sonnet", "opus", "haiku", "fable")
CLAUDE_EFOR = ("low", "medium", "high", "xhigh", "max")
# agy: yıkıcı ve geri alınamaz komutlar her kipte reddedilir (bellek devret ile aynı liste). Asıl sınır --sandbox.
AGY_RET = ("command(rm)", "command(sudo)", "command(git push)", "command(git reset)", "command(git clean)",
           "command(dd)", "command(mkfs)", "command(shred)", "command(chown)")
ASISTAN_AJAN = "asistan"
ASISTAN_KOMUT = "asistan-oc"

TUR_AZAMI_SN = 4 * 3600      # bir CLI turunun en uzun süresi
IZIN_BEKLEME_SN = 6 * 3600   # agy'nin reddettiği eylem için kullanıcı yanıtı en çok bu kadar beklenir
# agy iş oturumunda Telegram'dan verilebilecek izin kategorileri (sandbox içinde kalır). unsandboxed, mcp,
# execute_url ve agy'nin ileride ekleyeceği bilinmeyen kategoriler verilmez.
AGY_VERILEBILIR = frozenset({"command", "write_file", "read_file", "read_url"})
# agy asistanında (sandbox'sız) yalnız command(asistan-oc) açık; dosya, web, MCP ve sandbox dışı hepsi kapalı.
AGY_ASISTAN_RET = ("write_file(*)", "read_file(*)", "read_url(*)", "execute_url(*)", "mcp(*)", "unsandboxed(*)")
# İzin düğmesinden sonra işi sürdüren iletinin ilk satırı: bellek (bellek/hosts/hook.py BOT_IZIN_ONEKI) yalnız iletinin
# başında ve birebir tanır, bu iletide kayıt aramaz. Metni değiştirme; tanımayan eski bellek iletiyi olağan işler.
IZIN_ONEKI = "[İZİN YANITI — bunu bot iletti]\n"
ASISTAN_RET_AZAMI = 3        # agy asistanı reddedilen eylemden sonra en çok bu kadar kez notla sürdürülür
AGY_KILIT_BEKLEME_SN = 900   # agy çağrıları seri: başka bir agy işi sürerken en çok bu kadar beklenir


def depo_dizini() -> Path:
    return Path(os.environ.get("YONLENDIRICI_CLI_DIZIN") or A.DURUM_DIZINI / "cli")


def _ms() -> int:
    return int(time.time() * 1000)


def _kimlik(onek: str) -> str:
    # Zaman önekli: sözlük sırası oluşturma sırasıdır.
    return f"{onek}{time.time_ns():x}{secrets.token_hex(3)}"


def _json_yaz(yol: Path, veri) -> None:
    yol.parent.mkdir(parents=True, exist_ok=True)
    gecici = yol.with_name(f".{yol.name}.{os.getpid()}.{secrets.token_hex(2)}")
    gecici.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    os.chmod(gecici, 0o600)
    os.replace(gecici, yol)


def _json_oku(yol: Path, yedek=None):
    try:
        return json.loads(yol.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return yedek


def saglayici(sid: str) -> str | None:
    for onek, sag in SAGLAYICI_ONEK.items():
        if isinstance(sid, str) and sid.startswith(onek):
            return sag
    return None

CLI_FORM = "frm_cli_"  # tur sonu sorusundan türetilen form kimliği


def _guvenli_sid(sid: str) -> str:
    if not isinstance(sid, str) or not re.fullmatch(r"(cc|agy)_[0-9a-f]{8,40}", sid):
        raise OpenCodeHata(f"geçersiz oturum kimliği: {sid!r}", "SessionNotFoundError")
    return sid


# ---------------------------------------------------------------------------------------------------- depo
AGY_LISTE_OMRU = 600  # sn


class Depo:
    def __init__(self, kok: Path | None = None):
        self.kok = Path(kok) if kok else depo_dizini()

    def dizin(self, sid: str) -> Path:
        return self.kok / _guvenli_sid(sid)

    def meta(self, sid: str) -> dict:
        m = _json_oku(self.dizin(sid) / "meta.json")
        if not isinstance(m, dict):
            raise OpenCodeHata(f"oturum yok: {sid}", "SessionNotFoundError")
        return m

    def meta_yaz(self, sid: str, m: dict) -> None:
        _json_yaz(self.dizin(sid) / "meta.json", m)

    def meta_guncelle(self, sid: str, **alanlar) -> dict:
        with self._kilit(sid, "meta"):
            m = self.meta(sid)
            for k, v in alanlar.items():
                if k == "time":
                    m.setdefault("time", {}).update(v)
                elif v is None:
                    m.pop(k, None)
                else:
                    m[k] = v
            m.setdefault("time", {})["updated"] = _ms()
            self.meta_yaz(sid, m)
            return m

    def _kilit(self, sid: str, ad: str):
        return _DosyaKilidi(self.dizin(sid) / f".{ad}.kilit")

    def mesaj_ekle(self, sid: str, mesaj: dict) -> dict:
        mesaj = dict(mesaj)
        mesaj.setdefault("id", _kimlik("msg_"))
        mesaj.setdefault("time", {"created": _ms()})
        yol = self.dizin(sid) / "mesajlar.jsonl"
        with self._kilit(sid, "mesaj"):
            with open(yol, "a", encoding="utf-8") as f:
                f.write(json.dumps(mesaj, ensure_ascii=False) + "\n")
            os.chmod(yol, 0o600)
        return mesaj

    def tum_mesajlar(self, sid: str) -> list[dict]:
        """Eskiden yeniye."""
        self.meta(sid)  # yoksa SessionNotFoundError
        yol = self.dizin(sid) / "mesajlar.jsonl"
        sonuc: list[dict] = []
        try:
            with open(yol, encoding="utf-8", errors="replace") as f:
                for satir in f:
                    try:
                        m = json.loads(satir)
                    except ValueError:
                        continue
                    if isinstance(m, dict):
                        sonuc.append(m)
        except FileNotFoundError:
            pass
        return sonuc

    # Kuyruk: gönderilen mesaj işçi turu başlatana dek dökümde değil kuyruktadır. Böylece tur sürerken gelen
    # ikinci mesaj, birinci turun idle kaydından ÖNCE dökümde görünmez (bot yanıtı yanlış mesaja bağlamaz).
    def kuyruga_ekle(self, sid: str, mesaj: dict) -> None:
        yol = self.dizin(sid) / "kuyruk.jsonl"
        with self._kilit(sid, "kuyruk"):
            with open(yol, "a", encoding="utf-8") as f:
                f.write(json.dumps(mesaj, ensure_ascii=False) + "\n")
            os.chmod(yol, 0o600)

    def mesaj_var(self, sid: str, mesaj_id: str) -> bool:
        try:
            kuyruk = (self.dizin(sid) / "kuyruk.jsonl").read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            kuyruk = ""
        return json.dumps(mesaj_id) in kuyruk or any(m.get("id") == mesaj_id for m in self.tum_mesajlar(sid))

    def kuyruktan_al(self, sid: str) -> list[dict]:
        yol = self.dizin(sid) / "kuyruk.jsonl"
        with self._kilit(sid, "kuyruk"):
            try:
                satirlar = yol.read_text(encoding="utf-8", errors="replace").splitlines()
            except FileNotFoundError:
                return []
            yol.unlink(missing_ok=True)
        sonuc = []
        for s in satirlar:
            try:
                m = json.loads(s)
            except ValueError:
                continue
            if isinstance(m, dict):
                sonuc.append(m)
        return sonuc

    def kuyruk_var(self, sid: str) -> bool:
        try:
            return (self.dizin(sid) / "kuyruk.jsonl").stat().st_size > 0
        except OSError:
            return False

    def oturumlar(self) -> list[str]:
        if not self.kok.is_dir():
            return []
        return [p.name for p in self.kok.iterdir() if p.is_dir() and saglayici(p.name) and (p / "meta.json").is_file()]


class _DosyaKilidi:
    def __init__(self, yol: Path, bloklama: bool = True):
        self.yol, self.bloklama, self.fd = yol, bloklama, None

    def __enter__(self):
        self.yol.parent.mkdir(parents=True, exist_ok=True)
        self.fd = os.open(self.yol, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | (0 if self.bloklama else fcntl.LOCK_NB))
        except BlockingIOError:
            os.close(self.fd)
            self.fd = None
            raise
        return self

    def __exit__(self, *_):
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
            self.fd = None


# ---------------------------------------------------------------------------------------------- arka uç
class CliArkaUc:
    """OpenCode arayüzünü taklit eden Claude Code / agy arka ucu."""

    def __init__(self, ayar: dict | None = None, depo: Depo | None = None, baslat=None):
        """`baslat`: işçi başlatıcı. Verilmezse (asistan-oc) işçi başlatılmaz: mesaj kuyrukta kalır, bot
        `uyandir()` ile başlatır. Neden: asistan bir CLI'nin kısıtlı ortamında (agy, Claude kabuğu) çalışır; iş
        süreci onun kısıtlarını (ağ, dosya erişimi) devralmamalı."""
        self.ayar = ayar or {}
        self.depo = depo or Depo()
        self._baslat = baslat

    def uyandir(self) -> list[str]:
        """Kuyruğunda mesaj olan ve işçisi çalışmayan oturumların işçisini başlatır (bot yoklama döngüsü)."""
        if self._baslat is None:
            return []
        baslatilan = []
        for sid in self.depo.oturumlar():
            if self._calisiyor(sid):
                continue
            if self.depo.kuyruk_var(sid):
                try:
                    self._baslat(sid)
                    baslatilan.append(sid)
                except OSError:
                    continue
            else:
                try:
                    self._yarim_turu_kapat(sid)
                except (BlockingIOError, OSError):
                    continue  # tam o anda işçi başladı ya da dosya okunamadı: sonraki yoklamada
        return baslatilan

    def _yarim_turu_kapat(self, sid: str) -> None:
        """İşçi turu alıp tur sonu yazmadan öldüyse (SIGKILL, OOM, yeniden başlatma) son kayıt kullanıcı mesajı kalır:
        izleyici ve /calisan takılmasın diye tur `failed` kapatılır, bekleyen izinler düşürülür."""
        try:
            son = self.depo.tum_mesajlar(sid)[-1:]
        except (OSError, OpenCodeHata):
            return
        if not son or son[0].get("type") != "user":
            return
        with _DosyaKilidi(self.depo.dizin(sid) / "isci.kilit", bloklama=False):
            son = self.depo.tum_mesajlar(sid)[-1:]
            if not son or son[0].get("type") != "user" or self.depo.kuyruk_var(sid):
                return
            _izinleri_dusur(self.depo.dizin(sid), "işçi durdu")
            notlar = agy_kafes.yarim_temizle() if saglayici(sid) == AGY_SAGLAYICI else []
            ek = ("\n\n" + "\n".join(notlar)) if notlar else ""
            self.depo.mesaj_ekle(sid, {"type": "assistant", "content": [{"type": "text", "text":
                                 "(CLI işçisi tur bitmeden durdu: süreç öldürüldü ya da sistem yeniden başladı; "
                                 "tur yarım kaldı. İsterseniz yeniden gönderin.)" + ek}]})
            self.depo.mesaj_ekle(sid, {"type": "idle", "outcome": "failed"})
            self.depo.meta_guncelle(sid, time={"idle": _ms()})

    # --- oturumlar
    def oturumlar(self, dizin: str | None = None, sinir: int = 40) -> list[dict]:
        liste = []
        for sid in self.depo.oturumlar():
            try:
                m = self._goster(sid)
            except OpenCodeHata:
                continue
            if dizin and ((m.get("location") or {}).get("directory") or "").rstrip("/") != str(dizin).rstrip("/"):
                continue
            liste.append(m)
        liste.sort(key=lambda m: (m.get("time") or {}).get("updated") or 0, reverse=True)
        return liste[:sinir]

    def _goster(self, sid: str) -> dict:
        m = self.depo.meta(sid)
        m = {k: v for k, v in m.items() if not k.startswith("_")}
        if self._calisiyor(sid) or self.depo.kuyruk_var(sid):
            # İşçi canlıysa ya da kuyrukta bekleyen tur varsa damga taze: eski turun idle'ı busy'den yeni kalmasın.
            m["time"] = dict(m.get("time") or {}, busy=_ms())
        m["parentID"] = None
        return m

    def oturum(self, sid: str) -> dict:
        return self._goster(sid)

    def oturum_ac(self, dizin: str, model: dict | None, ajan: str | None) -> dict:
        sag = (model or {}).get("providerID")
        if sag not in ONEK:
            raise OpenCodeHata(f"CLI arka ucu bu sağlayıcıyı bilmiyor: {sag!r}")
        if not model.get("id"):
            raise OpenCodeHata("model adı eksik")
        d = Path(dizin).expanduser()
        if not d.is_dir():
            raise OpenCodeHata(f"dizin yok: {dizin}")
        _ikili(sag)  # CLI kurulu değilse oturum hiç açılmasın
        sid = _kimlik(ONEK[sag])
        simdi = _ms()
        meta = {"id": sid, "title": "Yeni sohbet", "agent": ajan or "build",
                "model": {k: v for k, v in model.items() if k in ("providerID", "id", "variant") and v},
                "location": {"directory": str(d.resolve())}, "time": {"created": simdi, "updated": simdi},
                "metadata": {}, "_cli": {"oturum": None, "izinli": []}}
        self.depo.dizin(sid).mkdir(parents=True, mode=0o700)
        self.depo.meta_yaz(sid, meta)
        return self._goster(sid)

    def modeller(self, dizin: str | None = None) -> list[dict]:
        sonuc: list[dict] = []
        if _ikili_var(CLAUDE_SAGLAYICI):
            for ad in self.ayar.get("claude_modelleri") or CLAUDE_MODELLERI:
                sonuc.append({"providerID": CLAUDE_SAGLAYICI, "id": ad, "name": f"Claude Code {ad}", "type": "chat",
                              "enabled": True, "variants": list(CLAUDE_EFOR)})
        if _ikili_var(AGY_SAGLAYICI):
            from .asistan_cli import AGY_MODELLERI
            for ad in self.ayar.get("agy_modelleri") or AGY_MODELLERI:
                sonuc.append({"providerID": AGY_SAGLAYICI, "id": ad, "name": f"agy {ad}", "type": "chat",
                              "enabled": True, "variants": []})
        return sonuc

    def agy_listede_yok(self) -> list[str]:
        """Sunulan agy modellerinden `agy models` çıktısında olmayanlar. Liste okunamazsa boş (bir şey elenmez)."""
        sunulan = [m["id"] for m in self.modeller() if m["providerID"] == AGY_SAGLAYICI]
        if not sunulan:
            return []
        canli = self._agy_canli()
        return [ad for ad in sunulan if ad not in canli] if canli else []

    def _agy_canli(self) -> set[str]:
        """`agy models` çıktısındaki adlar. Komut ~2-3 sn sürdüğü için başarılı sonuç kısa süre saklanır (menünün her
        sayfası beklemesin); okunamayan liste saklanmaz."""
        saklanan = getattr(self, "_agy_canli_saklanan", None)
        if saklanan and time.monotonic() - saklanan[0] < AGY_LISTE_OMRU:
            return saklanan[1]
        try:
            r = subprocess.run([_ikili(AGY_SAGLAYICI), "models"], capture_output=True, text=True, timeout=30,
                               stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError, UnicodeError):
            return set()
        canli = {s.split("\t")[0].strip() for s in r.stdout.splitlines() if "\t" in s}
        if r.returncode != 0 or not canli:
            return set()
        self._agy_canli_saklanan = (time.monotonic(), canli)
        return canli

    def model_degistir(self, sid: str, ref: dict) -> None:
        m = self.depo.meta(sid)
        if (ref or {}).get("providerID") != (m.get("model") or {}).get("providerID"):
            raise OpenCodeHata("CLI oturumunun sağlayıcısı değiştirilemez (yalnız aynı CLI içinde model/efor); "
                               "başka bir CLI için yeni oturum açın")
        self.depo.meta_guncelle(sid, model={k: v for k, v in ref.items() if k in ("providerID", "id", "variant") and v})

    def baslik_ver(self, sid: str, baslik: str) -> None:
        self.depo.meta_guncelle(sid, title=str(baslik)[:200])

    def gonder(self, sid: str, metin: str, mesaj_id: str | None = None, teslim: str | None = None) -> dict:
        """Mesaj kuyruğa girer, süren tur bitince okunur (`teslim` CLI'de etkisizdir). Aynı `mesaj_id` bir kez eklenir."""
        self.depo.meta(sid)
        if mesaj_id and self.depo.mesaj_var(sid, mesaj_id):
            return {"id": mesaj_id}
        mid = mesaj_id or _kimlik("msg_")
        self.depo.kuyruga_ekle(sid, {"id": mid, "type": "user", "text": metin,
                                     "content": [{"type": "text", "text": metin}], "time": {"created": _ms()}})
        self.depo.meta_guncelle(sid, time={"updated": _ms()})
        if self._baslat is not None:
            self._baslat(sid)
        return {"id": mid}

    # --- mesajlar
    def mesajlar(self, sid: str, sinir: int = 40, tur: str | None = None, sira: str = "desc") -> list[dict]:
        liste = [m for m in self.depo.tum_mesajlar(sid) if not tur or m.get("type") == tur]
        if sira == "desc":
            liste.reverse()
        return liste[:sinir]

    def mesaj_sayfasi(self, sid: str, sinir: int = 100, imlec: str | None = None) -> tuple[list[dict], str | None]:
        liste = list(reversed(self.depo.tum_mesajlar(sid)))
        bas = int(imlec) if imlec and str(imlec).isdigit() else 0
        sayfa = liste[bas:bas + sinir]
        return sayfa, (str(bas + sinir) if bas + sinir < len(liste) else None)

    # --- durum
    def _calisiyor(self, sid: str) -> bool:
        try:
            with _DosyaKilidi(self.depo.dizin(sid) / "isci.kilit", bloklama=False):
                return False
        except BlockingIOError:
            return True
        except OSError:
            return False

    def calisanlar(self) -> set[str]:
        # Kuyrukta bekleyen (işçisi henüz başlamamış) oturum da çalışıyor sayılır: tur sırada.
        return {sid for sid in self.depo.oturumlar() if self._calisiyor(sid) or self.depo.kuyruk_var(sid)}

    def calisiyor(self, sid: str) -> bool:
        self.depo.meta(sid)
        return self._calisiyor(sid) or self.depo.kuyruk_var(sid)

    def servis_aktif(self) -> list[dict]:
        sonuc = []
        for sid in self.calisanlar():
            try:
                sonuc.append(dict(self._goster(sid), _aktif_tip="busy"))
            except OpenCodeHata:
                continue
        return sonuc

    def gelen_kutusu(self, sid: str) -> list[dict]:
        return []

    def formlar(self, sid: str) -> list[dict]:
        """Son tur soruyla bittiyse (ve yanıt henüz gelmediyse) o sorular form biçiminde."""
        self.depo.meta(sid)
        if self._calisiyor(sid) or self.depo.kuyruk_var(sid):
            return []
        for m in reversed(self.depo.tum_mesajlar(sid)):
            if m.get("type") == "user":
                break
            if m.get("type") == "assistant":
                from .form_ilet import alanlar_yap
                alanlar = alanlar_yap(m.get("sorular") or [])
                if not alanlar:
                    break
                return [{"id": f"{CLI_FORM}{m['id']}", "sessionID": sid, "title": "Questions",
                         "metadata": {"kind": "question"}, "fields": alanlar}]
        return []

    def form(self, sid: str, form_id: str) -> dict:
        bekliyor = any(f["id"] == form_id for f in self.formlar(sid))
        return {"state": {"status": "pending" if bekliyor else "answered"}}

    def bekleyen_formlar(self, dizinler) -> list[dict]:
        sonuc = []
        for sid in self.depo.oturumlar():
            try:
                sonuc += self.formlar(sid)
            except (OSError, OpenCodeHata):
                continue
        return sonuc

    def izinler(self, sid: str) -> list[dict]:
        d = self.depo.dizin(sid)
        self.depo.meta(sid)
        sonuc = []
        for p in sorted((d / "izin").glob("*.json")) if (d / "izin").is_dir() else []:
            if (d / "yanit" / p.name).exists():
                continue
            iz = _json_oku(p)
            if isinstance(iz, dict) and iz.get("id"):
                sonuc.append(iz)
        return sonuc

    def izin_yanitla(self, sid: str, izin_id: str, karar: str) -> None:
        if karar not in ("once", "always", "reject"):
            raise OpenCodeHata(f"geçersiz izin kararı: {karar!r}")
        if not re.fullmatch(r"izn_[0-9a-f]{8,40}", str(izin_id)):
            raise OpenCodeHata(f"geçersiz izin kimliği: {izin_id!r}")
        d = self.depo.dizin(sid)
        if not (d / "izin" / f"{izin_id}.json").is_file():
            raise OpenCodeHata(f"izin isteği yok: {izin_id}", "PermissionNotFoundError")
        _json_yaz(d / "yanit" / f"{izin_id}.json", {"decision": karar, "time": _ms()})

    def durdur(self, sid: str) -> bool:
        self.depo.meta(sid)
        # "dur" kilidi: işçi kuyruğu alırken ve süreç başlatırken araya girilemez. "Çalışıyor mu" da bu kilit altında
        # sorulur; yoksa soru ile kuyruk boşaltma arasında işçi işi alıp durdurulamadan çalıştırırdı.
        with self.depo._kilit(sid, "dur"):
            calisiyor = self._calisiyor(sid)
            # Kuyrukta bekleyen (ör. kendiliğinden verilmiş onay) ileti durdurmadan sonra yeni tur başlatmasın.
            bekleyen = self.depo.kuyruktan_al(sid)
            if not calisiyor and not bekleyen:
                return False
            for x in bekleyen:
                self.depo.mesaj_ekle(sid, x)
            if not calisiyor:  # işçi başlamadan bekleyen tur: kesilmiş sayılır
                self.depo.mesaj_ekle(sid, {"type": "idle", "outcome": "interrupted"})
                return True
            _json_yaz(self.depo.dizin(sid) / "durdur", {"time": _ms()})
            pgid = (self.depo.meta(sid).get("_cli") or {}).get("pgid")
            if isinstance(pgid, int) and pgid > 1:
                try:
                    os.killpg(pgid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass
        return True


# ---------------------------------------------------------------------------------------------- işçi
_TASINAN_ORTAM = frozenset({"PATH", "PYTHONPATH", "HOME", "USER", "LANG", "LANGUAGE", "TZ", "ASISTAN_OC_DIZIN",
                            "BELLEK_VAULT"})
_TASINAN_ONEK = ("LC_", "XDG_", "YONLENDIRICI_")


def isci_baslat(sid: str) -> None:
    """Ayrık işçi süreci: bottan ve asistan-oc'tan bağımsız yaşar (bot yeniden başlasa da tur sürer)."""
    paket_ust = str(Path(__file__).resolve().parent.parent)
    ortam = dict(os.environ)
    ortam["PYTHONPATH"] = paket_ust + (os.pathsep + ortam["PYTHONPATH"] if ortam.get("PYTHONPATH") else "")
    gunluk = depo_dizini() / _guvenli_sid(sid) / "isci.log"
    komut = [sys.executable, "-m", "yonlendirici.cli_oturum", "isci", sid]
    # Bot systemd altında çalışıyorsa işçi ayrı bir geçici birimde başlar: botun cgroup'unda (MemoryMax=300M) kalsa
    # CLI'nin belleği botu öldürebilir, bot yeniden başlarken de süren tur kesilirdi.
    if os.environ.get("INVOCATION_ID") and shutil.which("systemd-run"):
        birim = f"ty-cli-{sid}-{secrets.token_hex(2)}"
        # Yalnız yol/yerel ayar değişkenleri taşınır (birim özellikleri `systemctl show` ile okunabilir: sır yazılmaz).
        # CLI'ler kendi kimliklerini kendi dosyalarından okur.
        ek = [f"--setenv={k}={v}" for k, v in sorted(ortam.items())
              if v and "\n" not in v and (k in _TASINAN_ORTAM or k.startswith(_TASINAN_ONEK))]
        try:
            p = subprocess.run(["systemd-run", "--user", "--collect", "--quiet", f"--unit={birim}",
                                "-p", f"StandardOutput=append:{gunluk}", "-p", f"StandardError=append:{gunluk}",
                                *ek, *komut], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
            if p.returncode == 0:
                return
        except (OSError, subprocess.SubprocessError):
            pass
    with open(gunluk, "a", encoding="utf-8") as g:
        subprocess.Popen(komut, stdin=subprocess.DEVNULL, stdout=g, stderr=g, start_new_session=True, env=ortam,
                         close_fds=True)


def _ikili(sag: str) -> str:
    ad = "claude" if sag == CLAUDE_SAGLAYICI else "agy"
    yol = os.environ.get(f"YONLENDIRICI_{ad.upper()}") or shutil.which(ad)
    if not yol:
        raise OpenCodeHata(f"{ad} bulunamadı (PATH'te yok); {ad} CLI'sini kurun ya da başka bir model seçin")
    return yol


def _ikili_var(sag: str) -> bool:
    try:
        _ikili(sag)
        return True
    except OpenCodeHata:
        return False


def isci(sid: str, depo: Depo | None = None, ayar: dict | None = None, calistir=None) -> int:
    """Kuyruktaki kullanıcı mesajlarını sırayla işler. Kilit tutuluyorsa başka bir işçi çalışıyordur: çıkar."""
    depo = depo or Depo()
    ayar = ayar if ayar is not None else _ayar_guvenli()
    kilit_yolu = depo.dizin(sid) / "isci.kilit"
    deneme = 0
    while True:
        try:
            with _DosyaKilidi(kilit_yolu, bloklama=False):
                deneme = 0
                while True:
                    with depo._kilit(sid, "dur"):  # eski işaret ile yeni kuyruk arasına düz "dur" giremez
                        (depo.dizin(sid) / "durdur").unlink(missing_ok=True)
                        bekleyen = depo.kuyruktan_al(sid)
                    if not bekleyen:
                        break
                    for m in bekleyen:
                        depo.mesaj_ekle(sid, m)
                    tur_isle(sid, bekleyen, depo, ayar, calistir)
        except BlockingIOError:
            # Kilit kısa süre yoklama (calisanlar/uyandir) ile tutulmuş olabilir: biraz bekle; uzun sürerse başka işçi.
            deneme += 1
            if deneme > 20:
                return 0
            time.sleep(0.05)
            continue
        # Kilit bırakıldıktan sonra yeniden bak: tam bırakırken gelen mesaj kuyrukta kalmasın.
        if not depo.kuyruk_var(sid):
            return 0


def _ayar_guvenli() -> dict:
    try:
        return A.ayar_yukle()
    except Exception:  # noqa: BLE001 — ayar okunamasa da tur çalışsın (varsayılanlarla)
        return dict(A.VARSAYILAN)


def _bellek_soru(ayar: dict, islem: str, girdi: str = "") -> str | None:
    """Soru biçimi ve ayrıştırması motorundur (`bellek soru`). Kasa yoksa ya da motor eskiyse özellik kapalıdır."""
    kasa = str(ayar.get("bellek_vault") or "")
    yol = Path(kasa).expanduser() / "bellek"
    if not kasa or not yol.is_file():
        return None
    try:
        p = subprocess.run([str(yol), "soru", islem], input=girdi, capture_output=True, text=True, errors="replace",
                           timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout if p.returncode == 0 else None


def tur_isle(sid: str, bekleyen: list[dict], depo: Depo, ayar: dict, calistir=None) -> None:
    meta = depo.meta(sid)
    depo.meta_guncelle(sid, time={"busy": _ms()})
    metin = "\n\n".join((m.get("text") or "").strip() for m in bekleyen if (m.get("text") or "").strip())
    sag = (meta.get("model") or {}).get("providerID")
    sonuc = "succeeded"
    yonerge = (_bellek_soru(ayar, "yonerge") or "").strip()
    if yonerge:
        metin = f"{metin}\n\n[bellek] {yonerge}"
    surucu = None
    try:
        if (depo.dizin(sid) / "durdur").exists():
            yanit, sonuc = "", "interrupted"
        elif sag == CLAUDE_SAGLAYICI:
            yanit, sonuc = ClaudeSurucu(sid, depo, ayar, calistir).tur(metin)
        elif sag == AGY_SAGLAYICI:
            surucu = AgySurucu(sid, depo, ayar, calistir)
            yanit, sonuc = surucu.tur(metin)
        else:
            yanit, sonuc = f"bilinmeyen sağlayıcı: {sag}", "failed"
    except Exception as e:  # noqa: BLE001 — işçi hiçbir koşulda turu açık bırakmasın
        yanit, sonuc = f"CLI turu hata verdi: {_maskele(str(e))[:500]}", "failed"
    if (depo.dizin(sid) / "durdur").exists():
        sonuc = "interrupted"
        (depo.dizin(sid) / "durdur").unlink(missing_ok=True)
    if yanit and sonuc != "interrupted":
        ek = {}
        if yonerge and sonuc == "succeeded":
            try:
                v = json.loads(_bellek_soru(ayar, "ayikla", yanit) or "{}")
                if v.get("sorular"):
                    ek, yanit = {"sorular": v["sorular"]}, v.get("metin") or "(Kararınızı bekliyorum; soru aşağıda.)"
            except ValueError:
                pass
        depo.mesaj_ekle(sid, {"type": "assistant", "content": [{"type": "text", "text": yanit}], **ek})
    elif sonuc == "interrupted" and surucu is not None and surucu.notlar:  # ayıklama uyarısı kesilen turda da ulaşsın
        depo.mesaj_ekle(sid, {"type": "assistant", "content": [{"type": "text", "text": "\n".join(surucu.notlar)}]})
    # Yanıtlanmamış izin istekleri tur bitince geçersizdir: bot artık sormasın.
    _izinleri_dusur(depo.dizin(sid), "tur bitti")
    depo.mesaj_ekle(sid, {"type": "idle", "outcome": sonuc})
    depo.meta_guncelle(sid, time={"idle": _ms()}, _cli=dict(depo.meta(sid).get("_cli") or {}, pgid=None))


def _izinleri_dusur(d: Path, neden: str) -> None:
    if (d / "izin").is_dir():
        for p in (d / "izin").glob("*.json"):
            if not (d / "yanit" / p.name).exists():
                _json_yaz(d / "yanit" / p.name, {"decision": "reject", "time": _ms(), "neden": neden})


def _surec(cmd: list[str], cwd: str, ortam: dict, zaman_asimi: float, depo: Depo, sid: str) -> tuple[int, str, str]:
    """Kendi süreç grubunda çalışır (durdur tüm ağacı keser); grup kimliği meta'ya yazılır."""
    p = None
    try:
        with agy_kafes.sinyal_ertele(), depo._kilit(sid, "dur"):
            if (depo.dizin(sid) / "durdur").exists():
                return 130, "", "durduruldu"
            p = subprocess.Popen(cmd, cwd=cwd, env=ortam, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True, errors="replace", start_new_session=True)
            depo.meta_guncelle(sid, _cli=dict(depo.meta(sid).get("_cli") or {}, pgid=p.pid))
        out, err = p.communicate(timeout=zaman_asimi)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        out, err = p.communicate()
        return 124, out or "", (err or "") + "\nzaman aşımı"
    except BaseException:
        if p is None:
            raise
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            p.wait(timeout=5)
        except subprocess.SubprocessError:
            pass
        raise
    return p.returncode, out or "", err or ""


def _cocuk_ortam(sid: str) -> dict:
    ortam = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
    ortam["YONLENDIRICI_CLI_OTURUM"] = sid
    return ortam


def asistan_yonergesi(ayar: dict, cli: str) -> str:
    """Asistan ajanının yönergesi: OpenCode ajan dosyasıyla aynı metin (tek kaynak), bellek komutları
    `asistan-oc bellek` üzerinden. Dosya bulunamazsa OpenCodeHata (asistan kısıtsız çalışmasın)."""
    adaylar = [ayar.get("asistan_yonerge"), "~/.config/opencode/agents/asistan.md",
               str(Path(__file__).resolve().parent.parent / "sablon" / "asistan.md")]
    for a in adaylar:
        if not a:
            continue
        p = Path(str(a)).expanduser()
        if p.is_file():
            metin = p.read_text(encoding="utf-8")
            if metin.startswith("---"):
                _, _, metin = metin[3:].partition("\n---")
            metin = metin.strip().replace("./bellek ", "asistan-oc bellek ").replace("`./bellek`", "`asistan-oc bellek`")
            return (metin + f"\n\n# Çalışma ortamı\n\nBu asistan {cli} üzerinde çalışıyor. Kabukta yalnız `asistan-oc` "
                    "komutu çalışır; bellek komutlarını da `asistan-oc bellek <alt komut> …` biçiminde çalıştır "
                    "(ör. `asistan-oc bellek recall \"kelimeler\"`). Dosya okuma/yazma, web ve başka araçlar kapalıdır.")
    raise OpenCodeHata("asistan yönergesi bulunamadı (asistan_yonerge ayarı ya da ~/.config/opencode/agents/asistan.md)")


class ClaudeSurucu:
    def __init__(self, sid: str, depo: Depo, ayar: dict, calistir=None):
        self.sid, self.depo, self.ayar = sid, depo, ayar
        self.calistir = calistir or _surec

    def komut(self, metin: str, meta: dict) -> list[str]:
        model = meta.get("model") or {}
        cli = meta.get("_cli") or {}
        cmd = [_ikili(CLAUDE_SAGLAYICI), "-p", metin, "--output-format", "json", "--model", str(model.get("id"))]
        if model.get("variant") in CLAUDE_EFOR:
            cmd += ["--effort", model["variant"]]
        if cli.get("oturum"):
            cmd += ["--resume", cli["oturum"]]
        if meta.get("agent") == ASISTAN_AJAN:
            # --restricted: kullanıcı/proje/yerel ayar dosyaları (ör. ~/.claude/settings.json'daki `Bash(git diff *)`
            # izinleri, defaultMode) yok sayılır; yalnız --tools/--allowedTools geçerli. dontAsk: izinli olmayan reddedilir.
            cmd += ["--restricted", "--permission-mode", "dontAsk", "--tools", "Bash",
                    "--allowedTools", f"Bash({ASISTAN_KOMUT} *)", "--permission-prompts", "none", "--strict-mcp-config", "--append-system-prompt", asistan_yonergesi(self.ayar, "Claude Code")]
        else:
            mcp = {"mcpServers": {"tyizin": {"command": sys.executable, "args": ["-m", "yonlendirici.izin_mcp",
                                                                                  str(self.depo.dizin(self.sid))],
                                             "env": {"PYTHONPATH": str(Path(__file__).resolve().parent.parent)}}}}
            cmd += ["--mcp-config", json.dumps(mcp), "--permission-prompt-tool", "mcp__tyizin__izin"]
        return cmd

    def tur(self, metin: str) -> tuple[str, str]:
        meta = self.depo.meta(self.sid)
        cwd = (meta.get("location") or {}).get("directory") or str(Path.home())
        if meta.get("agent") == ASISTAN_AJAN:
            # Claude Code çalışma dizinindeki salt okunur komutları (git log, cat) --restricted/dontAsk'ta da
            # kendiliğinden onaylar (canlı sınama 2026-12-08): asistan vault yerine boş ayrı dizinde çalışır.
            # Dizin sabit kalmalı: --resume oturumu çalışma dizinine göre bulur.
            d = A.DURUM_DIZINI / "asistan-claude"
            d.mkdir(parents=True, exist_ok=True, mode=0o700)
            cwd = str(d)
        rc, out, err = self.calistir(self.komut(metin, meta), cwd, _cocuk_ortam(self.sid),
                                     float(self.ayar.get("cli_tur_azami_sn") or TUR_AZAMI_SN), self.depo, self.sid)
        try:
            d = json.loads(out.strip().splitlines()[-1]) if out.strip() else None
        except ValueError:
            d = None
        if not isinstance(d, dict):
            return (_maskele((err or out).strip())[-1500:] or f"claude çıktı üretmedi (çıkış {rc})"), "failed"
        if isinstance(d.get("session_id"), str):
            m = self.depo.meta(self.sid)
            self.depo.meta_guncelle(self.sid, _cli=dict(m.get("_cli") or {}, oturum=d["session_id"]))
        yanit = str(d.get("result") or "").strip()
        ret = d.get("permission_denials") or []
        if ret and meta.get("agent") == ASISTAN_AJAN:
            ozet = "; ".join(_izin_ozeti(r.get("tool_name"), r.get("tool_input")) for r in ret[:3] if isinstance(r, dict))
            yanit += f"\n\n(reddedilen araç: {_maskele(ozet)[:300]})"
        if rc != 0 or d.get("is_error"):
            return (yanit or _maskele(err.strip())[-1500:] or f"claude hata verdi (çıkış {rc})"), "failed"
        return yanit, "succeeded"


def _izin_ozeti(arac, girdi) -> str:
    g = girdi if isinstance(girdi, dict) else {}
    for k in ("command", "file_path", "path", "url", "pattern", "notebook_path"):
        if g.get(k):
            return f"{arac}: {g[k]}"
    return str(arac or "?")


def agy_kancasi_var(vault: Path) -> bool:
    """bellek agy kancaları (yazma kapısı) kurulu mu: küresel köprü ya da vault'un kendi kancası."""
    for p in (Path.home() / ".gemini/config/hooks.json", vault / ".agents/hooks.json"):
        try:
            if "hook" in p.read_text(encoding="utf-8") and "agy" in p.read_text(encoding="utf-8"):
                return True
        except OSError:
            continue
    return False


AGY_GIRISSIZ_RE = re.compile(r"not signed in|agy login|authentication (?:required|timed out)|waiting for authentication", re.I)
OPENCODE_SERVIS = tuple(Path(os.path.expanduser(p)) for p in _SERVIS_YOLLARI)


class AgySurucu:
    def __init__(self, sid: str, depo: Depo, ayar: dict, calistir=None, uyu=time.sleep):
        self.sid, self.depo, self.ayar = sid, depo, ayar
        self.calistir = calistir or _surec
        self.uyu = uyu
        self.notlar: list[str] = []

    def _dizin(self, meta: dict) -> str:
        if meta.get("agent") == ASISTAN_AJAN:
            # Asistan dosya yazmaz: accept-edits kipinde düzenlemeler onaylanır, bu yüzden boş ayrı dizinde çalışır.
            d = A.DURUM_DIZINI / "asistan-agy"
            d.mkdir(parents=True, exist_ok=True, mode=0o700)
            return str(d)
        d = (meta.get("location") or {}).get("directory") or ""
        vault = Path(str(self.ayar.get("bellek_vault") or "")).expanduser() if self.ayar.get("bellek_vault") else None
        if vault and Path(d).resolve() == vault.resolve() and not agy_kancasi_var(vault):
            raise OpenCodeHata("agy vault içinde çalıştırılmaz: bellek agy kancaları (yazma kapısı) kurulu değil "
                               "(./bellek install --host agy); bir proje klasöründe oturum açın")
        return d

    def komut(self, metin: str, meta: dict, ek_izin: list[str] | None = None) -> list[str]:
        model = meta.get("model") or {}
        cli = meta.get("_cli") or {}
        izin = sorted(set((cli.get("izinli") or []) + (ek_izin or [])))
        ayarlar: dict = {"permissions": {"deny": list(AGY_RET)}}
        cmd = [_ikili(AGY_SAGLAYICI), "-p", metin, "--model", str(model.get("id")), "--output-format",
               "json", "--print-timeout", f"{int(self.ayar.get('cli_tur_azami_sn') or TUR_AZAMI_SN)}s"]
        if meta.get("agent") == ASISTAN_AJAN:
            # accept-edits başsızda izin listesinde olmayan her komutu reddeder; çalışma dizini dışına yönlendirme de
            # (`> dosya`) onay ister ve reddedilir (canlı sınama 2026-12-08, agy 1.5.26). --sandbox YOK: sandbox ağı
            # ve ev dizinini kapatır, asistan-oc OpenCode servisine ve bot durumuna ulaşamazdı. Dosya aracı yazımı
            # her yerde reddedilir (Deny > Allow).
            ayarlar["permissions"]["allow"] = [f"command({ASISTAN_KOMUT})"]
            ayarlar["permissions"]["deny"] += list(AGY_ASISTAN_RET)
            cmd += ["--mode", "accept-edits"]
        else:
            cmd.insert(cmd.index("--output-format"), "--sandbox")
            if izin:
                ayarlar["permissions"]["allow"] = izin
        cmd += ["--settings", json.dumps(ayarlar)]
        if cli.get("oturum"):
            cmd += ["--conversation", cli["oturum"]]
        return cmd

    def _kafes(self, cwd: str, meta: dict) -> agy_kafes.Kafes:
        """agy yalnız projeyi (asistan: asistan-oc'nin gereklerini) görür; yalıtılamıyorsa çalışmaz."""
        yaz: list = []
        oku: list = []
        if meta.get("agent") == ASISTAN_AJAN:
            oc = shutil.which(ASISTAN_KOMUT)
            paket = os.environ.get("ASISTAN_OC_DIZIN")
            if oc and not paket:  # kurulu betikteki paket yolu
                try:
                    m = re.search(r'^DIZIN="\$\{ASISTAN_OC_DIZIN:-(/[^}"]+)\}"', Path(oc).read_text(encoding="utf-8"), re.M)
                    paket = m.group(1) if m else None
                except (OSError, UnicodeError):
                    pass
            # `token` bilerek yok: asistan-oc onu kullanmaz.
            oku = [x for x in (oc, paket, A.AYAR_DIZINI / "ayar.json", *OPENCODE_SERVIS) if x]
            kasa = self.ayar.get("bellek_vault") or (self.ayar.get("dizinler") or [None])[0]
            # Botun durum klasörü salt okunur (yetki ve eşleştirme kayıtları); yalnız asistan-oc'un yazdıkları açık.
            durum = A.DURUM_DIZINI
            acik = [self.depo.kok, *(durum / x for x in ("agy", "codex", "cache"))]
            for d in acik:
                d.mkdir(parents=True, exist_ok=True, mode=0o700)
            kuyruk = durum / "asistan_isler.jsonl"
            os.close(os.open(kuyruk, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600))
            oku.append(durum)
            yaz = [*acik, kuyruk] + ([Path(str(kasa)).expanduser()] if kasa else [])
        try:
            return agy_kafes.Kafes(cwd, ek_yaz=yaz, ek_oku=oku)
        except agy_kafes.KafesMesgul:
            raise BlockingIOError from None  # başka kafes (ör. bellek devri) sürüyor: kilit gibi beklenir
        except agy_kafes.KafesHatasi as e:
            raise OpenCodeHata(str(e)) from None

    def _calistir_kilitli(self, cmd: list[str], cwd: str, meta: dict):
        """agy çağrıları seri (agy-alt ile ortak kilit) ve kota bekleme kipine saygılı."""
        alt = Path.home() / ".local/state/agy-alt"
        bekleme = alt / "bekleme_ts"
        try:
            bitis = int(bekleme.read_text().strip())
        except (OSError, ValueError):
            bitis = 0
        if bitis > time.time():
            raise OpenCodeHata(f"agy kotası dolu; {time.strftime('%d.%m %H:%M', time.localtime(bitis))} tarihine "
                               "kadar agy çağrılmıyor")
        kilit = (alt if alt.is_dir() else A.DURUM_DIZINI) / "kilit"
        bas = time.time()
        while True:
            try:
                with _DosyaKilidi(kilit, bloklama=False):
                    kafes, ortam = self._kafes(cwd, meta), _cocuk_ortam(self.sid)
                    ortam = (agy_kafes.girisli_ortam(kafes, cmd[0], ortam) if self.calistir is _surec
                             else agy_kafes.ortam(ortam))
                    if ortam is None:
                        self.notlar += kafes.bitir()
                        raise OpenCodeHata(agy_kafes.GIRIS_YOK)
                    try:
                        with agy_kafes.kesinti_koru():
                            return self.calistir(kafes.argv(cmd), cwd, ortam,
                                                 float(self.ayar.get("cli_tur_azami_sn") or TUR_AZAMI_SN) + 60,
                                                 self.depo, self.sid)
                    except agy_kafes.Kesildi:
                        return 130, "", "durduruldu"
                    finally:
                        self.notlar += kafes.bitir()
            except BlockingIOError:
                if time.time() - bas > AGY_KILIT_BEKLEME_SN:
                    raise OpenCodeHata("başka bir agy işi sürüyor (agy çağrıları sırayla çalışır); sonra yeniden deneyin") from None
                if (self.depo.dizin(self.sid) / "durdur").exists():
                    return 130, "", "durduruldu"
                self.uyu(3)

    @staticmethod
    def _coz(out: str) -> dict | None:
        for satir in reversed(out.strip().splitlines()):
            try:
                d = json.loads(satir)
            except ValueError:
                continue
            if isinstance(d, dict):
                return d
        return None

    def tur(self, metin: str) -> tuple[str, str]:
        self.notlar = []
        try:
            yanit, sonuc = self._tur(metin)
        except OpenCodeHata as e:
            if self.notlar:
                raise OpenCodeHata(f"{e}\n\n" + "\n".join(self.notlar)) from None
            raise
        return "\n\n".join([x for x in (yanit, "\n".join(self.notlar)) if x]), sonuc

    def _tur(self, metin: str) -> tuple[str, str]:
        meta = self.depo.meta(self.sid)
        cwd = self._dizin(meta)
        asistan = meta.get("agent") == ASISTAN_AJAN
        if asistan and not (meta.get("_cli") or {}).get("oturum"):
            metin = (f"[ASİSTAN YÖNERGESİ — bu konuşma boyunca geçerli]\n{asistan_yonergesi(self.ayar, 'agy')}"
                     f"\n\n[KULLANICI MESAJI]\n{metin}")
        parcalar: list[str] = []
        ek_izin: list[str] = []
        asistan_ret = 0
        for _ in range(20):  # aynı turda en çok 20 izin sorusu
            rc, out, err = self._calistir_kilitli(self.komut(metin, meta, ek_izin), cwd, meta)
            d = self._coz(out)
            if not isinstance(d, dict):
                if rc == 130 or (self.depo.dizin(self.sid) / "durdur").exists():
                    return "\n\n".join(parcalar), "interrupted"
                if AGY_GIRISSIZ_RE.search(err + out):
                    return "\n\n".join(parcalar + [agy_kafes.GIRIS_YOK]), "failed"
                return "\n\n".join(parcalar + [_maskele((err or out).strip())[-1500:] or f"agy çıktı üretmedi (çıkış {rc})"]), "failed"
            if isinstance(d.get("conversation_id"), str):
                m = self.depo.meta(self.sid)
                self.depo.meta_guncelle(self.sid, _cli=dict(m.get("_cli") or {}, oturum=d["conversation_id"]))
                meta = self.depo.meta(self.sid)
            yanit = str(d.get("response") or "").strip()
            if yanit:
                parcalar.append(yanit)
            ret = [r for r in (d.get("denied_actions") or []) if isinstance(r, dict)]
            if d.get("status") and d["status"] != "SUCCESS":
                return "\n\n".join(parcalar + [f"agy hata: {_maskele(str(d.get('error') or d['status']))[:300]}"]), "failed"
            if not ret:
                return "\n\n".join(parcalar), ("succeeded" if rc == 0 else "failed")
            eylemler = sorted({str(r.get("action") or "?") for r in ret})
            adlar = ", ".join(sorted({str(r.get("display_name") or r.get("action") or "?") for r in ret}))
            verilemez = [e for e in eylemler if e not in AGY_VERILEBILIR]
            if verilemez and not asistan:
                # sandbox dışı çalışma, MCP, URL çalıştırma ve bilinmeyen kategoriler bot üzerinden hiç verilmez
                # (tam yetkide de): sorulmaz, iş o noktada durur.
                return "\n\n".join(parcalar + [f"(agy bot üzerinden verilemez bir izin istedi: {', '.join(verilemez)}; "
                                                 "iş o noktada durdu. Gerekirse işi agy'de doğrudan çalıştırın.)"]), "succeeded"
            if asistan:
                # agy reddedilen ilk eylemde turu boş keser; asistan öteki soruları yanıtlayabilsin diye konuşma bir
                # notla sürer (izin genişlemez). En çok ASISTAN_RET_AZAMI kez.
                asistan_ret += 1
                if asistan_ret > ASISTAN_RET_AZAMI:
                    return "\n\n".join(parcalar + [f"(asistan izinli olmayan bir eylem denedi ve reddedildi: {adlar})"]), "succeeded"
                metin = (f"[BOT NOTU] Denediğin eylem reddedildi ({adlar}): izinli değil. Bu kısıtı aşmaya çalışma, "
                         "aynı eylemi yeniden deneme. Kabukta yalnız asistan-oc çalışır. Kullanıcının isteğinin kalanını "
                         "izinli komutlarla bitir ve yanıtını ver; yapamadığın kısmı açıkça söyle.")
                continue
            karar = self._izin_bekle(eylemler, adlar)
            if karar == "durdur":
                return "\n\n".join(parcalar), "interrupted"
            if karar == "reject":
                return "\n\n".join(parcalar + [f"(agy'nin istediği izin reddedildi: {adlar}; iş o noktada durdu)"]), "succeeded"
            yeni = [f"{e}(*)" for e in eylemler if e in AGY_VERILEBILIR]
            ek_izin = sorted(set(ek_izin + yeni))
            if karar == "always":
                m = self.depo.meta(self.sid)
                cli = dict(m.get("_cli") or {})
                cli["izinli"] = sorted(set((cli.get("izinli") or []) + yeni))
                self.depo.meta_guncelle(self.sid, _cli=cli)
                meta = self.depo.meta(self.sid)
            metin = IZIN_ONEKI + "Kullanıcı istediğin izni verdi. Kaldığın yerden devam et."
        return "\n\n".join(parcalar + ["(izin sınırı aşıldı: bu turda 20 izin soruldu)"]), "failed"

    def _izin_bekle(self, eylemler: list[str], adlar: str) -> str:
        iid = _kimlik("izn_")
        d = self.depo.dizin(self.sid)
        _json_yaz(d / "izin" / f"{iid}.json", {
            "id": iid, "sessionID": self.sid, "action": f"agy {adlar}", "patterns": [f"{e}(*)" for e in eylemler],
            "message": "agy başsız kipte bu eylem türü için onay istedi (hedefi bildirmiyor). Onaylarsanız konuşma "
                       "bu eylem türüne izinle kaldığı yerden sürer; yıkıcı komutlar (rm, sudo, git push …) ve "
                       "--sandbox sınırı yine geçerlidir.", "time": {"created": _ms()}})
        bas = time.time()
        sinir = float(self.ayar.get("cli_izin_bekleme_sn") or IZIN_BEKLEME_SN)
        while time.time() - bas < sinir:
            if (d / "durdur").exists():
                _json_yaz(d / "yanit" / f"{iid}.json", {"decision": "reject", "time": _ms(), "neden": "durduruldu"})
                return "durdur"
            y = _json_oku(d / "yanit" / f"{iid}.json")
            if isinstance(y, dict) and y.get("decision") in ("once", "always", "reject"):
                return y["decision"]
            self.uyu(2)
        _json_yaz(d / "yanit" / f"{iid}.json", {"decision": "reject", "time": _ms(), "neden": "zaman aşımı"})
        return "reject"


def ana(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) == 2 and argv[0] == "isci":
        return isci(_guvenli_sid(argv[1]))
    print("kullanım: python -m yonlendirici.cli_oturum isci <oturum>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(ana())
