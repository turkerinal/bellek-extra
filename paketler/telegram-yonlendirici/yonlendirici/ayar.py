"""Ayar ve durum dosyaları.

Ayar  : ~/.config/telegram-yonlendirici/ayar.json (kullanıcı düzenler; eksik alan varsayılandan gelir)
Token : ~/.config/telegram-yonlendirici/token      (0600; yalnız bu dosyadan okunur, hiçbir yere yazılmaz)
Durum : ~/.local/state/telegram-yonlendirici/durum.json (bot yazar: eşleşen sohbet, aktif oturum, mesaj eşlemesi)
"""

from __future__ import annotations

import copy
import json
import os
import re
import sys
import threading
import time
from pathlib import Path


def _xdg(var: str, yedek: str) -> Path:
    return Path(os.environ.get(var) or Path.home() / yedek)


AYAR_DIZINI = Path(os.environ.get("YONLENDIRICI_AYAR_DIZINI") or _xdg("XDG_CONFIG_HOME", ".config") / "telegram-yonlendirici")
DURUM_DIZINI = Path(os.environ.get("YONLENDIRICI_DURUM_DIZINI") or _xdg("XDG_STATE_HOME", ".local/state") / "telegram-yonlendirici")

VARSAYILAN: dict = {
    # Aday oturumların arandığı dizinler (OpenChamber projeleri). Yeni oturum ilk dizinde açılır. Kurulumda
    # ayar.json'a yazılır (bellek kullanıcısı için vault dizini); boşsa bot başlamaz.
    "dizinler": [],
    # Yeni oturumun modeli/ajanı; ör. {"providerID": "claude-agent", "id": "sonnet"}. None: OpenCode varsayılanı.
    "yeni_model": None,
    "yeni_ajan": "build",
    # "Taze" sayılan açık oturumun son etkinlik sınırı (saat) ve en çok aday sayısı.
    "taze_saat": 72,
    "max_aday": 8,
    # Karar modelinin seçtiği hedefin olasılığı bu eşiğin altındaysa: "sor" (düğmeler) ya da "gonder" (en olasıya).
    "esik": 0.6,
    "belirsizde": "sor",
    # Karar modelleri sırayla denenir; biri hata verirse sonrakine geçilir. Evren adımında "hesaplar" yoksa
    # OpenCode ayarındaki EvrenLLM sağlayıcıları (adresi evren-llmapi içeren) sırayla kullanılır.
    "karar_zinciri": [
        {"tur": "evren", "model": "clef"},
        {"tur": "opencode", "providerID": "opencode-go", "id": "gpt-6-luna-decision"},
    ],
    "evren_base": "https://evren-llmapi.ssyz.org.tr/v1",
    # Kullanıcının aday dışı bıraktığı oturumlar (/gizle). Zamanlanmış işlerin hedefleri kendiliğinden dışarıda.
    "gizli_oturumlar": [],
    # Bir yanıt için en uzun bekleme (sn); sonra "hâlâ çalışıyor" bildirimi verilir ve izleme sürer.
    "bekleme_uyari_sn": 900,
    "izleme_azami_sn": 6 * 3600,
    # Oturuma giden her mesajın sonuna eklenen not: yanıt telefonda okunacak. Boş dize notu kapatır.
    "telegram_notu": "\n\n[Telegram'dan geldi: yanıt telefonda okunacak. Kısa ve özet yaz; Markdown, tablo ve "
                     "UI bloğu kullanma; bölümleri boş satırla ayır. Kullanıcının çalıştırması gereken bir komut "
                     "varsa onu yanıtın en sonunda tek bir ```bash bloğunda ver: Telegram'da Çalıştır düğmesi çıkar, "
                     "çıktı sana döner.]",
    # Telegram'daki Çalıştır düğmesiyle çalışan komutun süre sınırı (sn).
    "komut_azami_sn": 300,
    # /kota'da gösterilen kaynaklar ve sırası; kimliği olmayan kaynak sessizce atlanır.
    "kota_kaynaklari": ["claude", "opencode-go", "evren", "agy"],
}


def ayar_yukle() -> dict:
    ayar = copy.deepcopy(VARSAYILAN)
    p = AYAR_DIZINI / "ayar.json"
    if p.is_file():
        kullanici = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(kullanici, dict):
            raise ValueError(f"{p} bir JSON nesnesi olmalı")
        ayar.update(kullanici)
    return ayar


def ayar_dogrula(ayar: dict) -> None:
    if not ayar.get("dizinler"):
        raise SystemExit(f"{AYAR_DIZINI / 'ayar.json'}: \"dizinler\" boş. Oturumların açılacağı proje dizinini yazın, "
                         'ör. {"dizinler": ["/yol/proje"]}')


def ayar_kaydet(ayar: dict) -> None:
    AYAR_DIZINI.mkdir(parents=True, exist_ok=True)
    _atomik_yaz(AYAR_DIZINI / "ayar.json", json.dumps(ayar, ensure_ascii=False, indent=2) + "\n")


def token_oku() -> str:
    p = AYAR_DIZINI / "token"
    if not p.is_file():
        raise FileNotFoundError(f"Telegram bot token dosyası yok: {p}")
    if p.stat().st_mode & 0o077:
        raise PermissionError(f"{p} izinleri 0600 olmalı (chmod 600)")
    t = p.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{8,}", t):  # ileti token'ı içermez (günlüğe düşer)
        raise ValueError(f"{p}: token biçimi geçersiz (beklenen: 123456789:AA..., boşluksuz tek satır)")
    return t


def _atomik_yaz(p: Path, metin: str, mod: int = 0o600) -> None:
    gecici = p.with_suffix(p.suffix + ".tmp")
    fd = os.open(gecici, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mod)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(metin)
        f.flush()
        os.fsync(f.fileno())
    os.replace(gecici, p)


class Durum:
    """İş parçacığı güvenli, diske atomik yazılan küçük durum deposu."""

    ESLEME_SINIRI = 3000

    def __init__(self, yol: Path | None = None):
        self.yol = yol or DURUM_DIZINI / "durum.json"
        self.kilit = threading.RLock()
        self.v: dict = {"chat_id": None, "offset": 0, "aktif": None, "kilitli": False,
                        "mesaj_oturum": {}, "bekleyen": {}, "sayac": 0}
        if self.yol.is_file():
            try:
                veri = json.loads(self.yol.read_text(encoding="utf-8"))
                if not isinstance(veri, dict):
                    raise ValueError("nesne değil")
                self.v.update(veri)
            except (ValueError, UnicodeDecodeError) as e:
                # Bozuk dosya servisi kalıcı olarak düşürmesin: kenara al, boş durumla başla (eşleşme yeniden gerekir).
                yedek = self.yol.with_name(f"{self.yol.name}.bozuk-{time.strftime('%Y%m%d-%H%M%S')}")
                os.replace(self.yol, yedek)
                print(f"durum dosyası bozuk ({type(e).__name__}); {yedek} olarak ayrıldı, boş durumla başlanıyor",
                      file=sys.stderr, flush=True)

    def kaydet(self) -> None:
        with self.kilit:
            self.yol.parent.mkdir(parents=True, exist_ok=True)
            m = self.v["mesaj_oturum"]
            if len(m) > self.ESLEME_SINIRI:  # en eski eşlemeleri at (anahtar = Telegram mesaj kimliği, artan)
                for k in sorted(m, key=int)[: len(m) - self.ESLEME_SINIRI]:
                    del m[k]
            _atomik_yaz(self.yol, json.dumps(self.v, ensure_ascii=False))

    def esle(self, mesaj_idleri, oturum: str) -> None:
        with self.kilit:
            for i in mesaj_idleri:
                self.v["mesaj_oturum"][str(i)] = oturum
            self.kaydet()

    def yeni_kimlik(self) -> str:
        with self.kilit:
            self.v["sayac"] += 1
            return str(self.v["sayac"])
