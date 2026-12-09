# Alan eki: HTTP protokolü ve kimlik doğrulama

Uyarlama: Cloudflare security-audit-skill (MIT), bkz. `UCUNCU-TARAF.md`.

## Ne zaman

Hedef HTTP'yi ayrıştırma, önbellek, tarayıcı kimlik doğrulaması ya da kimlik sınırında konuşuyorsa: web uygulaması,
API, ters vekil, CDN, ağ geçidi, özel HTTP sunucusu; oturum, JWT, OAuth/OIDC, SAML, parola sıfırlama, MFA, passkey,
API anahtarı ya da mTLS. Erişim denetimi "bu aktör bu işi yapabilir mi" diye sorar; bu ek "HTTP ya da kimlik katmanı
işin hangi aktöre, isteğe, güvence düzeyine ya da belirtece ait olduğunu karıştırabilir mi" diye sorar.

## Temel disiplin

- Çerçeveleme ve önbellek bulgusu aynı istek, yanıt ya da anahtarın iki farklı yorumunu gerektirir. İki bileşeni ve
  her iki taraftaki normalleştirilmiş değeri adlandır.
- Her kimlik bilgisi için imza ya da sır doğrulamasını ve rolünün gerektirdiği her bağlamayı bul: yayıncı, hedef kitle,
  köken, RP, istemci, oturum, aktör, kaynak, güvence, süre ve tek kullanımlık durum.
- Host, Forwarded, X-Forwarded-*, Origin, Referer, yönlendirme hedefleri, geri çağırma durumu ve istekten türetilen
  URL'ler güven kararıdır. Her birini etkilenen kimliğe ya da yanıta kadar izle.
- Eksik başlık, çerez özniteliği, MFA istemi ya da hız sınırı tek başına bulgu değildir. Kabul edilen geçersiz istek,
  aktörler arası etki, güvence düşürme ya da kimlik bilgisi ifşası gerekir.
- `dogrulandi` yalnız tam kaynak kanıtı ve sınırlı yerel istek/belirteç testiyle; vekil, IdP, tarayıcı, sertifika,
  sır ya da dağıtım ayarı gerekip görünmüyorsa `dogrulama-gerekli`.

## Sınıflar

### İstek çerçeveleme ve eşzamansızlaşma

Ön uç ile arka uç istek uzunluğunda ya da başlık normalleştirmesinde anlaşamıyor: çoklu `Content-Length`,
`Transfer-Encoding`, HTTP/2-3 düşürme, başlık adı normalleştirme, yasak bağlantı başlıkları, CR/LF dönüşümü.
Bir bileşenin hangi baytları bir isteğe, eşinin hangilerini sonrakine verdiğini göster.

### Anahtarsız girdiyle önbellek zehirleme

Bir istek değeri önbelleğe alınan içeriği ya da güvenlik başlıklarını değiştiriyor ama önbellek anahtarında yok.
Anahtar kurulumunu her yanıt varyantıyla karşılaştır (iletilen host/şema, seçili çerezler, sorgu normalleştirme,
dil/cihaz başlıkları, yetki durumu).

### Önbellek aldatma ve özel yanıtın önbelleğe alınması

Önbellek yönlendirmesi özel dinamik bir yolu herkese açık statik varlık sanıyor ya da kimlik ve yetki girdileri
politikada olmayan bir yanıtı önbelleğe alıyor. Kenar önbelleğini uygulama yol ayrıştırmasıyla, sonek/yol parametresi
normalleştirmesiyle ve yanıt önbellek yönergeleriyle karşılaştır.

### Host ve iletilen başlık güveni

Güvenilmeyen host/vekil üst verisi mutlak URL'leri, kiracı yönlendirmesini, geri çağırmaları, sıfırlama bağlantılarını,
önbellek anahtarlarını ya da yetkilendirmede kullanılan istemci adresini belirliyor. Başlığı kimin verebildiğini ve
güvenilir girişin istemcinin kopyalarını silip silmediğini doğrula.

### Yanıt başlığı enjeksiyonu

Güvenilmeyen veri `Location`, `Set-Cookie`, CSP ya da başka bir başlığa güvensiz denetim karakteriyle ulaşıyor.
Raporlamadan önce çatının reddettiğini doğrula; güvenlikle ilgili yanıt değişikliği gerekir.

### Sıradan CSRF

Tarayıcı ortam kimlik bilgilerini, etkili anti-CSRF belirteci, aynı site bağlaması ya da sıkı Origin/Referer denetimi
olmayan durum değiştiren uca gönderiyor. Çerezle kimlik doğrulanan her değişikliği (form, JSON benzeri, multipart,
yöntem ezme, eski yollar) listele. SameSite yalnız kullanılan çerez ve tarayıcı bağlamı için etkilidir.

### Oturum sabitleme ve geçersizleştirme

Oturum kimliği girişte, hesap değişiminde, MFA tamamlanınca, kimliğe bürünmede ya da başka ayrıcalık değişiminde
yenilenmiyor; çıkış, parola değişimi, iptal ya da hesap kapatma sonrası geçerli kalıyor. Sunucu oturumlarını, yenileme
belirteçlerini, imzalı çerezleri, websocket durumunu, önbellek kopyalarını ve yedek uçları denetle.

### Çerez kapsamı ve taşıma

Hassas çerezin `Domain` ya da `Path` değeri fazla geniş, güvensiz taşımadan geçebiliyor ya da başka bileşenin farklı
seçtiği bir kardeş çerezle çakışıyor. Gerçekçi bir daha az güvenilir köken, ağ konumu ya da tarayıcı yolu kimlik
bilgisini alamıyor ya da değiştiremiyorsa eksik bayrak sıkılaştırma notudur.

### JWT doğrulaması ve iddia bağlama

İmza doğrulamasını, sunucuda sabitlenmiş algoritma ve anahtar kaynağını, sonra `exp`, `nbf`, `aud`, `iss` alanlarını
denetle. `kid`, `jku`, `x5u` değerlerini güvenilmeyen anahtar seçici say; doğrulamadan çözme yollarını ara. Güvenilir
yayıncının başka bir servis için verdiği belirteç burada geçersizdir.

### OAuth/OIDC istek ve geri çağırma bağlama

Hedef yetkilendirme sunucusuysa tam `redirect_uri` sahipliğini; oturuma bağlı `state`; PKCE ve yetki kodu bağlamayı;
ID belirtecinin yayıncı/kitle/imza/nonce doğrulamasını; çok sağlayıcılı akışta seçilen IdP bağlamasını doğrula.
İlk geri çağırma, yeniden deneme, mobil/derin bağlantı ve hesap bağlama yollarını karşılaştır.

### SAML imzalı nesne ve iddia bağlama

İmzası doğrulanan öğenin kimlik olarak kullanılan öğe olduğundan emin ol. İmzasız/yedek yolları, güvenli XML
ayrıştırıcı ayarını, kanonikleştirme farklarını, geçerlilik penceresi, kitle/alıcı, istek eşleme ve tekrar durumunu
denetle.

### MFA kaydı ve güvence düşürme

Kayıt, değiştirme, kapatma, kurtarma kodu üretme, güvenilir cihaz oluşturma ve yedek giriş amaçlanan ön güvenceyi
istiyor mu? Geçerli ilk faktör, politikanın istediği taze kimlik doğrulaması olmadan ikinci faktörü kaydedip
değiştirememeli.

### Adım yükseltme bağlama ve atlatma

Başarılı bir sınama yanlış oturumu, hesabı, kiracıyı, eylemi ya da API isteğini yükseltiyor ya da başka bir yol
güvence denetimini atlıyor. Sınamayı aktöre, geçerli oturuma, güvence hedefine, gerekiyorsa işleme/kaynağa, süreye
ve tek kullanımlık tamamlanmaya bağla.

### WebAuthn ve passkey doğrulaması

Kayıtta sınamayı, RP kimliğini, beklenen kökeni, kimlik bilgisini, kullanıcıyı/userHandle'ı, algoritmayı ve politika
gereği kullanıcı doğrulamasını başlatan oturuma bağla. Girişte sınamayı, RP/kökeni, kimlik bilgisi üyeliğini, imzayı ve
kullanıcı varlığını doğrula.

### Hesap bağlama ve kimlik çakışması

Var olan hesaba IdP, passkey, e-posta, telefon, cihaz ya da dış hesap eklemek; güncel kimliği doğrulanmış oturum, yeni
kimliğin doğrulanmış sahipliği, politika gereği adım yükseltme ve bağlamayı başlatan hesaba bağlı geri çağırma durumu
gerektirmeli. Bağı koparma/yeniden bağlama ve davet kabul yollarını çakışma için denetle.

### Parola sıfırlama ve geniş kurtarma

Kurtarma belirteçleri, destek/yönetici kurtarması, yedek kodlar, cihaz taşıma, e-posta ya da telefon değişimi çoğu
zaman en zayıf kimlik yoludur. Belirteç rastgeleliğini, kullanıcı/eylem bağlamayı, süreyi, tek kullanımlık durumu,
sayım denetimlerini, teslim URL'si güvenini ve önceki belirteç ile oturumların geçersizleşmesini doğrula.

### API anahtarı kapsamı ve kaynak bağlama

Anahtar, sunucudaki kaydının verdiğinden geniş kiracı, kaynak, eylem ya da ortamda kimlik doğruluyor ya da istek
parametreleri bu bağlamaları eziyor. Anahtar aramayı, önek/tam sır doğrulamasını, yayınlanabilir/gizli anahtar
karışıklığını, kapsam denetimini, döndürmeyi, iptal önbelleğini ve toplu uçları incele.

### API anahtarı ifşası ve güvensiz taşıma

Anahtarlar istemci paketlerinde, URL'lerde, yönlendirmelerde, günlüklerde, hata yollarında, derleme çıktılarında ya da
daha az güvenilir aktörün erişebildiği yanıtlarda. "Anahtar" denen herkese açık tanımlayıcı sır değildir.

### mTLS eş ve uygulama kimliği karışıklığı

Bir süreç istemci sertifikası kimlik başlıklarına her ağ eşinden güveniyor ya da zinciri doğrulayıp saldırganın
etkileyebildiği konu metnini hesaba yanlış eşliyor. mTLS'i güvenilir vekil sonlandırıyorsa yalnız o vekilin
bağlanabildiğini ve gelen kimlik başlıklarını sildiğini doğrula.

### Sertifika yaşam döngüsü geri düşüşü

Süresi dolmuş, iptal edilmiş, eksik ya da yenilenemeyen sertifika sessizce yalnız taşıyıcı belirteçli ya da anonim
çalışmaya düşürüyor. Depodaki açık kalma dalı kaynaktan doğrulanabilir; dağıtımdaki iptal verisi eksikse
`dogrulama-gerekli`.

## Evrensel hamleler

- Her kimlik bilgisi ve sınama için ver → sakla → ilet → tüket → yenile → iptal et yolunu yürü. Normal, hata, yeniden
  deneme, göç, eski ve hesap değiştirme yollarını karşılaştır.
- Aynı kimliğe giden her kapıyı ve aynı hassas işleme giden her yolu say. Etkin politika en cilalı arayüz değil, en
  zayıf paralel yoldur.
- Ayrıştırıcı, vekil, yönlendirici, önbellek ve uygulama normalleştirmesini yan yana karşılaştır. Yerel doğrulamada aynı
  sınırlı istek fikstürünü her bileşene ver; canlı dağıtıma trafik gönderme.
- Kurtarma ve bağlamada hesabın önce/sonra grafiğini çiz; her kenar güncel aktörü, yeni kimliğin kanıtını, gereken
  güvenceyi, geri çağırma/oturum bağlamayı ve iptal etkisini adlandırmalı.

## Doğrulama kuralları

1. Kaynak görünürlüğü kapısı uygula: vekil zinciri, kenar önbellek anahtarı, IdP politikası, sertifika güveni, tarayıcı
   çerez davranışı, sırlar ve dağıtımdaki kimlik kipi depo dışında olabilir. Eksik altyapı davranışını iddia etmek
   yerine kesin bir `dogrulama-gerekli` kaydı yaz.
2. Çerçeveleme ve önbellek bulgusunda iki bileşeni ve ayrışan ayrıştırma/anahtarı adlandır; istekler, kullanıcılar arası
   ya da özel yanıt etkisini sınırlı yerel fikstürle doğrula.
3. Belirteç, MFA, passkey, hesap bağlama, kurtarma, API anahtarı ve mTLS bulgularında doğrulama satırını ve eksik
   aktör/oturum/kaynak/köken/kitle/eylem/güvence bağlamasını göster; sunucunun geçersiz geçişi ya da kimlik bilgisini
   kabul ettiğini kanıtla.
4. CSRF için ortam kimlik bilgisini, durum değiştiren yolu, kabul edilen siteler arası istek biçimini, tarayıcı çerez
   politikasını ve eksik etkili denetimi adlandır. Salt okunur eylemler ve ortam dışı taşıyıcı belirteç isteyen yollar
   sayılmaz.
5. Çatı ve kütüphane varsayılanlarını doğrula. Sürüm ya da ayar bilinmiyorsa `dogrulama-gerekli` kullan; doğrulanmamış
   kritik iddiayı düşük ciddiyetli doğrulanmış bulguya çevirme.
6. `dogrulandi` yalnız tam kaynak izi ve gözlenebilir yetkisiz kimlik, durum ya da ifşayla.
