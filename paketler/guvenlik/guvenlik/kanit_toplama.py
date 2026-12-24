"""Kanıt toplama: bulunan bir hedefin gerçekten erişilebilir olduğunu dosyayla kanıtlar.

Hedef başına: açık web/RTSP portlarında anonim kamera karesi (`kanit_kamera`), VNC'de ekran görüntüsü, FTP/SMB'de
dosya listesi/örnek, açık HTTP sayfasında sayfa içeriği (`kanit_cihaz`); USB Android cihazda yama + ekran görüntüsü
ve şüpheli kurulu APK envanteri/sha256. Bütün ağ çağrıları modüllerin içinde `bekci` kapısından geçer; burada
doğrudan bağlantı kurulmaz. Kanıt kayıtları `kanit.kaydet` ile depolanır; hata kanıt toplamayı durdurmaz.
"""

from . import ag, kanit, kanit_kamera

WEB_PORTLARI = ag.WEB_PORTLARI
KANIT_PORTLARI = (21, 80, 443, 445, 554, 5900, 8000, 8080, 8443, 8554)  # guvenlik kanit topla: açık port yoksa yokladığı


def kaydet_payload(payloads, bulgu_id: str | None = None, kosu: str | None = None) -> list[dict]:
    """Modüllerin döndürdüğü kanıt-yüklerini depoya yazar; bozuk yükle kanıt toplama durmaz."""
    kayitlar = []
    for p in payloads or []:
        if not isinstance(p, dict):
            continue
        try:
            kayitlar.append(kanit.kaydet(
                p.get("tur") or "kanit", p.get("hedef") or "", p.get("aciklama") or "",
                p.get("dosyalar") or [], bulgu_id=bulgu_id, ozet=p.get("ozet") or "", arac=p.get("arac") or "",
                kosu=kosu))
        except kanit.KanitHata:
            continue
    return kayitlar


def cihaz_kanit_payloadlari(ip: str, portlar, seviye: str = "kesif", zaman_asimi: float = 3.0) -> list[dict]:
    """Bir cihazın açık portlarından toplanabilecek kanıt yükleri (kamera, VNC, FTP, SMB, HTTP sayfası)."""
    from . import kanit_cihaz
    portlar = sorted({int(p) for p in (portlar or [])})
    payloads: list[dict] = []
    kamera_portlari = [p for p in portlar if p in WEB_PORTLARI or p in (554, 8554)]
    if kamera_portlari:
        try:
            payloads += kanit_kamera.kamera_kanitlari(ip, kamera_portlari, zaman_asimi=zaman_asimi)
        except Exception:
            pass
    for p in portlar:
        try:
            if 5900 <= p <= 5910:
                payloads += kanit_cihaz.vnc_kaniti(ip, p, seviye, zaman_asimi)
            elif p == 21:
                payloads += kanit_cihaz.ftp_anon_kaniti(ip, p, seviye, zaman_asimi)
            elif p == 445:
                payloads += kanit_cihaz.smb_anon_kaniti(ip, p, seviye)
            elif p in WEB_PORTLARI:
                url = f"{WEB_PORTLARI[p]}://{ip}:{p}/"
                payloads += kanit_cihaz.http_acik_kaniti(url, seviye, zaman_asimi)
        except Exception:
            continue
    return payloads


def cihaz_kanitlari(ip: str, portlar, seviye: str = "kesif", bulgu_id: str | None = None,
                    zaman_asimi: float = 3.0, kosu: str | None = None) -> list[dict]:
    """Bir cihaz için kanıt toplar ve kaydeder; dönen liste kanıt kayıtlarıdır."""
    try:
        yukler = cihaz_kanit_payloadlari(ip, portlar, seviye, zaman_asimi)
    except Exception:
        yukler = []
    return kaydet_payload(yukler, bulgu_id, kosu)


def usb_kanitlari(serial: str, adb_fn=None, kosu: str | None = None) -> list[dict]:
    """USB Android cihaz için yama/ekran görüntüsü ve şüpheli APK kanıtlarını toplar."""
    from . import kanit_cihaz
    payloads: list[dict] = []
    try:
        payloads += kanit_cihaz.telefon_yama_kaniti(serial, adb_fn=adb_fn)
    except Exception:
        pass
    try:
        payloads += kanit_cihaz.kurulu_apk_kaniti(serial, adb_fn=adb_fn)
    except Exception:
        pass
    return kaydet_payload(payloads, kosu=kosu)


def ev_kanitlari(tara_bilgi: dict, seviye: str = "kesif", zaman_asimi: float = 2.5,
                 kosu: str | None = None) -> list[dict]:
    """Ev ağı taramasının açık port haritasından bütün cihazların kanıtlarını toplar."""
    acik = ((tara_bilgi or {}).get("ek") or {}).get("acik_port") or {}
    kayitlar: list[dict] = []
    for ip, portlar in acik.items():
        kayitlar += cihaz_kanitlari(str(ip), portlar, seviye, None, zaman_asimi, kosu)
    return kayitlar
