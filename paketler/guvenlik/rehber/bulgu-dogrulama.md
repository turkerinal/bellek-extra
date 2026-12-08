# Rehber: bulgu doğrulama (kanıtla, sömürme)

Görev: bir bulgunun gerçek olup olmadığını en küçük zararsız adımla göstermek. Amaç kanıttır, saldırı değil.

## Kurallar

- Kapsam içindeki hedefe ve kapsam kaydının izin verdiği seviyeye kadar çalış. Bekçiyi aşmak için curl, nmap ya
  da başka bir aracı doğrudan çalıştırma.
- **Yasak:** veri silme ya da değiştirme, hesap ele geçirme, parola kırma ya da kaba kuvvet, kalıcılık (arka
  kapı, cron), yanal hareket, DoS ya da yük testi, kapsam dışına geçiş, sır değerini kullanma.
- Kanıt, sonucu gösteren en küçük çıktıdır: bir HTTP durum kodu, bir başlık, bir sürüm dizesi, bir `SELECT 1`
  zamanlaması. Tablo dökümü, dosya içeriği ve kullanıcı verisi kanıt değildir.
- Aynı denemeyi aynı hedefe 3 kez sonuçsuz yapma. Dur ve kullanıcıya özet ver.

## Türüne göre doğrulama

- [ ] **Sır:** dosya ve satır gerçekten kodda mı, yoksa test ya da örnek dosyasında mı? Anahtarın geçerliliğini
      **deneme**. Biçimi gerçek görünüyorsa döndürülmesi gerektiğini varsay.
- [ ] **Bağımlılık:** etkilenen işlev kodda çağrılıyor mu (`grep`)? Sürüm kilit dosyasında gerçekten o mu?
- [ ] **SAST:** girdinin kaynağından tehlikeli çağrıya kadar akışı izle. Arada doğrulama ya da kaçış var mı?
- [ ] **Başlık/çerez/TLS:** `guvenlik goster <id>` ile kanıta bak. Bir kez tekrar et
      (`guvenlik web <url>`); tutarlıysa gerçektir.
- [ ] **SQL enjeksiyonu (aktif, `--onay`):** yalnız sqlmap'in `--level 1 --risk 1` sonucuyla yetin. Veri çekme
      (`--dump`) yok.
- [ ] **Açık port/servis:** sürüm ve servis adı yeterli kanıttır. Varsayılan parolayı deneme. Kullanıcıya modem
      ya da cihaz arayüzünde kendisinin bakmasını söyle.

## Sonuç

- Gerçekse açık bırak, düzeltme için `rehber/duzeltme.md`'ye geç.
- Değilse `guvenlik isaretle <id> yanlis-pozitif --not "<kısa gerekçe>"`.
- Risk bilinçli olarak kabul ediliyorsa: `guvenlik isaretle <id> kabul --not "<gerekçe>"` (kararı kullanıcı verir).
