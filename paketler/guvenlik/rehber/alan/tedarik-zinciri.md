# Alan eki: tedarik zinciri ve yayın

Uyarlama: Cloudflare security-audit-skill (MIT), bkz. `UCUNCU-TARAF.md`.

## Ne zaman

Hedef bağımlılık çözüyorsa, güvenilmeyen katkılardan derliyorsa, CI çalıştırıyorsa, yayın çıktısı üretiyor, imzalıyor
ya da yükseltiyorsa, eklenti yüklüyorsa ya da kurulu yazılımı güncelliyorsa. Kaynak ve bağımlılıktan kullanıcının
çalıştırdığı çıktıya kadarki güven devirlerini kapsar. Yerel ikili yükleyici kusurları için `alan/bellek-guvenligi.md`,
çalışma zamanı iş yükü yetkisi için `alan/bulut-dagitim.md`.

## Temel disiplin

- Değişebilir ya da bilinen açıklı bağımlılık tek başına bulgu değildir. Çözümlemeyi kimin etkileyebildiğini, hangi
  derlemenin tükettiğini ve ardından hangi yürütme ya da yayın sınırının geldiğini göster.
- Bütünlüğü her devirde izle: kaynak kimliği, çözülen girdiler, derleme işçisi, çıktı kimliği, test sonucu,
  imza/tasdik, yükseltme ve güncelleme tüketicisi.
- CI ayarı yetkilendirme kodudur. İş akışını hangi olayın tetiklediğini, kimin kodunun çalıştığını, hangi sır ve
  belirteçlerin bulunduğunu ve neyi yayımlayıp değiştirebildiğini belirle.
- Çıktıyla aynı güvenilmeyen yerden getirilen sağlama toplamı bağımsız bütünlük sağlamaz. Güvenilir kökü ve başarısızlık
  davranışını belirle.
- `dogrulandi` depodaki denetim akışı hatası ve sınırlı yerel doğrulamayla; dal koruması, barındırılan çalıştırıcı,
  kayıt defteri, imzalama servisi ya da üretim yükseltme olguları görünmüyorsa `dogrulama-gerekli`.

## Sınıflar

### Bağımlılık kaynağı ve ad alanı karışıklığı

Çözücü ayarı istenmeyen genel/özel ad alanını, yedek kayıt defterini, aynayı, depoyu ya da kaynak URL'sini seçebiliyor.
Paket adlarını, kaynak önceliğini, kilit dosyası ve sağlama kullanımını, alternatif derleme dosyalarını, platforma özgü
çözümlemeyi ve ilk kurulum ile güncelleme davranışını incele.

### Değişebilir ve bağlanmamış derleme girdileri

Derlemeler dalları, etiketleri, doğrulanmamış alt modülleri, indirilen araçları, üretilmiş varlıkları, uzak
içermeleri, sabitlenmemiş CI eylemlerini ya da içeriği gözden geçirilmeden değişebilen konteyner etiketlerini tüketiyor.
Daha az güvenilir bir yazar ve güvenilir derleme çıktısına giden yol gerekir.

### Üretilmiş kaynak ve kod üretimi kökeni

Şemalar, satıcı arşivleri, üretilmiş istemciler, yerelleştirme, belge örnekleri ya da ikili bloblar, kaynakla aynı
gözden geçirme ve bütünlük kapısından geçmeden yürütülebilir ya da gönderilen içerik üretiyor.

### Derleme bağlamına dahil etme

Sırlar, yerel ayar, depo üst verisi, test fikstürleri ya da geliştirici çıktıları, derleme bağlamı ve yok sayma kuralları
amaçlanan yayın girdilerini aştığı için pakete ya da imaja giriyor. Ortaya çıkan çıktının gerçek kimlik bilgisini, özel
veriyi ya da ayrıcalıklı ayarı açığa çıkardığını göster.

### Ayrıcalıklı iş akışında güvenilmeyen kod

Çekme isteği, konu yorumu, çatal, bağımlılık güncellemesi ya da dış olay; katkıcının kodunu korunan sırlar, yazma
belirteçleri, dağıtım yetkisi ya da güvenilir çalıştırıcıyla çalıştırıyor (`pull_request_target`, `workflow_run`).
Tetik türünü, çekilen ref'i, onay kapısını, ortam korumasını ve izin daraltmayı karşılaştır.

### İş akışı komut ve ifade karışıklığı

Saldırgan denetimli dal adları, commit iletileri, konu alanları, çıktı adları, matris değerleri ya da üretilmiş çıktı
kanonik doğrulama olmadan kabuk komutlarına, şablon ifadelerine (`${{ github.event.* }}`), yollara ya da ayrıcalıklı
iş akışı girdilerine giriyor.

### Önbellek, çıktı ve çalışma alanı güven karışımı

Daha az güvenilir bir iş, daha güvenilir bir işin sonra geri yükleyip çalıştırdığı ya da yayımladığı önbelleği,
çıktıyı, ortak çalışma alanını doldurabiliyor. Önbellek anahtarlarını ve ad alanlarını, çıktı üreticisi kimliğini,
özet bağlamayı ve yükseltmenin değişebilir adla yeniden çözüp çözmediğini incele.

### Otomasyon kimliğinin aşırı yetkisi

CI işleri gereken işlem, depo, ortam ya da süreden fazla izin alıyor ve güvenilmeyen iş girdileri etkilenen kaynağı
seçebiliyor. Yalnız en az yetki eksikliği sıkılaştırmadır; ulaşılabilir ayrıcalıklı eylem gerekir.

### Derlemeden yükseltmeye ikame

Testler, gözden geçirme, imza ve yayın aynı değişmez özete değil değişebilir etiketlere, dosya adlarına, kanallara ya da
çıktı kimliklerine atıf yapıyor.

### Yayın yetkilendirmesi ve imza politikası boşlukları

Yanlış iş akışından, depodan, daldan, ortamdan, anahtar rolünden ya da eşikten gelen yayın ya da imza kabul ediliyor.
Tasdik içindeki kimlik iddialarını ve tüketicinin yalnız geçerli imzayı değil bunları doğruladığını incele.

### Güncelleme üst verisi ve geri alma karışıklığı

Güncelleyici yük baytlarını doğruluyor ama sürüm, ürün, platform, kanal, hedef yol, süre ya da geri alma durumunu
doğrulamıyor ya da üst veri ile yükü farklı yetkili işlemlerden kabul ediyor.

### Eklenti ve uzantı güven genişlemesi

Uzantı paketi bildirdiği kapsamın ötesinde ana uygulama yetkisi kazanıyor, daha az güvenilir yayıncı başka bir
yayıncının kimliğini değiştirebiliyor ya da kurulum/güncelleme kancaları özgünlük ve yetenek denetiminden önce çalışıyor.
Aynı kullanıcının bilerek keyfi eklenti kurması ayrıcalık sınırı değildir.

## Evrensel hamleler

- Yayımlanan özetten ya da kurulu güncellemeden geriye; her kaynağa, üretilmiş girdiye, kimlik bilgisine, işçiye,
  önbelleğe, test sonucuna ve yetki kararına yürü.
- Güvenilmeyen ve korunan iş akışı olaylarını yan yana karşılaştır. Aralarındaki her kalıcı kanal geçişini işaretle;
  değişmez kimlik ve üretici güveni iste.
- İptal edilmiş anahtar, başarısız indirme, eksik tasdik, kısmi platform yayını, geri alma ve kayıt defteri kesintisi
  yollarını incele; başarısızlık politikası yayın bütünlüğünün parçasıdır.

## Doğrulama kuralları

1. Daha az güvenilir aktörü, denetlenebilir kaynağı/önbelleği/çıktıyı/üst veriyi, tüketen güvenilir işi ya da
   güncelleyiciyi ve ortaya çıkan yetkisiz yayını, kod dahil etmeyi, sır ifşasını ya da ayrıcalıklı yürütmeyi adlandır.
2. Kırık devirde çıktı kimliğini kanıtla; farklı değişebilir ad ya da bağlanmamış özet gerçek bir tüketiciye ulaşmalı.
3. Sabitlenen sürüm için paket yöneticisi, depo barındırıcısı, kayıt defteri ve imzalama varsayılanlarını doğrula;
   bilinmeyen barındırılan denetimler `dogrulama-gerekli` ister.
4. Yerel doğrulamayı sınırlı tut: zararsız fikstür deposu, sahte kimlik bilgisi işareti, yerel kayıt defteri/ayar ve
   üretim dışı çıktı ad alanı. Gerçek bir yayını yayımlama ya da değiştirme.
5. `dogrulandi` yalnız kaynakta görünen tam devir ve anlamlı sonuçla; `dogrulama-gerekli` için sahibin gözleyeceği kesin
   dal, çalıştırıcı, kayıt defteri, imza ya da dağıtım olgusunu yaz.
