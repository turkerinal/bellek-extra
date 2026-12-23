# Saldırı sınıfları (çekirdek)

Kaynak öncelikli denetimde avcılara verilen sınıf blokları. `guvenlik denetim istem` bu dosyadan bloğu
**olduğu gibi** kopyalar; blok kimliği `saldiri-siniflari.md#<başlık>` biçimindedir (başlık metni aynen).
Uyarlama: Cloudflare security-audit-skill (MIT), bkz. `UCUNCU-TARAF.md`.

Her sınıf için ortak ölçüt: sınıf bir arama yönüdür, bulgu değildir. Aday ancak somut bir alt güvenli aktör,
kabul edilen girdi, aşılan denetim, etkilenen kaynak ve gözlenen sonuç gösterilince ortaya çıkar. Hedef uygulamaya
özgü alan eklerini (`alan/*.md`) birim haritası seçtiyse onlarla birlikte kullan.

### Enjeksiyon

Güvenilmeyen girdiyi giriş noktasından tehlikeli hedefe (sink) kadar izle. Tehlikeli hedef uygulamaya göre değişir:

- Web: SQL sorgusu, HTML çıktısı, kabuk komutu, şablon motoru, dosya yolu, HTTP yönlendirmesi, serileştirme çözme.
- Kütüphane: çağıranın verisini doğrulamadan işleyen her işlev (tampon, ayrıştırıcı, biçim dizesi).
- CLI: kabuk komutu kurma, dosya yolu, ortam değişkeni enterpolasyonu.
- Servis: sorgu kurma, ileti serileştirme, günlük enjeksiyonu, LDAP/XPath.
- Tarayıcı tarafı: DOM XSS, prototip kirliliği, `postMessage` köken güveni (`alan/istemci.md`).

Doğrudan yolda durma. Dolaylı enjeksiyonu ara: güvenle saklanan veri başka kodda tehlikeli bağlamda kullanılır.
Değer yanında alan adı, anahtar, başlık ve üst veriden gelen enjeksiyonu; ikincil sistemlere (günlük, önbellek,
arama dizini, analitik) giden enjeksiyonu da ara.

### Erişim denetimi

Çağıranın yetkisi dışında iş yapamadığını doğrula. Denetimin varlığına değil, **doğru** kaynak için **doğru**
izni **doğru** mekanizmayla denetlediğine bak:

- Aynı durum değişikliğine daha zayıf izin denetleyen başka bir yol var mı?
- İstek gövdesindeki bir alan, izin sisteminin kısıtladığını ezebiliyor mu (toplu atama)?
- Kimlik doğrulayıp yetkilendirmeyi unutan uç nokta var mı?
- Aynı kaynağa tutarsız denetimli birden çok erişim yolu var mı?
- Toplu, dışa aktarma ve içe aktarma işlemleri öğe başına izni uyguluyor mu?

Karmaşık erişim modelinde kimlik atlatma ile yetkilendirme mantığını ayrı avcılara böl.

### Kaynak ve dosya işleme

- Yol geçişi (izinli dizin dışına okuma/yazma): sembolik bağlar, kodlanmış diziler, boş bayt dahil.
- SSRF (uygulamaya saldırganın URL'sini getirtmek): yönlendirme, DNS yeniden bağlama, URL ayrıştırıcı farkları dahil.
- Güvensiz serileştirme çözme, arşiv açma (zip slip), geçici dosya işleme.
- Bellek güvenliği (uygunsa): taşma, serbest bırakma sonrası kullanım, tamsayı taşması (`alan/bellek-guvenligi.md`).
- Dosya işlemlerinde yarış (denetim ile kullanım arası TOCTOU).

### Kriptografi ve sırlar

- Güvenlik açısından kritik değerlerde (belirteç, anahtar, nonce) zayıf rastgelelik.
- Koda gömülü sır; günlükte, hata iletisinde, URL'de ya da istemciye dönen yanıtta sır.
- Bozuk anahtar türetme, eksik HMAC doğrulaması, nonce tekrarı.
- Sır karşılaştırmasında zamanlama yan kanalı.
- Yanlış ilkel kullanımı (ECB, kimlik doğrulamasız şifreleme, sabit IV).
- Kripto işlemi başarısız olunca ne olur? Hata yolu kriptosuz çalışmaya düşüyor mu?

### İş mantığı

Hazır araçların bulamadığı ama etkisi yüksek mantık hatalarını elle ara. Her ana iş akışı için:

- **Durum makinesi ihlali:** adım atlanabiliyor mu, geri gidilebiliyor mu, tamamlanmış akış tekrar oynatılabiliyor mu?
  3 adımın 2.'si başarısız olursa 1. geri alınıyor mu?
- **İş etkili yarış:** çift harcama, çift onay, kayıp güncelleme; atomik olmayan denetle-sonra-yap işlemleri.
- **Sayı/miktar oynama:** negatif, sıfır, taşma, hassasiyet kaybı, dize-sayı dönüşümü.
- **Örtük güven varsayımı:** "girişte doğruladık" denen depo/ayar/eklenti verisini başka bir yol yazmış olabilir mi?
- **Zamana bağlı mantık:** süre dolumu, zamanlama, hız penceresi, saat kayması, sınır anları, saat dilimi farkları.
- **Varsayılan ve geri düşüş:** ayar yokken, özellik bayrağı kapalıyken, bağımlılık erişilemezken, göç ortasındayken
  güvenlik duruşu ne?

### Özellik kötüye kullanımı ve veri sızıntısı

Meşru özelliklerin amaç dışı kullanımı; yalnız kodda değil tasarımda da hata ara:

- **Dışa aktarma/yedek ile sızdırma:** düşük yetkili kullanıcı kendi erişiminin üstündeki veriyi, silinmiş/taslak/özel
  içeriği ya da başkasının verisini içeren dışa aktarma tetikleyebiliyor mu?
- **İçe aktarma/geri yükleme ile enjeksiyon:** mevcut veriyi ezebiliyor, normal doğrulamayı atlayabiliyor, yazma izni
  olmayan koleksiyona kayıt sokabiliyor mu?
- **Arama/süzgeç/sıralama kâhini:** erişilemeyen içeriğin varlığı, gizli alanların değeri sonuç sırası ya da sayısıyla
  ortaya çıkıyor mu?
- **Yan etkiyle numaralandırma:** "yok" ile "erişim yok" farklı hata, süre, boyut ya da durum kodu veriyor mu?
- **Önizleme/taslak sızıntısı:** önizleme belirteci tek öğeye mi bağlı? Taslak arama, RSS, site haritası, listeleme
  uçlarından görünüyor mu? Önbellek başlıkları özel içeriği herkese açık sundurabiliyor mu?
- **Bildirim/webhook ile SSRF:** kullanıcı sunucunun çağıracağı bir URL belirleyebiliyor mu; iç ağa karşı ve
  yönlendirmeden sonra doğrulanıyor mu?

### Zincirleme açıklar ve güven sınırları

Tek başına izinli ya da sınırlı davranış, başka bir bileşen daha güçlü bir garantiye dayanınca açığa dönüşebilir:

- **Çok adımlı sınır hatası:** düşük yetkili aktörün okuyup yazabildiğini, çağırabildiğini ve saklayabildiğini çıkar;
  yalnız somut çıktıları sonraki güven kararlarına bağla. Her ön koşulu doğrula, aşağı akış etkisini varsayma.
- **Bileşenler arası güven boşluğu:** A girdiyi doğrulayıp B'ye geçiriyor. A'nın verdiği garantiyi B'nin varsaydığıyla
  karşılaştır: kırpma, tür zorlaması, normalleştirme, kiracı kapsamı, eklenti erişimi.
- **İkinci derece kullanım:** saklanırken güvenli veri sonra tehlikeli bağlamda kullanılır (alan adı JSON yolu olur,
  kısa ad dosya yolu olur, kaçışlı metin ham çizilir, saklanan dize URL/regex/şablon/politika olur).
- **Kapsam ve yetenek büyümesi:** belirteç, API anahtarı, eklenti, OAuth, MCP ya da yapay zekâ yetenekleri devir,
  yenileme, önbellek, rol değişikliği ya da birleştirme sonrası genişliyor mu? Sonuç aktörün sahip olmaması gereken
  somut işlemi adlandır.
- **Zamanlama ve sıra:** kurulum, göç, yumuşak silme, iptal/önbellek süresi, denetle/kullan pencereleri.
- **Geri alma ve kurtarma:** geri silme, geri yükleme, sürüm geri alma ve iptal güncel sahiplik, doğrulama ve
  yetkilendirmeyi uyguluyor mu?

### Joker

Sana kategori verilmedi. Atanan sınıfların dışında kalan açıkları bul. Sıkıcı ya da güvenlikle ilgisiz görünen kodu oku;
yarım kalmış, deneysel, uyumluluk ve geri düşüş özelliklerini izle; ama aynı somut sınır ve doğrulama ölçütünü koru.

- Kod tabanındaki en tuhaf kod ne? Neden var? Kötüye kullanılırsa ne olur?
- Yarım, deneysel ya da sonradan eklenmiş hisseden özellikler (en az gözden geçirilenler) hangileri?
- API'yi ön yüzün hiç kullanmadığı biçimde kullanınca ne olur? Arayüz kısıtlar, API kısıtlamaz.
- Belgelenmemiş uç nokta, parametre, başlık ya da özellik var mı? Yönlendirici kaydına, ara katmana, ayara bak.
- Birlikte çalışmak üzere tasarlanmamış özellikleri karıştırınca ne olur (yerelleştirme + önizleme + önbellek;
  içe aktarma + eklenti + webhook; OAuth + kimliğe bürünme + API anahtarı)?
- Git geçmişi: geri alınmış güvenlik düzeltmesi, yoruma alınmış yetki denetimi, işlenip silinmiş sır.
- Geçerli hesabın hangi eylemi başkalarını, ortak bütünlüğü, erişilebilirliği ya da işletmecinin maliyetini etkiler?
- Geri alınamaz ya da ek onay isteyen işlemler yetkiyi son aktöre, eyleme ve kaynağa bağlıyor mu?
- Kod ortam hakkında ne varsayıyor (veritabanı yerel, saat doğru, DNS güvenilir, dosya sistemi büyük/küçük harf duyarlı)?
- Testler neyi **test etmiyor**? Geliştiricinin düşündüğü uç durumlarla düşünmediklerini karşılaştır.

Atanan kapsam içinde tuhaflığı, değişmez netleşene dek izle. "Bu güvenli çünkü…" yorumunu doğrula; `temp`, `hack`,
`legacy` adlı değişkenleri dikkatle oku.

### Bariz şeyler

Öteki avcılar ince hataları arar; bu avcı herkesin "biri bakmıştır" dediği temel açıklıkları denetler. Yaratıcı
olması gerekmez; eksiksiz ve harfiyen olmalı. Her maddeyi denetle, her sonucu yaz:

- Kaynakta gömülü parola, API anahtarı, belirteç, sır var mı (`password`, `secret`, `apikey`, `token`, `Bearer`,
  `-----BEGIN`, yaygın varsayılan parolalar)?
- Güvenliğe değinen TODO/FIXME/HACK/XXX yorumları (`TODO: yetki ekle`, `FIXME: girdiyi doğrula`)?
- Hata ayıklama/geliştirme kipi doğru kapalı mı; ortam değişkeni, sorgu parametresi ya da başlıkla açılabiliyor mu?
- Üretimde çalışan test/örnek/tohum kimlik bilgisi var mı?
- Korumasız `/debug`, `/admin`, `/test`, `/status`, `/health`, `/metrics`, `/env`, `/.env`, `/config` uçları?
- Depoya işlenmiş `.env`, `credentials.json`, `*.pem`, `*.key` var mı? `.gitignore` sırları ve yerel ayarı kapsıyor mu?
- Bağımlılıklar sabitlenmiş mi; kilit dosyasında bilinen CVE var mı (`guvenlik kod` çıktısına bak)?
- Dinamik girdili `eval()`, `exec()`, `child_process`, `Function()`, `vm.runInContext`, `import()`?
- CORS `*` ya da gevşek mi; `Access-Control-Allow-Credentials` joker kökenle birlikte mi?
- Çerezlerde `HttpOnly`, `Secure`, `SameSite` eksik mi?
- Açık yönlendirme (`redirect`, `return`, `next`, `url`, `goto`, `continue` parametreleri doğrulamasız yönlendirmeye)?
- TLS zorunlu mu; yalnız HTTP uç var mı?
- Üretim hata yanıtı yığın izi, iç yol ya da SQL hatası döndürüyor mu?

**Önemli:** bu avcının her bulgusu tam kod yolunu doğrulamalıdır. `HttpOnly` eksikse çerezin hassas veri taşıyıp
taşımadığına ve JS'nin onu tasarım gereği okuyup okumadığına bak. Bir bayrak bulgu değildir; etkiyi izle.
