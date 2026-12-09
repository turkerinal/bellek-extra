# Alan eki: masaüstü, mobil ve yerel IPC

Uyarlama: Cloudflare security-audit-skill (MIT), bkz. `UCUNCU-TARAF.md`.

## Ne zaman

Yerel uygulamalar, derin bağlantılar, webview köprüleri, dışa açık bileşenler, ayrıcalıklı yardımcılar, yerel servisler
(daemon), Unix soketleri, D-Bus, XPC, Binder, adlı kanallar, yerel HTTP/WebSocket dinleyicileri. Ev ağı ve kendi makine
araçlarında (CLI, systemd kullanıcı servisleri, yerel sunucular) sıkça uygulanır.

## Temel disiplin

- Gerçekçi yerel ya da uzak içerik saldırganını belirle: başka uygulama, başka işletim sistemi kullanıcısı, kumdaki alt
  süreç, güvenilmeyen belge ya da uzak köken. Aynı hesapta, aynı yetkiyle kendine zarar sınır ihlali değildir.
- Yollar, süreç adları, paket kimlikleri ve beyan edilen gönderen alanları eş kimlik doğrulaması değildir. İşletim
  sistemi eş kimlik bilgilerini (`SO_PEERCRED`), kod kimliğini, yetenek tanıtıcılarını ya da korumalı kanal durumunu kullan.
- Yerel köprü ya da yardımcı, ayrıştırmadan sonra her işlemi ve son kaynağı yetkilendirmeli. Güvenilir bir arayüz ya da
  aracı, saldırganın etkileyebildiği argümanları güvenilir yapmaz.
- İşletim sistemi kumu, imzalama, yetkiler, izinler, anahtarlık ACL'leri, dışa açık bileşen politikası ve istem davranışı
  sabitlenmiş ve görünürse gerçek denetimdir.
- `dogrulandi` kaynak kanıtı ve sınırlı yerel/öykünücü testiyle; imzalama, manifest birleştirme, işletim sistemi sürümü,
  cihaz politikası, kurucu ACL'si ya da paketleme gerekiyorsa `dogrulama-gerekli`.

## Sınıflar

### Özel şema ve derin bağlantı belirsizliği

Birden çok uygulama aynı şemayı sahiplenebiliyor ya da derin bağlantı parametreleri doğrulamasız ayrıcalıklı eyleme,
gezinmeye ya da OAuth geri çağırmasına gidiyor.

### Uygulama ve hesap devri karışıklığı

Uygulamalar ya da hesaplar arası devirde (paylaşım, giriş bağlantısı, sihirli bağlantı) belirteç yanlış alıcıya veya
hesaba bağlanıyor.

### Dosya açma ve niyet (intent) yetki karışıklığı

Dosya ilişkilendirmesi ya da niyetle gelen yol/URI, uygulamanın kendi ayrıcalığıyla okunuyor, yazılıyor ya da yürütülüyor.

### Gezinme kökeninden köprüye karışıklık

Webview herhangi bir kökene gezinebiliyor ve yerel köprü her kökene açık; uzak içerik yerel yetenekleri çağırıyor.

### Fazla geniş yerel köprü yetenekleri

Köprü dosya sistemi, kabuk, ağ ya da kimlik bilgisine işlem başına yetkilendirme olmadan genel erişim veriyor.

### Webview dosya ve evrensel erişim

`file://` erişimi, evrensel erişim bayrakları ya da yerel dosya kökeni uzak içeriğin yerel dosyaları okumasına izin veriyor.

### IPC eş kimlik doğrulaması boşlukları

Unix soketi, D-Bus servisi, adlı kanal ya da yerel HTTP/WebSocket dinleyicisi (127.0.0.1) eşin kim olduğunu denetlemiyor;
aynı makinedeki başka kullanıcı ya da tarayıcıdaki bir sayfa (DNS yeniden bağlama, CSRF) bağlanabiliyor. Soket dosya
izinlerini ve `SO_PEERCRED` kullanımını denetle.

### Beyan edilen aktör ile kanal kimliği

İleti içindeki "kullanıcı/uygulama" alanına kanalın doğrulanmış kimliği yerine güveniliyor.

### Dışa açık servis, etkinlik, alıcı ya da sağlayıcı aşırı yetkisi

İzin korumasız dışa açık bileşen, başka uygulamaların ayrıcalıklı işlem yaptırmasına ya da veri okumasına izin veriyor.

### IPC yaşam döngüsü ve eşleme karışıklığı

Yeniden bağlanma, istek kimliği tekrarı ya da yarışla bir istemcinin yanıtı başka istemciye gidiyor.

### Şaşırmış vekil olarak ayrıcalıklı yardımcı

Root ya da sistem yardımcısı, çağıranın denetlediği yol, komut ya da ayarla ayrıcalıklı işlem yapıyor.

### Kurulum, güncelleme ve onarım yolu güveni

Kurucu ya da güncelleyici kullanıcının yazabildiği dizinden ikili/betik çalıştırıyor, ya da kurulum dizini izinleri gevşek.

### Yerel dosya sahipliği ve TOCTOU

Ortak `/tmp` ya da kullanıcı yazılabilir dizindeki dosya sembolik bağ ya da yarışla ayrıcalıklı yazmaya yönlendiriliyor;
öngörülebilir geçici dosya adları; yanlış dosya izinleri (sır dosyası 0644).

### Kimlik deposu ve yerel sır sınırı uyuşmazlığı

Sırlar anahtarlık yerine düz dosyada, geniş izinle ya da başka uygulamaların okuyabildiği konumda.

### Hesap değişimi, çıkış ve cihaz geri yükleme sızıntısı

Çıkış ya da hesap değişiminden sonra önbellek, belirteç ya da dosyalar sonraki kullanıcıya kalıyor.

### Bekleyen eylem ve kullanıcı varlığı karışıklığı

Onay istemi farklı bir eylemi onaylatıyor ya da kullanıcı yokken bekleyen eylem tamamlanıyor.

## Evrensel hamleler

- Her süreci, uygulama bileşenini, yerel uç noktayı, URI şemasını, dosya ilişkilendirmesini, webview kökenini ve
  yardımcıyı say. İşletim sistemi kimliğini, çalışma zamanı ayrıcalığını, çağıranı ve çağrılabilir işlemi yaz.
- Son paketleme girdilerini oku: birleştirilmiş manifest, yetkiler, kurucu kuralları, yerel ileti kaydı, protokol
  işleyicileri ve ACL oluşturma. Kaynaktaki beyanlar aşağıda ezilebilir.
- Sahte profiller ve hassas olmayan yerel fikstürlerle, yalıtılmış makine/öykünücüde doğrula; başka kullanıcıların
  uygulamalarına, kimlik bilgilerine ya da üretim servislerine dokunma.

## Doğrulama kuralları

1. Gerçekçi saldırganı (başka kullanıcı, başka uygulama, uzak köken) ve onun eriştiği kanalı adlandır.
2. Eş kimlik doğrulaması eksikliğini, kanalın kimliği kullanmadığını gösteren kaynakla kanıtla; soket izinlerini ve
   bağlama adresini doğrula.
3. Ayrıcalıklı yardımcıda çağıranın denetlediği argümanın ayrıcalıklı işleme ulaştığını göster.
4. Yerel doğrulamayı `guvenlik kum` içinde, sahte veriyle yap; gerçek kullanıcı oturumuna ya da sırlarına dokunma.
5. İmzalama, manifest birleştirme ya da işletim sistemi politikası belirleyiciyse `dogrulama-gerekli`.
