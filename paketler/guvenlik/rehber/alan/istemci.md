# Alan eki: istemci tarafı ve tarayıcı

Uyarlama: Cloudflare security-audit-skill (MIT), bkz. `UCUNCU-TARAF.md`.

## Ne zaman

Anlamlı güven kararları ya da güvenilmeyen çizim tarayıcıda oluyorsa: tek sayfa uygulamalar, tarayıcı eklentileri,
gömülü webview, service worker, çevrimdışı uygulamalar; saldırganın etkilediği içeriği DOM'a çizen, pencereler arası
ileti alan ya da tarayıcı deposu kullanan kod. URL parçası, `window.name`, `postMessage` ve önbellekteki içerik gibi
sunucunun hiç görmediği kaynaklar da dahildir. Webview köprüsünün yerel tarafı için `alan/masaustu-ipc.md`, sunucu
tarafı CSRF/oturum için `alan/web-protokol-kimlik.md`.

## Temel disiplin

- İstemci tarafı aday, denetlenebilir bir kaynak ve yürüten ya da ifşa eden bir hedef gerektirir; ikisini adlandır ve
  saldırgan verisinin hedefe ulaştığını göster.
- Etki kurbanın oturumuna, başka bir kökene ya da ortak kalıcılığa ulaşmalı. Kendine enjeksiyon ve saldırganın kendi
  verisinin ifşası bulgu değildir.
- Çatı kaçışı, aynı köken politikası, CSP, COOP/CORP, service worker kapsamı ve modern `noopener` varsayılanları gerçek
  denetimlerdir; etki vermeden önce doğrula.
- Tarayıcı deposu ve önbellekleri kökene göre ortaktır ve oturumdan uzun yaşayabilir. Her kaydı kimin yazdığını, kimin
  okuduğunu ve hangi hesap, kiracı ya da worker yaşam döngüsünün temizlediğini belirle.
- `dogrulandi` yalnız tam kaynak kanıtı ve sınırlı yerel tarayıcı testiyle; çizici, eklenti izni, dağıtımdaki başlık ya
  da tarayıcı politikası gerekiyorsa `dogrulama-gerekli`.

## Sınıflar

### DOM tabanlı XSS

`location` alanlarını, `document.referrer`, `window.name`, ileti verisini, depoyu ve tarayıcı denetimli belge durumunu
`innerHTML`, `outerHTML`, `document.write`, dize değerlendiren API'lere, yürütülebilir URL'lere, jQuery HTML API'lerine
ya da çatı kaçış kapaklarına (`dangerouslySetInnerHTML`, `v-html`) kadar izle. Çatının kaçışladığı enterpolasyon bulgu değildir.

### DOM gölgeleme (clobbering)

Saldırganın eklediği `id` ya da `name` öznitelikleri, kodun sonra güvendiği bir globali, form özelliğini, ayar nesnesini
ya da başlatma bayrağını gölgeliyor. Hem özniteliği koruyan bir işaretleme yolu hem de gölgelenen değerin güvenlikle
ilgili kullanımı gerekir.

### Prototip kirliliği ve araç zinciri

Saldırgan denetimli anahtar özyinelemeli yazmaya (derin birleştirme, yol ataması) ulaşıp prototip durumunu değiştiriyor;
sonra ulaşılabilir bir araç (gadget) kirli özelliği tüketip yetkiyi, yürütmeyi, gezinmeyi ya da çizimi değiştiriyor.
`JSON.parse`, sığ kopya ya da aracı olmayan kirlilik yetmez.

### postMessage köken ve kaynak güveni

İşleyici tam köken izin listesi ve gerekiyorsa beklenen `event.source` olmadan `event.data` ile hassas eylem yapıyor.
Gönderme tarafında `*` hedefine giden hassas veri istenmeyen gömücüye ulaşıyor. Alt dize, önek, sonek ya da çapasız
regex eşleşmesi köken denetimi değildir.

### Siteler arası WebSocket kullanımı

WebSocket yükseltmesi güvenilmeyen kökenden ortam çerezlerini `Origin` denetimi ya da kanala özgü belirteç olmadan
kabul ediyor. Hem yükseltme davranışını hem güvenlikle ilgili ileti işleyicisini göster.

### Kimlik bilgili CORS güveni

Sunucu `Origin` değerini yansıtıyor ya da zayıf eşliyor, kimlik bilgilerine izin veriyor ve hassas yanıt döndürüyor.
Kimlik bilgili çıplak joker tarayıcıda reddedilir; yalnız gerçekten yansıtılan/izin verilen köken yolunu ve kökenler
arası veri ya da değişikliği raporla.

### Service worker kaydı ve kapsam ele geçirme

Saldırganın etkilediği içerik kayıtlı worker betiği olabiliyor, fazla geniş `Service-Worker-Allowed` kapsamı alan bir
yolu denetliyor ya da bütünlük denetimi olmadan güncelleme içe aktarımlarını değiştiriyor.

### Service worker önbelleği ve kimlik karışıklığı

Worker kişiye özel yanıtları hesap, kiracı, yetki durumu ya da istek kipi olmadan önbelleğe alıyor ve hesap
değişiminden ya da çıkıştan sonra sunuyor.

### Tarayıcı deposu ifşası ve bayat yetki

Belirteçler, özel yanıtlar, taslaklar ya da yetki kararları `localStorage`, `sessionStorage`, IndexedDB, Cache Storage
ya da eklenti deposunda kalıp başka bir hesap ya da daha az güvenilir aynı köken bileşeni tarafından okunabiliyor.
Yalnız belirteç saklamak bulgu değildir; daha az yetkili gerçekçi bir okuyucu ya da çıkış/iptal sonrası kullanım gerekir.

### Bağlamlar arası depo ve yayın karışıklığı

`storage` olayları, `BroadcastChannel`, paylaşılan worker'lar ya da köken geneli önbellekler sekmeler arasında kimlik ya
da komut taşıyor ve bunları geçerli oturuma bağlamıyor.

### XS-Leaks ve kökenler arası durum kâhinleri

Saldırgan sayfası, tarayıcı kurbanın kimlik bilgilerini eklerken korunan kökenler arası durumu kaynak yükleme/hata
olayları, çerçeve ya da pencere durumu, yönlendirme, zamanlama, önbellek ya da yanıt boyutuyla ayırt edebiliyor.
Somut, sır taşıyan bir yüklem gerekir; genel zamanlama farkı bulgu değildir.

### Pencere ve açıcı durumu ifşası

Kökenler arası pencerenin izinli üst verisi ya da gezinme sonucu korunan durumu açığa çıkarıyor ya da korunan
açıcı/adlı pencere ilişkisi saldırgan sayfasının ayrıcalıklı gezinmeyi etkilemesine izin veriyor.

### Tıklama korsanlığı

Çerçevelenmiş durum değiştiren eylemde etkili `frame-ancestors`, `X-Frame-Options` ya da eşdeğer arayüz yalıtımı yok.
Hassas eylemin çerçeve içinde tamamlanabildiğini göster; salt okunur içerikte eksik başlık sıkılaştırma notudur.

### İstemci tarafı gezinme karışıklığı

İstemci kaynağı şema ve hedef politikası olmadan yönlendirmeyi ya da gezinmeyi denetliyor (`javascript:`, `data:`
hedefleri dahil). Ters sekme korsanlığı yalnız kod `window.opener`'ı açıkça tuttuğunda geçerlidir.

## Evrensel hamleler

- DOM, gezinme, worker, ileti ve depo hedeflerinden başla; yalnız tarayıcıda ve sunucuda denetlenen kaynaklara geriye
  izle. Yolu durdurması gereken tarayıcı politikasını yaz.
- Hesap değişimi, çıkış, worker güncellemesi, çevrimdışı geri düşüş ve bayat sekme durumunu yerel test kökeni ve sahte
  hesaplarla dene. Üretim kullanıcılarını, kökenlerini ya da ortak servisleri kullanma.
- XS-Leaks için yalnız kaynak ve yerel tarayıcı davranışıyla kanıtlanan yüklemleri listele; kâhini kaldıracak başlığı ya
  da çizim seçimini belirt.

## Doğrulama kuralları

1. Kaynağı, hedefi, tarayıcı politikasını, etkilenen kökeni/oturumu ve gözlenebilir değişiklik ya da ifşayı göster.
2. Prototip kirliliğinde özyinelemeli yazmayı ve güvenlikle ilgili aracı kanıtla; DOM gölgelemede işaretlemenin
   korunduğunu ve gölgelenen değerin kullanıldığını kanıtla.
3. Service worker ve depoda yaşam döngüsü erişimini kanıtla: saldırganın yazması başka bir hesaba, kiracıya ya da sonraki
   yetki durumuna ulaşmalı.
4. İleti, CORS, WebSocket ve XS-Leaks için tam köken/kaynak doğrulamasını ve açılan korunan durumu ya da eylemi göster;
   CSP, COOP/CORP, çerez ve SameSite politikasının bunu zaten engellemediğini doğrula.
5. `dogrulandi` yalnız tam istemci yolu ve sınırlı yerel kanıtla; `dogrulama-gerekli` için sahibin doğrulayacağı kesin
   başlığı, eklenti iznini, tarayıcı sürümünü ya da çizici davranışını yaz.
