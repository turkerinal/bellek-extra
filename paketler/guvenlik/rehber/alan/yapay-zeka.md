# Alan eki: yapay zekâ, LLM ve ajanlar

Uyarlama: Cloudflare security-audit-skill (MIT), bkz. `UCUNCU-TARAF.md`.

## Ne zaman

Bir dil modeli güvenliğe duyarlı bir karara katılıyorsa: sohbet botu, asistan, RAG, kalıcı ajan belleği,
araç çağıran ajan döngüsü, MCP sunucu/istemcisi, güvenilmeyen girdiden istem kuran ya da model çıktısına göre
eylem yapan kod. Önemli akış: *güvenilmeyen içerik → model ya da bellek → yetenek, yetki ya da hedef (sink)*.
`saldiri-siniflari.md` yerine değil, onunla birlikte kullan.

## Temel disiplin

- İstem enjeksiyonu tek başına bulgu değildir. Kod düzeyinde bir sınır hatası gerekir: içerik başka bir aktörün
  bağlamına ulaşır, istekte bulunanın sahip olmadığı yetkiyi çağırır, okuyamayacağı veriyi açığa çıkarır ya da
  doğrudan erişemeyeceği bir hedefi sürer.
- Model çıktısı, bellek, araç açıklamaları ve MCP yanıtları güvenilmeyen girdidir. Yetki veren, çıktıya güvenen,
  kalıcı durum yazan ya da hedefi besleyen kodu göster.
- Koruma istemi (guardrail prompt) güvenlik sınırı değildir. Yalnız deterministik denetim, kaynağa bağlı yetkilendirme,
  yalıtım, bağlama ve kısıtlı kimlik bilgisi sayılır.
- Saldırganı, etkilenen aktörü, etkin yürütme kimliğini, kaynağı, tam eylemi, kullanılan yetkiyi ve gözlenebilir etkiyi
  söyle. İstekte bulunanın kendi yetkisini bilerek kullanması, onu bir modelin yürütmesi yüzünden devir hatası olmaz.
- Yetkilendirme ile eylem bağlama ayrı denetimlerdir. Saldırgan içeriği, etkilenen aktörün geçerli yetkisiyle onun
  istemediği ya da onaylamadığı bir eylemi yaptırıyorsa bu eylem bağlama hatasıdır.
- `dogrulandi` yalnız kaynak kanıtı ve sınırlı yerel doğrulama sınırı ve sonucu gösterince; sağlayıcı, dağıtım, model,
  çizici ya da kimlik davranışı yerelde gözlenemiyorsa `dogrulama-gerekli`.

## Sınıflar

### Getirilen içerikle dolaylı enjeksiyon

Saldırgan RAG belgesi, dizinlenen sayfa, dosya, e-posta, konu gövdesi, araç yanıtı ya da üst veri yazabiliyor ve bu
başka bir aktörün model bağlamına giriyor. Her kaynağa kimin yazabildiğini, getirmenin nasıl kapsandığını, hangi
oturumun tükettiğini ve orada hangi yeteneğin açıldığını izle. Yalıtım, kaynak yetkilendirmesi ve tüketen aktörün
niyetine bağlamayı ayrı ayrı denetle. Hata ikna edici metin değil, eksik deterministik denetimdir.

### Oturumlar ya da kiracılar arası bağlam sızması

Konuşma geçmişi, gömmeler, getirme sonuçları ya da istem önbellekleri çok geniş anahtarla tutuluyor. Kiracı ve ACL
süzgecini sorgunun kendisinde ve her önbellek anahtarında doğrula. Nesnede kiracı alanı olması, başka bir sorgu,
ortak önbellek ya da toplu yol onu atlıyorsa yalıtım değildir.

### Kalıcı bellek zehirleme

Saldırgan içeriği ya da model özetleri, sonra başka bir görevi, kullanıcıyı ya da ayrıcalıklı oturumu şekillendiren
belleğe yazılıyor. Belleği kimin oluşturup güncelleyip birleştirip silebildiğine, kökenine ve kiracı kapsamına, düşük
güvenli gözlemlerin kalıcı talimata dönüşüp dönüşmediğine bak. Kullanıcının bilerek kaydettiği ve yalnız kendi izinli
isteklerinde kullanılan bellek sınır aşımı değildir.

### İstem rolü ve köken karışıklığı

İstem kurulumu güvenilmeyen metnin sistem iletisi, önceki tur, araç sonucu, politika ya da bellek kaydı gibi
görünmesine izin veriyor. Dize birleştirme, türsüz geçmiş, çağıranın denetlediği rol alanları ve köken etiketini
kaybettiren serileştirme turlarına bak. Sahte kökenin deterministik bir güven kararını değiştirdiğini göster.

### Araç argümanıyla aşağı akış hedefine enjeksiyon

Model üretimi argümanlar işleyicide doğrulanmadan SQL, kabuk, dosya, URL getirme ya da ayrıcalıklı API'ye ulaşıyor.
Araç şemasını girdi ayrıştırması say ve her alanı çözülmüş çağrıdan hedefe izle. Yapılandırılmış çıktı biçimi daraltır;
yetkilendirme, güvenli yol, güvenli URL ya da sorgu anlamı sağlamaz.

### Aşırı yetki ve şaşırmış vekil

Ajan servis kimliği ya da geniş kimlik bilgisi kullanıyor; araç işleyicisi isteyen aktörün adı geçen kaynak üzerindeki
iznini yeniden denetlemiyor. Etkin kimliği ve çağıranın aynı işlemi normal ürün arayüzünden yapıp yapamayacağını doğrula.
Kullanıcı başına sorgu kapsamı uygulanan ortak kimlik bilgisi hata değildir.

### Eylem onayı ve onay bağlama

Kullanıcı tarif edilen bir eylemi onaylıyor ama yürütme değişmiş argüman, başka kaynak, başka aktör ya da sonraki bir
model turunu kullanabiliyor. Onayın normalleştirilmiş araç adını, tam argüman nesnesini, isteyeni, hedefi, tutarı,
süreyi ve toplu üyeliği bağladığını denetle. Yeniden deneme ve sürdürülen oturumlarda onay değişmiş ya da yinelenen yan
etkiyi yetkilendirmemeli.

### Araç şeması ile dağıtıcı uyuşmazlığı

Şema takma ad, fazladan alan, yinelenen anahtar, zorlama, iç içe serbest nesne ya da aralık dışı değer kabul ediyor ve
dağıtıcı ya da işleyici bunları farklı yorumluyor. Şema doğrulamasını, kanonikleştirmeyi, üretilmiş bağlamaları ve
işleyici varsayılanlarını karşılaştır.

### Sınırsız devredilmiş eylem döngüleri

Sınırlı bir istek, istek başına bütçe, eylem başına yetki, iptal ya da tekillik denetimi olmadan tekrar tekrar harcama,
gönderme ya da değişiklik kuyruğa sokabiliyor. Ortak maliyet, kota, başka kullanıcılar ya da kalıcı durum üzerindeki
etkiyi göster. Servisi tüketerek değil, kod düzeyinde hesapla ve yerelde sınırlı bir döngüyle doğrula.

### Alt ajan ve MCP güven mirası

Devredilen görev en az yetki yerine bütün oturumu, kimlik bilgilerini, belleği ya da yetenekleri alıyor. Her çağrıya
taşınan aktörü ve kiracıyı, yetenek daraltmayı, kimlik bilgisinin hedef kitlesini ve dönen sonucun güvenilmeyen girdi
sayılıp sayılmadığını denetle.

### MCP sunucu ve araç kimliği karışıklığı

Çağrılar ya da sonuçlar kimliği doğrulanmış bağlantı ve bekleyen istek yerine saldırganın etkileyebildiği sunucu adı,
araç adı, istek kimliği, kaynak URI'si ya da modelin seçtiği takma adla yönlendiriliyor. İki sunucunun aynı aracı
sahiplenip sahiplenemediğine, yeniden bağlanmanın bağlamayı değiştirip değiştirmediğine bak.

### Politika olarak MCP üst verisi ve şeması

MCP eşinin sağladığı araç açıklaması, kaynak üst verisi, istem ya da şema politika veya yetki olarak güveniliyor.
Bunlar modeli yönlendirebilir ama yetenek veremez. Üst veri çeliştiğinde de yetkili kalan deterministik izin listesini,
sunucu kimlik denetimini ve işleyici yetkilendirmesini bul.

### Güvensiz çıktı çizimi

Model çıktısı gereken kodlama ve politika olmadan HTML, Markdown, şablon, URL ya da komut hedefine ulaşıyor. Tarayıcı
çiziminde otomatik yüklenen kaynakları ve CSP/temizlemeyi `alan/istemci.md` ile denetle; depo dışındaki çizici
davranışı adayı `dogrulama-gerekli` yapar.

### Hassas bağlamın çıkarılması

Kurulan bağlam kimlik bilgisi, başka kullanıcının verisi, özel kaynak ya da kendisi erişim veren politika değerleri
içeriyor ve kullanıcının etkilediği çıktı bunları açığa çıkarıyor. Veri sınırını aşmayan genel talimatların ifşası
bulgu değildir.

## Evrensel hamleler

- Önce dört harita çiz: her yürütme kimliği, her yetenek, yazılabilir her bağlam ya da bellek kaynağı ve her çıktı
  hedefi. Sonra baştaki aktörü sondaki yetkiye bağla.
- Yan etkili araçlardan başla; dağıtıcı, şema, onay, model bağlamı, getirme ve alım boyunca geriye yürü. Kalıcı bellek
  okumalarından başla ve her yazarı izle.
- Aynı eylem için doğrudan, kuyruklu, yeniden deneme, sürdürme, toplu ve devredilmiş yolları karşılaştır. En güçlü
  kapı, argümanlar kesinleştikten sonra ve her yan etkiden önce uygulanmalı.

## Doğrulama kuralları

1. Aşılan sınırı ve gözlenebilir sonucu adlandır: saldırgan, etkilenen aktör ya da ortak kaynak, yürütme kimliği,
   hedef ve yetkisiz ya da istenmemiş eylem veya ifşa.
2. Şaşırmış vekil iddiasında aracın isteyen+kaynak yetkilendirmesi yapmadığını ve saldırganın aynı eylemi normal yoldan
   yapamadığını kanıtla. Eylem bağlamada ise saldırgan içeriğinin, etkilenen aktörün istemediği bir eylemi onun yetkisiyle
   yaptırdığını kanıtla; genel geçerli yetki niyeti kanıtlamaz.
3. Bellek ya da getirme iddiasında hem saldırganın yazmasını hem sonraki aktörler arası okumayı ya da ayrıcalıklı kararı
   göster. Tüketicisi olmayan ortak kayıt yetmez.
4. Eylem bağlamada onaylanan normalleştirilmiş nesneyi işleyicinin kullandığıyla karşılaştır; yerelde gözlenebilir
   istenmemiş eylemi, zararlı yürütmeye uzatmadan doğrula.
5. MCP kimliğinde kimliği doğrulanmış bağlantıyı, istek eşlemesini, araç ad alanını ve etkin kimlik bilgisini doğrula;
   dış sunucu kimliği ya da dağıtım yönlendirmesi gerekiyorsa `dogrulama-gerekli`.
6. `dogrulandi` yalnız tam kaynak iziyle ve anlamlı sonuçla; `dogrulama-gerekli` belirli bir çözülmemiş sınır olgusu ve
   onu çözecek sınırlı yerel ya da sahibin gözleyeceği denetimle.
