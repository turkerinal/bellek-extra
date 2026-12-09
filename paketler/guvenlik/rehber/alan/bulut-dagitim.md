# Alan eki: bulut ve dağıtım

Uyarlama: Cloudflare security-audit-skill (MIT), bkz. `UCUNCU-TARAF.md`.

## Ne zaman

Depo bulut kimliği, altyapı (IaC), konteyner, Kubernetes, servis ağı, sunucusuz işlev, kenar worker, giriş (ingress),
nesne deposu, yönetilen servis ya da ortama özgü ayar tanımlıyorsa. Dağıtılan bileşenlerin amaçlanan kimliği, yalıtımı,
ağ erişimini, sırları ve politikayı alıp almadığını sorar. Kaynak çoğu zaman canlı olguyu değil niyeti anlatır; kaynakla
doğrulanan kusurları dağıtım doğrulaması gerektirenlerden ayır.

## Temel disiplin

- Yalnız bir manifestten canlı ifşa çıkarma. Onu hangi ortamın tükettiğini, hangi varsayılanların ya da katmanların
  değiştirdiğini ve kaynak yolun etkin olup olmadığını belirle.
- Her iş yükünün kimliğini belirli işlemlere ve kaynaklara eşle. Geniş politika ancak daha az güvenilir girdi yetkisiz
  bir eyleme ulaşabiliyorsa bulgudur.
- Giriş, vekiller, servis ağı, üst veri servisleri ve kabul politikası gerçek sınırlardır; ama yalnız ayarı ve bağlanması
  görünüyorsa denetim say.
- Sır başvurusu sır ifşası değildir. Daha az güvenilir okuyucu, çıktı, yapıt, günlük yolu ya da güvensiz geri düşüş gerekir.
- `dogrulandi` depodaki etkin ayarlar ve yerel çizim/politika doğrulamasıyla; hesap politikası, ağ bağlantısı, çalışma
  zamanı kabulü, barındırılan üst veri ya da sapma sahibin gözlemini gerektiriyorsa `dogrulama-gerekli`.

## Sınıflar

### İş yükü kimliğinin aşırı yetkisi

İş yükü, pod, işlev, kenar worker ya da düğüm kimliği rolünün ötesinde kiracılar, hesaplar, kaynaklar ya da API'ler
üzerinde işlem yapabiliyor ve güvenilmeyen istek ya da iş girdisi o hedefi seçiyor.

### Hesaplar ya da kiracılar arası rol karışıklığı

Rol üstlenme, dış kimlikler, belirteç değişimi, iş yükü federasyonu ya da kaynak politikaları amaçlanan kaynak hesaba,
kitleye, depoya, ad alanına ya da iş yüküne bağlı olmayan kimlik iddialarını kabul ediyor.

### Uygulama yetkilendirmesinin bulut üst verisine bırakılması

Uygulama, çağıranın verdiği kimlik başlıklarına, etiketlere, hesap kimliklerine ya da kaynak üst verisine, bunların
denetim düzleminden ya da güvenilir vekilden geldiğini doğrulamadan güveniyor.

### Beklenmeyen servis ya da yönetim düzlemi erişimi

Giriş, servis, dinleyici, güvenlik grubu, yük dengeleyici açıklaması, port eşlemesi ya da sunucu bağlaması bir yönetim,
hata ayıklama, metrik, düğüm, denetim düzlemi ya da iç API'yi daha az güvenilir ağa açıyor. Yalnız eksik ağ denetimi
`dogrulama-gerekli`; depodaki herkese açık yol hassas işleyiciye gidiyorsa `dogrulandi` olabilir.

### Güvenilir vekil ve servis ağı kimliği atlatma

Arka uç, iletilen kimliği, mTLS konusunu ya da yetki üst verisini amaçlanan giriş/yan araç dışındaki eşlerden kabul
ediyor; ya da başka bir port ve sağlık/eski yol servis ağını atlıyor.

### Üst veri ve iç servis erişimi

Güvenilmeyen URL, hedef ya da protokol seçimi, iş yükü kimlik bilgileriyle örnek/konteyner üst verisine, denetim düzlemi
soketlerine ya da iç API'lere ulaşıyor.

### Ana makine ya da denetim düzlemi yetenek ifşası

Daha az güvenilir iş yükü ayrıcalıklı kipi, yetenekleri, ana makine ad alanlarını, host yollarını, aygıt bağlamalarını,
konteyner çalışma zamanı soketlerini ya da servis hesabı belirteçlerini seçebiliyor. Yalnız seccomp ya da salt okunur
dosya sistemi eksikliği sıkılaştırmadır.

### Kabul ve politika yolu tutarsızlığı

Bir dağıtım yolu imaj kimliği, ad alanı, kaynak, sır ya da ayrıcalık politikasını uyguluyor ama başka bir denetleyici,
iş, yükseltme, geri yükleme ya da uyumluluk yolu uygulamıyor.

### Ad alanı ve etiket güven karışıklığı

Ağ, kabul, sır ya da iş yükü kimliği politikası daha az güvenilir bir aktörün belirleyebildiği etiketlere, açıklamalara,
adlara ya da ad alanlarına dayanıyor.

### Güvenlik denetimi öncelik sapması

Geliştirme değerleri, chart varsayılanları, ortam değişkenleri, komut satırı bayrakları, özellik kapıları, yan araç
enjeksiyonu ya da bölgesel katmanlar dağıtılan bir ortamda kimlik doğrulamayı, taşıma güvenliğini, kiracı kapsamını ya da
denetim politikasını kapatıyor. Temel dosyayı değil, her bakımlı dağıtımın son ayarını çiz.

### İş yükü sınırları arasında sır ifşası

Sırlar günlüklere, çökme raporlarına, süreç argümanlarına, ortak ortama, geniş birimlere, derleme çıktılarına, servis
keşfine ya da başka bir iş yükünün veya kiracının erişebildiği okuma API'lerine giriyor.

### Kimlik bilgisi yenileme ve kesinti geri düşüşü

Bir iş yükü kimlik bilgisini bağlama, yenileme, döndürme ya da iptal etme başarısızlığı bayat kimlik bilgisini etkin
bırakıyor ya da uygulamanın daha az güvenilir bir kimlik kipini kabul etmesine yol açıyor.

### Nesne ve imzalı URL politikası karışıklığı

Kova/kap politikası, nesne anahtarları, CDN kökenleri ya da imzalı URL'ler aktörü, işlemi, nesne ad alanını, kitleyi ya
da süreyi bağlamıyor. Okumaların yanında listeleme/sürüm işlemlerini ve yazma yollarını da incele.

### Olay kaynağı kimlik karışıklığı

İşlev ya da worker, sağlayıcının imzaladığı zarfı, aboneliği/konuyu, hesabı, bölgeyi ve tekrar durumunu doğrulamadan olay
gövdesindeki alanlara kaynak kimliği olarak güveniyor.

### Kenar/çalışma zamanı sınırı uyuşmazlığı

Kenar ya da sunucusuz çalışma zamanı, köken çalışma zamanından farklı bir sır, API, dosya sistemi, yalıtım ya da kiracı
politikası varsayıyor ve kökene geri düşüş yetkiyi ya da önbellek davranışını değiştiriyor.

## Evrensel hamleler

- Her bakımlı ortamı çiz ve dış port, iş yükü kimliği, ağ eşleri, bağlanan sırlar ve bulut kaynaklarından bir matris
  çıkar. Farkların sahibi ya da politika açıklaması olmalı.
- Daha az güvenilir isteği, nesneyi, etiketi ya da olayı bulut politikasına kadar izle; son işlemi hangi iş yükü kimlik
  bilgisinin yaptığını ve onu hangi koşulun kapsaması gerektiğini göster.
- Normal dağıtım, göç, geri yükleme, düğüm bakımı, yük devri ve yerel/öykünücü yollarını karşılaştır; servis ağı, kabul,
  kimlik, sır ya da politika servisi erişilemezken davranışı incele.

## Doğrulama kuralları

1. Etkin kaynak yolu ve etkili dağıtım nesnesini belirle; yoksa `dogrulama-gerekli` yaz ve hangi çizilmiş manifestin ya
   da sahibin gözleyeceği bağlantının eksik olduğunu söyle.
2. Daha az güvenilir çağıranı/iş yükünü, bulut ya da uygulama kimliğini, denetlenebilir seçiciyi, etkilenen kaynağı ve
   yetkisiz işlemi ya da ifşayı adlandır.
3. Sabitlenen sürümde sağlayıcı ve orkestratör varsayılanlarını doğrula. Herkese açık IP, erişilebilir üst veri servisi,
   gevşek güvenlik duvarı ya da eksik kabul bağlantısı varsayma.
4. Yerel doğrulama şablon çizebilir, politika değerlendirebilir, yalıtılmış fikstürde konteyner/kullanıcı ad alanlarını
   inceleyebilir ya da sahte kimliklerle öykünücü çalıştırabilir. Canlı uçları yoklama, ortak bulut kaynaklarını değiştirme.
5. `dogrulandi` yalnız tam etkin kaynak izi ve somut sınır sonucuyla.
