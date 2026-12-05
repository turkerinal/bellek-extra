"""OpenCode arka plan servisine `opencode api` üzerinden erişim (servis keşfi ve kimlik doğrulamayı CLI yapar)."""

from __future__ import annotations

import json
import re
import subprocess
import urllib.parse


class OpenCodeHata(Exception):
    def __init__(self, mesaj: str, etiket: str = ""):
        super().__init__(mesaj)
        self.etiket = etiket


def _ilk_json(metin: str):
    metin = metin.strip()
    if not metin:
        return None
    return json.JSONDecoder().raw_decode(metin)[0]


def _maskele(metin: str) -> str:
    """Hata iletisi Telegram'a gider: adresteki kullanıcı:parola bilgisini gizler."""
    return re.sub(r"(\w+://)[^/\s@]+@", r"\1***@", metin)


class OpenCode:
    def __init__(self, calistir=None, ikili: str = "opencode"):
        self._calistir = calistir or self._alt_surec
        self._ikili = ikili

    def _alt_surec(self, arglar: list[str], zaman_asimi: float) -> tuple[int, str, str]:
        p = subprocess.run([self._ikili, "api", *arglar], capture_output=True, text=True, timeout=zaman_asimi)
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
        except OSError as e:  # ikili yok / çalıştırılamıyor (servis PATH'i)
            raise OpenCodeHata(f"{self._ikili} çalıştırılamadı ({type(e).__name__}); servis PATH'ini denetleyin") from None
        try:
            veri = _ilk_json(out)
        except ValueError:
            veri = None
        if rc != 0:
            etiket = veri.get("_tag", "") if isinstance(veri, dict) else ""
            msj = veri.get("message", "") if isinstance(veri, dict) else ""
            raise OpenCodeHata(f"{yontem} {yol.split('?')[0]}: {_maskele(msj or err.strip()[:200] or 'hata')}", etiket)
        return veri

    # --- oturumlar ---
    def oturumlar(self, dizin: str, sinir: int = 40) -> list[dict]:
        v = self.api("get", "/api/session", sorgu={"directory": dizin, "parentID": "null", "archived": "false",
                                                    "limit": str(sinir), "order": "desc"})
        return v["data"]

    def oturum(self, sid: str) -> dict:
        return self.api("get", f"/api/session/{sid}")["data"]

    def oturum_ac(self, dizin: str, model: dict | None, ajan: str | None) -> dict:
        govde = {"location": {"directory": dizin}}
        if model:
            govde["model"] = model
        if ajan:
            govde["agent"] = ajan
        return self.api("post", "/api/session", govde)["data"]

    def modeller(self, dizin: str) -> list[dict]:
        """Oturumda kullanılabilen sohbet modelleri; her birinde `variants` (efor seçenekleri) olabilir."""
        return self.api("get", "/api/model", sorgu={"location[directory]": dizin})["data"]

    def model_degistir(self, sid: str, ref: dict) -> None:
        """Oturumun modelini ve eforunu (`variant`) sonraki model çağrısından itibaren değiştirir."""
        self.api("post", f"/api/session/{sid}/model", {"model": ref})

    def baslik_ver(self, sid: str, baslik: str) -> None:
        self.api("patch", f"/api/session/{sid}", {"title": baslik})

    def gonder(self, sid: str, metin: str, mesaj_id: str | None = None) -> dict:
        govde = {"text": metin}
        if mesaj_id:
            govde["id"] = mesaj_id
        return self.api("post", f"/api/session/{sid}/prompt", govde)["data"]

    def mesajlar(self, sid: str, sinir: int = 40, tur: str | None = None, sira: str = "desc") -> list[dict]:
        """Varsayılan en yeniden eskiye; `tur` ile yalnız bir mesaj türü (user, assistant, idle…)."""
        return self.api("get", f"/api/session/{sid}/message",
                        sorgu={"limit": str(sinir), "order": sira, "type": tur})["data"]

    def mesaj_sayfasi(self, sid: str, sinir: int = 100, imlec: str | None = None) -> tuple[list[dict], str | None]:
        """En yeniden eskiye bir sayfa ve daha eski sayfanın imleci (yoksa None)."""
        sorgu = {"limit": str(sinir), "cursor": imlec} if imlec else {"limit": str(sinir), "order": "desc"}
        v = self.api("get", f"/api/session/{sid}/message", sorgu=sorgu)
        veri = v.get("data") or []
        return veri, ((v.get("cursor") or {}).get("next") if len(veri) >= sinir else None)

    def calisanlar(self) -> set[str]:
        return set((self.api("get", "/api/session/active").get("data") or {}).keys())

    def gelen_kutusu(self, sid: str) -> list[dict]:
        return self.api("get", f"/api/session/{sid}/inbox")["data"]

    def izinler(self, sid: str) -> list[dict]:
        return self.api("get", f"/api/session/{sid}/permission")["data"]

    def izin_yanitla(self, sid: str, izin_id: str, karar: str) -> None:
        self.api("post", f"/api/session/{sid}/permission/{izin_id}/reply", {"decision": karar})

    def formlar(self, sid: str) -> list[dict]:
        return self.api("get", f"/api/session/{sid}/form")["data"]

    def durdur(self, sid: str) -> None:
        self.api("post", f"/api/session/{sid}/interrupt", {})

    def karar(self, dizin: str, model: dict, girdi: str, sorular: list[dict]) -> dict:
        return self.api("post", "/api/experimental/generate/decisions",
                        {"model": model, "input": [{"type": "text", "text": girdi}], "questions": sorular},
                        sorgu={"location[directory]": dizin})["data"]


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
