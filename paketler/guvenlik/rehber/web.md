# Rehber: web uygulaması

Görev: kullanıcıya ait web uygulamasını seviyesine uygun biçimde tara, OWASP Top 10'a göre değerlendir.

## Önce

- [ ] `guvenlik kapsam liste`: URL (ya da host/IP) kapsamda mı, izinli üst seviye ne? Kayıtlı cihazın bildirilmiş servisi
      için kapsam gerekmez (`guvenlik cihaz liste`). İkisi de yoksa kullanıcıya sor.
- [ ] Mümkünse üretim yerine yerel/test ortamını tara (`http://127.0.0.1:<port>`).
- [ ] Hangi seviye?
  - `pasif` (varsayılan): yerleşik başlık, çerez, CORS ve TLS denetimi. Birkaç GET isteği atar.
  - `kesif`: + testssl.sh, nuclei (saldırgan etiketler hariç), ZAP pasif tarama (spider + pasif kurallar).
  - `aktif`: kayıtlı bilgisayar/sunucunun bildirilmiş servisinde, yalnız yetkisi verilmiş türler çalışır:
    - `web-tarama`: nikto, nuclei (yalnız `dos` hariç), gobuster (küçük liste).
    - `web-enjeksiyon`: sqlmap (yalnız URL'nin sorgusunda geçen ve `--parametre` ile verilen tek parametre, `--level 1 --risk 1`).
    - `riskli`: ZAP aktif tarama. Servis çökebilir, veri değişebilir; yetki sürelidir. Tercihen test ortamında.
- [ ] Yetki yoksa ve kullanıcı aktif test istiyorsa: `guvenlik cihaz ekle <ad> --sinif sunucu .. --servis <url>`, sonra
      `guvenlik yetki ver <cihaz> --tur <tür>`. Sahibi bir kez onaylar; geçerliyken yeniden sorma
      (`guvenlik yetki liste`).
- [ ] Yönlendirmeler kapsam dışına izlenmez; `kosu.json`'daki `yonlendirmeler` alanına bak.

## OWASP Top 10 kontrol listesi

- [ ] **A01 Erişim denetimi:** yönetim yolları (`/admin`) kimliksiz açık mı? Başka kullanıcının kaydına kimlik
      değiştirerek (IDOR) erişilebiliyor mu? Yalnız kendi test hesaplarınla dene.
- [ ] **A02 Kriptografi:** HTTPS zorunlu mu, HSTS var mı, TLS 1.0/1.1 kapalı mı, sertifika süresi yeterli mi?
- [ ] **A03 Enjeksiyon:** sqlmap bulgusu, nuclei sqli/xss şablonları (aktif). Kodda parametreli sorgu var mı?
- [ ] **A04 Güvensiz tasarım:** parola sıfırlama ve giriş akışında hız sınırı ve hesap kilidi var mı?
- [ ] **A05 Yanlış yapılandırma:** CSP, X-Content-Type-Options, frame-ancestors, sürüm ifşası, dizin
      listeleme, hata sayfasında yığın izi.
- [ ] **A06 Eski bileşenler:** `guvenlik kod <proje>` ile bağımlılıkları tara.
- [ ] **A07 Kimlik doğrulama:** oturum çerezinde Secure, HttpOnly ve SameSite var mı? Çıkışta oturum
      sonlanıyor mu?
- [ ] **A08 Bütünlük:** üçüncü taraf betiklerde SRI, CI'da imzasız artefakt.
- [ ] **A09 Günlükleme:** başarısız girişler günlükleniyor mu? Günlükte parola ya da belirteç var mı?
- [ ] **A10 SSRF:** URL alan uç noktalar iç adreslere (127.0.0.1, 169.254.169.254) istek atıyor mu? Kanıt
      için yalnız zararsız bir iç adres kullan.

## Sınırlar

- Kanıt en küçük, zararsız istek olmalıdır. Veri değiştiren istek (POST/DELETE) yalnız kullanıcının test
  verisinde yapılır.
- Kaba kuvvetle parola denemesi yapılmaz. Yük testi ya da DoS yapılmaz.
- Bulgu doğrulama için: `rehber/bulgu-dogrulama.md`.
