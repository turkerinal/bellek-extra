"""İki cihazda tek dinleyici: hangi botun Telegram'ı dinleyeceğine Telegram'daki iki küçük kayıtla karar verilir.

Kayıtlar botun görünmeyen iki komut listesidir (grup yöneticisi kapsamı + kullanılmayan dil kodu); bot özel sohbette
çalıştığı için hiçbir menüde çıkmaz. Her cihaz YALNIZ kendi kaydını yazar, ötekininkini okur. Hakem Telegram olduğu
için ağdan kopan bot kaydını yenileyemez, dolayısıyla dinlemeyi de bırakmak zorunda kalır.

  ana   : dinlerken kaydını GOZ_SN'de bir yeniler. FENCE_SN yenileyemezse kendini durdurur; dönüşte önce "istiyor"
          yazar, yedek bırakana (ya da OLU_SN boyunca susana) kadar dinlemez.
  yedek : ananın kaydı OLU_SN değişmezse "etkin" yazar, ana kaydını YENİDEN okur; değişmediyse dinler.
          Ana kaydı değiştiği anda bırakır.

İki taraf da önce yazıp sonra okur; aynı anda davranırlarsa en az biri ötekini görür. Cihaz saatleri karşılaştırılmaz:
herkes yalnız kendi (uykuda da ilerleyen) saatiyle "bu kayıt ne zamandır değişmedi" diye ölçer. FENCE_SN + istek süresi
< OLU_SN olmalıdır.

Her güncelleme işlenmeden önce kimliği kayda yazılır (`sahiplen`). Devralan bot, ötekinin başladığı güncellemeyi bir
daha çalıştırmaz.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from dataclasses import dataclass

from .telegram import TelegramHata

GOZ_SN = 25.0
FENCE_SN = 60.0
OLU_SN = 180.0
KAPALI_SN = 45.0  # ana düzgün kapandıysa bekleme kısalır; servis yeniden başlatması devir sayılmasın diye sıfır değil
YERLESME_SN = 2.0
ISTEK_SN = 15.0
CEKILME_SN = 600.0
CAKISMA_SINIRI = 3
GUNCELLEME_PENCERESI = 100  # getUpdates bir seferde en çok 100 güncelleme verir; kimlik sırası sıfırlanırsa eski kayıt geçersiz

_DIL = {"ana": "kw", "yedek": "gv"}
_KAPSAM = {"type": "all_chat_administrators"}
_KAYIT = re.compile(r"v1 (etkin|istiyor|kapali|bekliyor) ([0-9a-f]{8}) (\d+)")


def _saat() -> float:
    try:
        return time.clock_gettime(time.CLOCK_BOOTTIME)  # uykuda da ilerler
    except (AttributeError, OSError):
        return time.monotonic()


@dataclass(frozen=True)
class Kayit:
    hal: str
    damga: str
    bas: int


class Nobet:
    def __init__(self, tg, rol: str, saat=_saat, uyku=time.sleep):
        if rol not in _DIL:
            raise ValueError(f"iki_cihaz.rol 'ana' ya da 'yedek' olmalı: {rol!r}")
        self.tg, self.rol, self.saat, self.uyku = tg, rol, saat, uyku
        self.es_rol = "yedek" if rol == "ana" else "ana"
        self.kilit = threading.RLock()
        self.etkin = False
        self.birak_istendi = False
        self.yeni_devir = False      # etkinleşme ana döngüde henüz karşılanmadı
        self.es_etkindi = False      # ötekinden devralındı (yalnız yeniden başlama değil)
        self.devir_bas = 0           # ötekinin başladığı son güncelleme
        self.bas = 0
        self._bas_okundu = False
        self._es_etkin_goruldu = False
        self._hal: str | None = None
        self._yaz_t = float("-inf")
        self._es: Kayit | None = None
        self._es_t = 0.0
        self._oku_t = float("-inf")
        self._engel = float("-inf")
        self._cakisma = 0

    # ---------------------------------------------------------------- kayıtlar
    def _yaz(self, hal: str) -> None:
        if not self._bas_okundu:  # yeniden başlayan bot kendi izini silerse öteki, işlenmiş güncellemeyi yineler
            onceki = self._kayit_al(self.rol)
            self.bas, self._bas_okundu = self.bas or (onceki.bas if onceki else 0), True
        t = self.saat()  # isteğin BAŞLANGICI: yazının geç uygulanması süreyi uzatmaz
        self.tg.cagir("setMyCommands", zaman_asimi=ISTEK_SN, scope=_KAPSAM, language_code=_DIL[self.rol],
                      commands=[{"command": "n", "description": f"v1 {hal} {secrets.token_hex(4)} {self.bas}"}])
        self._yaz_t, self._hal = t, hal

    def _kayit_al(self, rol: str) -> Kayit | None:
        v = self.tg.cagir("getMyCommands", zaman_asimi=ISTEK_SN, scope=_KAPSAM, language_code=_DIL[rol])
        aciklama = v[0].get("description") if isinstance(v, list) and v and isinstance(v[0], dict) else None
        m = _KAYIT.fullmatch(aciklama) if isinstance(aciklama, str) else None
        return Kayit(m[1], m[2], int(m[3])) if m else None

    def _oku(self) -> Kayit | None:
        yeni = self._kayit_al(self.es_rol)
        simdi = self.saat()
        # Okumaya ara verildiyse (kendi ağımız koptu ya da uyuduk) sessizlik ötekinin değil bizimdir: baştan say.
        if yeni != self._es or simdi - self._oku_t > 3 * GOZ_SN:
            self._es_t = simdi
        self._es, self._oku_t = yeni, simdi
        self._es_etkin_goruldu |= bool(yeni and yeni.hal == "etkin")
        return yeni

    def _es_suskun(self, sinir: float) -> bool:
        return self.saat() - self._es_t >= sinir

    # ---------------------------------------------------------------- rol
    def adim(self) -> None:
        """Nabız iş parçacığının tek adımı. Telegram hatası yukarı çıkar; hata hiçbir zaman etkin yapmaz."""
        with self.kilit:
            self._ana_adim() if self.rol == "ana" else self._yedek_adim()

    def _ana_adim(self) -> None:
        if self.etkin and self.saat() - self._yaz_t <= FENCE_SN:
            self._yaz("etkin")
            return
        self.etkin = False
        self._oku()  # yedek "istiyor"u görüp hemen bırakabilir; devrede olduğunu bırakmadan önce öğren
        self._yaz("istiyor")
        self.uyku(YERLESME_SN)
        es = self._oku()
        if es and es.hal == "etkin" and not self._es_suskun(OLU_SN):
            return
        self._yaz("etkin")
        self._etkinles(es)

    def _yedek_adim(self) -> None:
        onceki = self._es
        es = self._oku()
        if self.etkin:
            if es != onceki:
                self.birak_istendi = True
            self._yaz("etkin")  # ana döngü elindeki işi bitirip bırakana dek ana beklesin
            return
        # Kayıt hiç yoksa ana cihaz bu özelliği kullanmıyordur (eski sürüm): devralma çift bot demektir.
        canli = es is None or not self._es_suskun(KAPALI_SN if es.hal == "kapali" else OLU_SN)
        if canli or self.saat() < self._engel:
            if self._hal != "bekliyor":
                self._yaz("bekliyor")
            return
        self._yaz("etkin")
        self.uyku(YERLESME_SN)
        if self._oku() != es:
            self._yaz("bekliyor")
            return
        self._etkinles(es)

    def _etkinles(self, es: Kayit | None) -> None:
        self.es_etkindi = self.rol == "yedek" or self._es_etkin_goruldu
        self._es_etkin_goruldu = False
        self.devir_bas = es.bas if es else 0
        self.birak_istendi, self.yeni_devir, self.etkin, self._cakisma = False, True, True, 0

    # ---------------------------------------------------------------- ana döngü
    def sahiplen(self, uid: int) -> bool:
        """Güncelleme işlenmeden hemen önce: nöbet hâlâ bizdeyse kimliği kayda yazar. False: işleme."""
        with self.kilit:
            eski = self.bas
            try:
                if not self.etkin or self.birak_istendi:
                    return False
                if self.saat() - self._yaz_t > FENCE_SN:
                    self.etkin = False
                    return False
                if self.rol == "yedek" and self._ana_degisti():
                    return False
                self.bas = uid
                self._yaz("etkin")
                if self.rol == "yedek" and self._ana_degisti():
                    self.bas = eski
                    return False
                if self.saat() - self._yaz_t > FENCE_SN:
                    self.bas, self.etkin = eski, False
                    return False
                return True
            except TelegramHata:
                self.bas = eski
                return False

    def _ana_degisti(self) -> bool:
        onceki = self._es
        if self._oku() != onceki:
            self.birak_istendi = True
        return self.birak_istendi

    def devir_durumu(self, uid: int) -> str | None:
        """Öteki bot bu güncellemeye başlamış mıydı? "yarim": son başladığı (bitip bitmediği bilinmez), "bitti"."""
        fark = self.devir_bas - uid
        if not 0 <= fark < GUNCELLEME_PENCERESI:
            return None
        return "yarim" if fark == 0 else "bitti"

    def cakisma(self) -> bool:
        """getUpdates 409 (başka dinleyici var). Yedek üst üste CAKISMA_SINIRI kez görürse çekilir → True."""
        self._cakisma += 1
        if self.rol != "yedek" or self._cakisma < CAKISMA_SINIRI:
            return False
        self._engel = self.saat() + CEKILME_SN
        self.birak()
        return True

    def cakisma_yok(self) -> None:
        self._cakisma = 0

    def birak(self, kapanis: bool = False) -> None:
        """Ana döngü elindeki güncellemeyi bitirdikten SONRA çağırır."""
        with self.kilit:
            etkindi = self.etkin
            self.etkin = self.birak_istendi = self.yeni_devir = False
            if etkindi:
                self._hal = None  # yazı düşerse sonraki adım yeniden dener
                self._yaz("kapali" if kapanis and self.rol == "ana" else "bekliyor")
