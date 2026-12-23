# Rehber: düzeltme döngüsü

Bulgu → düzeltme özeti → en küçük değişiklik → testler → yeniden tarama.

## Adımlar

1. [ ] `guvenlik duzelt <id>`: dosya, satır, öneri, kaynak (CWE/CVE), doğrulama komutu.
2. [ ] Kullanıcıya planı tek cümleyle söyle ve onay al (kod değişikliği).
3. [ ] Düzelt — yalnız bu bulgu için en küçük değişiklik:
   - Bağımlılık: düzeltilmiş sürüme yükselt; kilit dosyasını (package-lock, poetry.lock, go.sum) güncelle.
   - SQL: parametreli sorgu. Komut: argüman listesi, `shell=False`. Yol: `realpath` + kök içinde mi kontrolü.
   - Sır: önce sağlayıcıda iptal + yeni değer (kullanıcı yapar), sonra koddan çıkar, ortam değişkeninden oku.
   - Başlık/çerez: uygulama ya da ters vekil yapılandırması (bkz. `web.md`).
   - Yapılandırma: Dockerfile'da `USER`, sabit sürüm etiketi.
4. [ ] Test: hata için test ekle (ör. kötü girdi reddediliyor); projenin bütün testlerini çalıştır.
5. [ ] `guvenlik yeniden <koşu>` (aktif web koşusu geçerli yetki ister; `riskli` yetkinin süresi dolmuş olabilir). Görülmeyen
      bulgu `duzeltildi` olur; bu kez aynı yere bakılmadıysa "karşılaştırılamadı" yazar, bulgu açık kalır — o zaman düzeldi deme.
6. [ ] Commit (projenin kurallarıyla); iletiye sır değeri yazma.
7. [ ] Kullanıcıya özet: düzelen, açık kalan, rapor yolu.

## Başka ajana devretmek

`guvenlik duzelt <id> --devret [--ajan opencode|claude|agy]` bir `bellek devret` komutu yazdırır. Kullanıcı
onaylarsa çalıştır. Devredilen ajan aynı adımları (test + `guvenlik yeniden`) yapmalı.

## Kalıcı takip

Hemen düzeltilmeyecekse kullanıcı isterse `guvenlik bellege --esik yuksek`: her açık bulgu bir bellek görevi olur;
aynı bulgu ikinci kez yazılmaz.
