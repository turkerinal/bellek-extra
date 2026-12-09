# Alan eki: veri yalıtımı ve yaşam döngüsü

Uyarlama: Cloudflare security-audit-skill (MIT), bkz. `UCUNCU-TARAF.md`.

## Ne zaman

Çok kiracılı depolar, önbellekler/arama, nesne bağlantıları, analitik, dışa aktarma/yedek, göç, silme, saklama ya da geri
yükleme varsa.

## Temel disiplin

- Kayıttaki kiracı ya da sahip alanı yalıtım değildir. Her okuma ve yazma yolu için onu uygulayan sorguyu, anahtarı, yolu,
  politikayı ya da satır düzeyi denetimi bul.
- Türetilmiş kopyaları izle. Temizlenmiş birincil veri arama, önbellek, analitik, dışa aktarma, önizleme, günlük, kopya
  ve yedeklerde farklı ACL ve saklama kurallarıyla güvensizleşebilir.
- Silme ve iptal yaşam döngüsü sözleşmeleridir. Ürünün beyan ettiği sınır içinde güncel, geçmiş, önbellekli, dizinli,
  dışa aktarılmış, geri yüklenmiş ve kuyruktaki kopyaları denetle.
- Gizlilik ya da saklama tercihi kendiliğinden güvenlik açığı değildir. Açık bir veri erişim sınırı ya da silme/iptal
  garantisi ve yetkisiz bir okuyucu veya sonraki işlem gerekir.
- `dogrulandi` tam kaynak soy ağacı ve sınırlı sahte kiracı testleriyle; dış depo politikası, saklama, CDN davranışı,
  kopya gecikmesi ya da yedek erişimi görünmüyorsa `dogrulama-gerekli`.

## Sınıflar

### Eksik kiracı ya da sahip denetimi

Bir sorgu, toplu yol, arka plan işi ya da yönetici istemcisi kiracı/sahip süzgecini uygulamıyor; nesne kimliğini bilen
başka kiracının kaydına erişiyor (IDOR).

### Bileşik anahtar ve ad alanı çakışması

Önbellek, nesne deposu yolu ya da benzersizlik anahtarı kiracıyı içermiyor ya da ayırıcı belirsiz (`a:b` + `c` ile
`a` + `b:c`); iki kiracı aynı anahtara düşüyor.

### Politika ile sorgu uyuşmazlığı

Satır düzeyi politika ya da yetki katmanı bir şeyi söylüyor, gerçek sorgu (ham SQL, ORM kaçış kapağı, arama motoru
sorgusu) başka bir şey yapıyor.

### Blob ve imzalı başvuru aşırı yetkisi

İmzalı URL, paylaşım bağlantısı ya da blob anahtarı tahmin edilebilir, süresiz, fazla geniş ya da iptal edilemez.

### Arama, önbellek ve dizin ACL sapması

Arama dizini, önbellek ya da türetilmiş görünüm kayıt silinince, ACL değişince ya da paylaşım kaldırılınca güncellenmiyor.

### Alternatif okuyucu olarak analitik, günlük, iz ve tanı

Hassas veri daha geniş erişimli analitik, günlük, izleme ya da hata raporlama sistemlerine kopyalanıyor.

### Numaralandırma ve toplam kâhinleri

Sayımlar, toplamlar, sıralama ya da sayfalama korunan kayıtların varlığını veya değerini açığa çıkarıyor.

### Dışa aktarma ve yedek kapsamı genişlemesi

Dışa aktarma/yedek isteyenin erişebildiğinden fazlasını (başka kiracılar, silinmiş içerik, gizli alanlar) içeriyor.

### İçe aktarma ve geri yükleme yetki genişlemesi

İçe aktarma/geri yükleme sahiplik alanlarını, kiracı kimliğini ya da rol bilgisini dosyadan alıp güncel yetkiyi atlıyor.

### Göç varsayılanı ve sahiplik karışıklığı

Göç yeni sütuna gevşek varsayılan (herkese açık, sahipsiz, kiracı yok) veriyor ya da sahipliği yanlış eşliyor.

### Yedek ve kopyalama sınırı sapması

Kopyalar ve yedekler birincil depodan farklı erişim, şifreleme ya da saklama kurallarıyla tutuluyor.

### Yumuşak silme ve mezar taşı atlatma

Yumuşak silinmiş kayıtlar bazı sorgularda, ilişkilerde, aramada ya da API listelemelerinde hâlâ dönüyor.

### Bayat yetki ve türetilmiş kopya kullanımı

İptal edilmiş erişim önbellekli yetki kararı, oturumdaki rol ya da türetilmiş kopya üzerinden sürüyor.

### Saklama ve kuyruktaki işin taşması

Silme sonrası kuyrukta bekleyen iş, silinmiş veriyi yeniden oluşturuyor ya da başka yere gönderiyor.

### Geri yüklemenin geçersiz durumu geri getirmesi

Geri yükleme silinmiş kullanıcıyı, iptal edilmiş belirteci ya da eski izinleri canlandırıyor.

## Evrensel hamleler

- Korunan bir kayıt seç; birincil yazma, sorgu, önbellek, dizin, olay, dışa aktarma, yedek, silme ve geri yükleme
  yollarını çiz. Her kenarda aktörü ve kiracıyı işaretle.
- İki sahte kiracıyı aynı yerel servis yöntemlerinden geçir; ACL değişimi, silme, hesap değişimi ve geri yüklemeden sonra
  tekrarla. Gerçek kullanıcı verisi kullanma.
- Atlatma istemcileri, arka plan işleri, göçler, küresel benzersizlik ve önbellek anahtarlarından başla; bunlar etkileşimli
  uçların taşıdığı istek kapsamlı kimliği sıklıkla atlar.

## Doğrulama kuralları

1. Korunan kaydı, iki aktörü/kiracıyı, eksik uygulamayı ve yetkisiz okuma/yazmayı kaynakla göster.
2. Türetilmiş kopya iddiasında hem kopyalama yolunu hem daha geniş erişimli okuyucuyu göster.
3. Silme/iptal iddiasında ürünün beyan ettiği garantiyi ve onu bozan yolu göster; beyan yoksa sıkılaştırma notudur.
4. Yerel doğrulama yalnız sahte kiracılarla ve yerel veritabanı fikstürüyle; üretim verisine dokunma.
5. Dış depo politikası, CDN, saklama ya da yedek erişimi belirleyiciyse `dogrulama-gerekli` ve sahibin gözlemi.
