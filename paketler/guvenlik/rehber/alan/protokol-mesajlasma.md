# Alan eki: protokoller, RPC ve mesajlaşma

Uyarlama: Cloudflare security-audit-skill (MIT), bkz. `UCUNCU-TARAF.md`.

## Ne zaman

gRPC, GraphQL taşımaları, Protobuf/Cap'n Proto/Thrift, özel protokoller, kuyruklar, aracılar (broker), pub/sub,
webhook'lar ya da akışlı RPC. Kimliğin, yetkinin ve durumun bir taşıma ya da aracıdan geçerken korunup korunmadığını sorar.

## Temel disiplin

- "İç" kimlik doğrulaması değildir. Her atlamada eş kimliğini adlandır ve bunun yetkilendirmede kullanılan uygulama
  aktörüne nasıl dönüştüğünü göster.
- Şema doğrulaması ileti biçimini kanıtlar; kökeni, kaynak yetkisini, sırayı ya da güvenli değerleri kanıtlamaz. Çözülen
  alanları politikaya ve yan etkilere kadar izle.
- Aracı garantileri ile uygulama garantileri farklıdır. Durum değişikliklerini değerlendirmeden önce yeniden deneme, sıra,
  onay (ack), tekilleştirme ve işlem davranışını yaz.
- Ayrıştırıcı uyuşmazlığı iki somut tüketici, şema sürümü ya da kablo gösterimi ve güvenlikle ilgili ayrışan bir değer ister.
- `dogrulandi` tam kaynak yolu ve sınırlı yerel üretici/tüketici testiyle; aracı ACL'si, servis ağı kimliği, konu
  bağlantısı ya da depo dışı uyumluluk davranışı gerekiyorsa `dogrulama-gerekli`.

## Sınıflar

### İleti sınırı ve kanonikleştirme uyuşmazlığı

Çerçeveleme, uzunluk öneki, yinelenen alan, bilinmeyen alan ya da kodlama farkı yüzünden iki bileşen aynı baytları farklı
iletilere ya da farklı değerlere ayırıyor; biri doğruluyor, öteki farklı değeri uyguluyor.

### Birleşim, enum ve varsayılan karışıklığı

Eksik alan varsayılan değere (ör. 0 = yönetici rolü, boş = tüm kiracılar) düşüyor; bilinmeyen enum değeri izinli dala
gidiyor; oneof/birleşim üyesi farklı sürümlerde farklı yorumlanıyor.

### Zarf ve yük kimliği uyuşmazlığı

Zarftaki doğrulanmış gönderen/kiracı ile yükteki kiracı/kaynak alanı farklı olabiliyor ve tüketici yüktekine güveniyor.

### Ara katman ve yöntem yolu tutarsızlığı

Kimlik doğrulama/yetkilendirme ara katmanı (interceptor) bazı yöntemlere, akış türlerine, yansıtma (reflection),
sağlık ya da ağ geçidi çevirili yollara uygulanmıyor; yöntem adı normalleştirmesi farklı.

### Eş kimliğinden uygulama aktörüne karışıklık

mTLS/servis ağı eş kimliği, API anahtarı ya da üst veri başlığı uygulama aktörüne yanlış eşleniyor ya da istemcinin
gönderdiği üst veri eş kimliğinin yerine geçiyor.

### Öğe başına ve akış yetkilendirmesi boşlukları

Toplu ya da akışlı çağrı yalnız ilk iletide ya da bağlantı açılışında yetkilendiriyor; sonraki öğeler başka kaynaklara
ya da kiracılara işaret edebiliyor; yetki akış sürerken iptal edilince akış devam ediyor.

### Geri çağırma ve yanıt eşleme karışıklığı

Yanıtlar kimliği doğrulanmış bağlantı ve bekleyen istek yerine tahmin edilebilir ya da saldırganın seçtiği korelasyon
kimliğiyle eşleniyor; başka bir istemcinin yanıtı ya da geri çağırması ele geçirilebiliyor.

### Konu, yönlendirme anahtarı ve abonelik kapsamı boşlukları

Bir üretici ya da tüketici, joker abonelik, yönlendirme anahtarı ya da konu adı kurgusuyla başka kiracının ya da
bileşenin iletilerine yazabiliyor veya okuyabiliyor.

### Ölü mektup, yeniden deneme ve tanı ifşası

Başarısız iletiler, daha geniş erişimli ölü mektup kuyruklarına, hata günlüklerine ya da tanı uçlarına tam içerikle
(sırlar, kişisel veri) düşüyor.

### Denetim düzlemi sayılan güvenilmeyen üretici

Veri düzlemi üreticisinin yazabildiği bir konu ya da kuyruk; ayar, yetki, iş yükü yönetimi ya da yürütme komutları
için denetim kanalı olarak tüketiliyor.

### Yinelenen teslim ve tekillik boşlukları

En az bir kez teslimde aynı ileti iki kez işlenince çift harcama, çift yetki verme ya da çift yan etki oluşuyor; tekillik
anahtarı saldırganın denetiminde ya da kapsamı yanlış.

### Sırası bozuk ve bayat ileti kabulü

İptal ya da rol düşürme iletisinden önce gönderilmiş eski bir ileti sonra işlenince yetki geri geliyor; sürüm/sıra
numarası denetlenmiyor.

### Onay/işleme sırası hataları

İleti yan etki kalıcı olmadan onaylanıyor (kayıp) ya da yan etki yapılıp onay başarısız olunca tekrar işleniyor ve bu
güvenlik durumunu bozuyor.

### Kısmi çok tüketicili geçişler

Bir durum geçişini birden çok tüketici uyguluyor; biri başarısız olunca sistem tutarsız ve daha gevşek bir yetki durumunda
kalıyor.

## Evrensel hamleler

- Her ileti ailesi için üretici → aracı/taşıma → ağ geçidi → tüketici → depo yolunu çiz. Her atlamada kimliği doğrulanmış
  eşi, yetkili kiracı/kaynak alanlarını, doğrulamayı ve yan etkiyi yaz.
- Aynı küçük fikstürü depodaki her şema sürümüne ya da dil bağlamasına ver. Yinelenen, eksik, bilinmeyen, sınır, tekrar
  oynatılan ve sırası bozuk iletileri yük üretmeden dene.
- Normal, yeniden deneme, ölü mektup, tekrar oynatma, göç, yansıtma, akış ve ağ geçidi çevirili yolları karşılaştır;
  güvenlik politikası taşıma değişimlerinde korunmalı.

## Doğrulama kuralları

1. Her atlamadaki eş kimliğini ve uygulama aktörüne dönüşümünü kaynakla göster.
2. Ayrıştırıcı ya da şema uyuşmazlığında iki tüketiciyi ve güvenlikle ilgili ayrışan değeri yerel fikstürle kanıtla.
3. Tekrar/sıra/onay iddiasında aracının değil uygulamanın garantisini göster; aracı garantisi depoda görünmüyorsa
   `dogrulama-gerekli`.
4. Yerel doğrulamada yalnız yalıtılmış döngü-içi aracı ya da sahte (mock) aracı kullan; ortak kuyruklara, konulara ya da
   gerçek aracılara ileti gönderme.
5. `dogrulandi` yalnız tam kaynak izi ve gözlenen sınır sonucuyla; aracı ACL'si, servis ağı kimliği ya da konu bağlantısı
   gerekiyorsa sahibin gözleyeceği olguyu yaz.
