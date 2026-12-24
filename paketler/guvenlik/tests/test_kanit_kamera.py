"""Kamera kare kanıtı: imza/MJPEG ayrıştırma, sahte HTTP yanıtları, sahte ffmpeg ve RTSP soketi."""

import unittest
from unittest import mock

from yardim import Temel

from guvenlik import kanit_kamera

JPEG = b"\xff\xd8\xff\xe0" + b"kamera-kare-verisi" + b"\xff\xd9"
JPEG2 = b"\xff\xd8\xff\xe0" + b"ikinci-kare" + b"\xff\xd9"
PNG = b"\x89PNG\r\n\x1a\n" + b"png-govdesi"


class Imzalar(Temel):
    def test_jpeg(self):
        self.assertTrue(kanit_kamera.jpeg_mi(JPEG))
        self.assertFalse(kanit_kamera.jpeg_mi(b"<html>yok</html>"))
        self.assertFalse(kanit_kamera.jpeg_mi(b"\xff\xd8eksik"))
        self.assertFalse(kanit_kamera.jpeg_mi(b""))

    def test_png(self):
        self.assertTrue(kanit_kamera.png_mi(PNG))
        self.assertFalse(kanit_kamera.png_mi(b"<html></html>"))

    def test_mjpeg_tek(self):
        self.assertEqual(kanit_kamera.mjpeg_kare(JPEG), JPEG)

    def test_mjpeg_cok_parcali_ilk_kare(self):
        akis = (
            b"--ipcamera\r\nContent-Type: image/jpeg\r\n\r\n" + JPEG + b"\r\n"
            b"--ipcamera\r\nContent-Type: image/jpeg\r\n\r\n" + JPEG2 + b"\r\n--ipcamera--\r\n"
        )
        self.assertEqual(kanit_kamera.mjpeg_kare(akis), JPEG)

    def test_mjpeg_bozuk_none(self):
        self.assertIsNone(kanit_kamera.mjpeg_kare(b"<html>hata</html>"))
        self.assertIsNone(kanit_kamera.mjpeg_kare(b""))
        self.assertIsNone(kanit_kamera.mjpeg_kare(b"\xff\xd8kesik"))


class HttpKaniti(Temel):
    def _yanit(self, url, *a, **k):
        if url.endswith("/image/jpeg.cgi"):
            return {"durum": 200, "basliklar": [("content-type", "image/jpeg")], "govde": JPEG}
        return {"durum": 404, "basliklar": [], "govde": b"yok"}

    def test_snapshot_yolu_kanit_yuku(self):
        with mock.patch.object(kanit_kamera.bekci, "http_istek", side_effect=self._yanit) as istek:
            sonuc = kanit_kamera.http_kamera_kaniti("192.168.1.20", 80)
        self.assertEqual(len(sonuc), 1)
        k = sonuc[0]
        self.assertEqual(k["tur"], "kamera-kare")
        self.assertEqual(k["hedef"], "192.168.1.20:80")
        self.assertEqual(k["arac"], "yerlesik")
        self.assertTrue(k["aciklama"])
        dosyalar = k["dosyalar"]
        self.assertEqual(dosyalar[0][0], "kamera-192.168.1.20-80.jpg")
        self.assertEqual(dosyalar[0][1], JPEG)
        self.assertEqual(dosyalar[0][2], "image/jpeg")
        # İlk başarılı yol /image/jpeg.cgi (2. yol): ondan önceki 1 istek yapıldı, sonrasına devam edilmedi.
        self.assertEqual(istek.call_count, 2)
        self.assertEqual(istek.call_args.args[0], "http://192.168.1.20:80/image/jpeg.cgi")
        self.assertEqual(istek.call_args.args[1], "kesif")
        self.assertEqual(istek.call_args.kwargs.get("zaman"), 5.0)
        self.assertEqual(istek.call_args.kwargs.get("azami_govde"), 2_500_000)

    def test_ilk_yolda_durur(self):
        with mock.patch.object(kanit_kamera.bekci, "http_istek",
                               return_value={"durum": 200, "basliklar": [("content-type", "image/jpeg")],
                                             "govde": JPEG}) as istek:
            sonuc = kanit_kamera.http_kamera_kaniti("192.168.1.20", 8080)
        self.assertEqual(len(sonuc), 1)
        self.assertEqual(istek.call_count, 1)
        self.assertEqual(istek.call_args.args[0], "http://192.168.1.20:8080/snapshot.jpg")

    def test_html_200_kabul_edilmez(self):
        with mock.patch.object(kanit_kamera.bekci, "http_istek",
                               return_value={"durum": 200, "basliklar": [("content-type", "text/html")],
                                             "govde": b"<html>kamera yok</html>"}) as istek:
            self.assertEqual(kanit_kamera.http_kamera_kaniti("192.168.1.20", 80), [])
        self.assertEqual(istek.call_count, len(kanit_kamera.HTTP_YOLLAR))

    def test_image_basligi_ama_json_govde_kabul_edilmez(self):
        with mock.patch.object(kanit_kamera.bekci, "http_istek",
                               return_value={"durum": 200, "basliklar": [("content-type", "image/jpeg")],
                                             "govde": b'{"hata": true}'}):
            self.assertEqual(kanit_kamera.http_kamera_kaniti("192.168.1.20", 80), [])

    def test_tum_yollar_404(self):
        with mock.patch.object(kanit_kamera.bekci, "http_istek",
                               return_value={"durum": 404, "basliklar": [], "govde": b"yok"}) as istek:
            self.assertEqual(kanit_kamera.http_kamera_kaniti("192.168.1.20", 80), [])
        self.assertEqual(istek.call_count, len(kanit_kamera.HTTP_YOLLAR))

    def test_https_ve_png(self):
        with mock.patch.object(kanit_kamera.bekci, "http_istek",
                               return_value={"durum": 200, "basliklar": [], "govde": PNG}) as istek:
            sonuc = kanit_kamera.http_kamera_kaniti("192.168.1.20", 443, sema="https")
        self.assertEqual(len(sonuc), 1)
        self.assertTrue(istek.call_args.args[0].startswith("https://192.168.1.20:443/"))
        self.assertEqual(sonuc[0]["dosyalar"][0][1], PNG)
        self.assertEqual(sonuc[0]["dosyalar"][0][2], "image/png")

    def test_mjpeg_akisinden_ilk_kare(self):
        akis = b"--sinir\r\nContent-Type: image/jpeg\r\n\r\n" + JPEG + b"\r\n--sinir\r\n\r\n" + JPEG2
        with mock.patch.object(kanit_kamera.bekci, "http_istek",
                               return_value={"durum": 200, "basliklar": [("content-type", "multipart/x-mixed-replace")],
                                             "govde": akis}):
            sonuc = kanit_kamera.http_kamera_kaniti("192.168.1.20", 80)
        self.assertEqual(sonuc[0]["dosyalar"][0][1], JPEG)

    def test_ag_hatasi_yutulur(self):
        with mock.patch.object(kanit_kamera.bekci, "http_istek", side_effect=TimeoutError("yok")):
            self.assertEqual(kanit_kamera.http_kamera_kaniti("192.168.1.20", 80, zaman_asimi=0.1), [])


class FakeSoket:
    def __init__(self, yanit: bytes):
        self.yanit = yanit
        self.gonderilen = b""
        self._gonderildi = False
        self._okundu = False
        self.kapandi = False

    def settimeout(self, zaman):
        pass

    def sendall(self, veri):
        self.gonderilen += veri
        self._gonderildi = True

    def recv(self, n):
        if not self._gonderildi or self._okundu:
            return b""
        self._okundu = True
        return self.yanit

    def close(self):
        self.kapandi = True


class RtspKaniti(Temel):
    def _ffmpeg(self):
        return str(self.betik(
            "ffmpeg",
            "import sys\nsys.stdout.buffer.write(b'\\xff\\xd8\\xff\\xe0rtsp-kare\\xff\\xd9')\n",
        ))

    def test_200_ve_ffmpeg_karesi(self):
        soket = FakeSoket(b"RTSP/1.0 200 OK\r\nCSeq: 1\r\nContent-Type: application/sdp\r\n\r\n")
        with mock.patch.object(kanit_kamera.bekci, "baglan", return_value=soket) as baglan:
            sonuc = kanit_kamera.rtsp_kamera_kaniti("127.0.0.1", 554, ffmpeg=self._ffmpeg())
        self.assertEqual(len(sonuc), 1)
        k = sonuc[0]
        self.assertEqual(k["tur"], "kamera-kare")
        self.assertEqual(k["hedef"], "127.0.0.1:554")
        self.assertEqual(k["arac"], "ffmpeg")
        self.assertEqual(k["dosyalar"][0][0], "kamera-127.0.0.1-554.jpg")
        self.assertEqual(k["dosyalar"][0][2], "image/jpeg")
        self.assertTrue(k["dosyalar"][0][1].startswith(b"\xff\xd8"))
        self.assertTrue(k["dosyalar"][0][1].endswith(b"\xff\xd9"))
        self.assertEqual(baglan.call_args.args[0], "127.0.0.1")
        self.assertEqual(baglan.call_args.args[1], 554)
        self.assertEqual(baglan.call_args.args[2], "kesif")
        self.assertIn(b"DESCRIBE rtsp://127.0.0.1:554/ RTSP/1.0", soket.gonderilen)
        self.assertIn(b"CSeq: 1", soket.gonderilen)
        self.assertTrue(soket.kapandi)

    def test_401_kimlik_istiyor_kanit_yok(self):
        soket = FakeSoket(b"RTSP/1.0 401 Unauthorized\r\nCSeq: 1\r\nWWW-Authenticate: Basic\r\n\r\n")
        ffmpeg = self._ffmpeg()
        with mock.patch.object(kanit_kamera.bekci, "baglan", return_value=soket), \
                mock.patch.object(kanit_kamera.araclar, "calistir") as calistir:
            sonuc = kanit_kamera.rtsp_kamera_kaniti("127.0.0.1", 554, ffmpeg=ffmpeg)
        self.assertEqual(sonuc, [])
        calistir.assert_not_called()

    def test_ffmpeg_yoksa_denemez(self):
        with mock.patch.object(kanit_kamera.araclar, "bul", return_value=None), \
                mock.patch.object(kanit_kamera.bekci, "baglan") as baglan, \
                mock.patch.object(kanit_kamera.araclar, "calistir") as calistir:
            self.assertEqual(kanit_kamera.rtsp_kamera_kaniti("127.0.0.1", 554), [])
        baglan.assert_not_called()
        calistir.assert_not_called()

    def test_baglanma_hatasi_yutulur(self):
        with mock.patch.object(kanit_kamera.bekci, "baglan", side_effect=OSError("kapalı")):
            self.assertEqual(kanit_kamera.rtsp_kamera_kaniti("127.0.0.1", 554, ffmpeg=self._ffmpeg()), [])


class KameraKanitlari(Temel):
    def test_sozluk_girisi_http_https_rtsp(self):
        cagrilar = []

        def sahte_http(ip, port, sema="http", zaman_asimi=5.0):
            cagrilar.append(("http", port, sema))
            return [{"tur": "kamera-kare", "hedef": f"{ip}:{port}", "sema": sema}]

        def sahte_rtsp(ip, port, zaman_asimi=5.0, ffmpeg=None):
            cagrilar.append(("rtsp", port, ffmpeg))
            return [{"tur": "kamera-kare", "hedef": f"{ip}:{port}", "sema": "rtsp"}]

        with mock.patch.object(kanit_kamera, "http_kamera_kaniti", side_effect=sahte_http), \
                mock.patch.object(kanit_kamera, "rtsp_kamera_kaniti", side_effect=sahte_rtsp):
            sonuc = kanit_kamera.kamera_kanitlari("192.168.1.30", {80: "http", 443: "https", 554: "rtsp"},
                                                  ffmpeg="/sahte/ffmpeg")
        self.assertEqual(len(sonuc), 3)
        self.assertEqual(cagrilar, [("http", 80, "http"), ("http", 443, "https"), ("rtsp", 554, "/sahte/ffmpeg")])

    def test_liste_girisi_ve_hata_yutma(self):
        def sahte_http(ip, port, sema="http", zaman_asimi=5.0):
            if port == 8080:
                raise RuntimeError("beklenmeyen")
            return [{"tur": "kamera-kare", "hedef": f"{ip}:{port}"}]

        with mock.patch.object(kanit_kamera.araclar, "bul", return_value=None), \
                mock.patch.object(kanit_kamera, "http_kamera_kaniti", side_effect=sahte_http):
            sonuc = kanit_kamera.kamera_kanitlari("192.168.1.30", [8080, 8000, 554])
        self.assertEqual([k["hedef"] for k in sonuc], ["192.168.1.30:8000"])

    def test_ffmpeg_bulunmazsa_rtsp_atlanir(self):
        with mock.patch.object(kanit_kamera.araclar, "bul", return_value=None), \
                mock.patch.object(kanit_kamera.bekci, "baglan") as baglan, \
                mock.patch.object(kanit_kamera.araclar, "calistir") as calistir:
            sonuc = kanit_kamera.kamera_kanitlari("192.168.1.30", {554: "rtsp"})
        self.assertEqual(sonuc, [])
        baglan.assert_not_called()
        calistir.assert_not_called()

    def test_http_hatasi_bos_liste(self):
        with mock.patch.object(kanit_kamera.bekci, "http_istek", side_effect=RuntimeError("bozuk")):
            self.assertEqual(kanit_kamera.kamera_kanitlari("192.168.1.30", {80: "http"}), [])


if __name__ == "__main__":
    unittest.main()
