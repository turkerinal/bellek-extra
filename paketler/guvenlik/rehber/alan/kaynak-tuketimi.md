# Alan eki: kaynak tüketimi ve erişilebilirlik

Uyarlama: Cloudflare security-audit-skill (MIT), bkz. `UCUNCU-TARAF.md`.

## Ne zaman

Güvenilmeyen iş ortak CPU, bellek, disk, bağlantı, işçi, kuyruk, kota ya da işletmecinin ödediği harcamayı tüketebiliyorsa.

## Temel disiplin

- Girdiden maliyete giden bir yol, eksik etkili bir sınır ve başka bir kullanıcıya, ortak servise, güvenlik işlevine ya
  da işletmeci harcamasına etki gerekir. İsteyenin kendi sürecinde kendini sınırlayan iş servis açığı değildir.
- Eksik hız sınırı yetmez. Kalıcı bir yol çizmeden önce gövde/ileti/dosya sınırlarını, eşzamanlılığı, kuyrukları, son
  tarihleri, veritabanı kısıtlarını, üst ağ geçitlerini ve kiracı başına kotaları denetle.
- Stres, doyurma ya da üretim testi yapma. Asimptotik çözümleme, küçük sınır fikstürleri, sahte (mock) ücretli çağrılar,
  sıkı yerel kaynak sınırları (`guvenlik kum`) ve deterministik iptal testleri kullan.
- Saldırgan maliyetini, servis işini, kalıcılığı, kapsamı ve kurtarmayı söyle. Süperdoğrusal ya da kalıcı ortak etkili
  tek sınırlı girdi, sürekli hacimden çok farklıdır.
- `dogrulandi` kaynakta görünen sınır hatası güvenle gösterilince; üst sınırlar, dağıtım topolojisi, otomatik ölçekleme,
  ücretli kota ya da kurtarma davranışı depo dışındaysa `dogrulama-gerekli`.

## Sınıflar

### Süperdoğrusal ayrıştırma, eşleştirme ya da değerlendirme

Felaket geri izlemeli regex (ReDoS), iç içe döngülü ayrıştırıcı, karmaşıklığı sınırsız sorgu dili (GraphQL derinliği,
JSONPath, şablon), karma çakışması; tek girdi büyüklüğüyle doğrusal olmayan iş.

### Sıkıştırma açma ve gösterim büyütmesi

Zip/gzip bombası, XML varlık genişletme (billion laughs), YAML takma ad bombası, resim boyutu üstbilgisiyle dev ayırma;
açılmış boyut sınırı yok.

### Veritabanı ve aşağı akış sorgu büyütmesi

Tek istek sınırsız sayfa boyutu, N+1 sorgu, sınırsız `IN` listesi, tam tablo taraması ya da aşağı akışa çoklu çağrı
tetikliyor.

### Sınırsız tamponlama ve kardinalite

Gövde/ileti tamamen belleğe alınıyor; saldırganın denetlediği anahtarlarla sınırsız sözlük, metrik etiketi, oturum ya da
önbellek girdisi büyüyor.

### Dosya tanıtıcısı, kaynak ve geçici dosya sızıntıları

Hata yollarında bağlantı, tanıtıcı, kilit ya da geçici dosya bırakılmıyor; tekrar eden isteklerle ortak sınır tükeniyor.

### İptal sonrası kopuk iş

İstemci ayrılınca ya da zaman aşımı olunca arka plandaki iş (alt süreç, ücretli API çağrısı, sorgu) sürüyor.

### Kimlik doğrulama öncesi iş dengesizliği

Kimliği doğrulanmamış istek pahalı iş (parola karması, imza doğrulaması, büyük ayrıştırma, dış çağrı) yaptırıyor.

### Kota sayımı kapsamı ve sıfırlama boşlukları

Kota yanlış anahtarla (IP yerine hesap, ya da tersi) sayılıyor, paralel yolla atlanıyor, sayaç yarışla aşılıyor ya da
yeniden başlatmada sıfırlanıyor.

### İşçi, havuz ve öncelik açlığı

Tek kiracının ya da düşük öncelikli işin ortak işçi havuzunu, bağlantı havuzunu ya da kuyruğu tekelleştirmesi.

### Ulaşılabilir ölümcül hata ya da kilitlenme

Güvenilmeyen girdi ortak süreci çökertiyor (yakalanmamış istisna, panik, assert) ya da kilitlenmeye sokuyor.

### Yeniden deneme fırtınası ve açık kalarak büyüme

Başarısızlıkta üstel geri çekilme olmadan yeniden deneme; ya da bağımlılık düşünce denetimin kapanması (fail-open) ve işin
çoğalması.

### Zehirli kayıt ve sıra başı tıkanması

Tek kötü kayıt kuyruğun başında sonsuz yeniden deneniyor ve arkasındaki bütün işleri durduruyor.

### Güvensiz kurtarma ve kapasite geri alma

Kurtarma yolu birikmiş işi sınırsız salıyor ya da kapasite ayarını güvensiz varsayılana döndürüyor.

## Evrensel hamleler

- Girdiden kaynağa bir tablo kur: kabul edilen en erken boyut/kardinalite, kimlik doğrulama öncesi iş, aşağı akış
  çoğalması, kalıcılık, ortak havuz, sınır ve temizlik sahibi, kurtarma.
- Toplam sınırları nesne başına sınırlarla karşılaştır. On bin geçerli bir baytlık öğe ileti başına sınırı geçer ama
  kiracı ya da süreç genelindeki durumu tüketebilir.
- Yalnız sıkı CPU/bellek/süre sınırlı yalıtılmış fikstürde ve küçük büyüme noktalarıyla doğrula; dış ve ücretli çağrıları
  sahtele, eksik sınır ya da iptal gözlenince dur.

## Doğrulama kuralları

1. Girdi → maliyet yolunu, eksik etkili sınırı ve etkilenen ortak kaynağı ya da harcamayı kaynakla göster.
2. Süperdoğrusal iddiada en az iki küçük boyutta ölçülen büyüme oranını kaydet; tek uzun süre kanıt değildir.
3. Doğrulamayı `guvenlik kum` sınırlarıyla yap; sınır aşılınca dur. Canlı ya da ortak süreçte erişilebilirlik deneme.
4. Üst katman sınırı (vekil gövde sınırı, ağ geçidi kotası) depo dışındaysa `dogrulama-gerekli` ve sahibin gözleyeceği değeri yaz.
5. Ciddiyeti gösterilen etkiye göre ver: kendi kendini sınırlayan iş en çok sıkılaştırma notudur.
