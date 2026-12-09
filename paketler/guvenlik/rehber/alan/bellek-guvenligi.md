# Alan eki: bellek güvenliği ve ikili kod

Uyarlama: Cloudflare security-audit-skill (MIT), bkz. `UCUNCU-TARAF.md`.

## Ne zaman

C/C++, `unsafe` Rust, cgo/`unsafe` Go, çekirdek modülleri, ayrıştırıcı ve kod çözücüler, FFI, eşzamanlı çalışma
zamanları, ikili yükleyiciler, JIT'ler, gömülü yazılım.

## Temel disiplin

- Her sınırı ve ömrü saldırgan denetimli girdilerden ve bütün çağıranlardan yeniden türet. Tipik test vektörüne değil,
  kabul edilen en kötü duruma göre doğrula.
- Panik, temizleyici (sanitizer) bulgusu ya da çökme ancak gerçekçi güvenilmeyen girdi ona ulaşıyorsa kusur kanıtıdır.
  Yalnız bir etiketten bellek bozulması, kod yürütme ya da ortak erişilebilirlik etkisi çıkarma.
- Temizleyicili yerel koşum (harness), deterministik eşzamanlılık testleri, var olan fuzz hedefleri ve hata ayıklayıcıyla
  hata sınıflandırması kullan; hepsi `guvenlik kum` içinde. İhlal edilen değişmezi ve gözlenebilir etkiyi kanıtlayınca
  dur; bozulma sonrası teknik geliştirme.
- Assembly, JIT kodu, özel ayırıcılar, nesne içi erişimler ve yabancı kütüphaneler temizleyici kapsamından kaçabilir.
- `dogrulandi` kaynak kanıtı ve sınırlı yerel doğrulamayla; ABI, ayırıcı, mimari, özellik, dağıtım ya da erişim olguları
  bilinmiyorsa `dogrulama-gerekli`.

## Sınıflar

### Sınır dışı okuma ya da yazma

Uzunluk/indeks saldırgan denetiminde ve denetim eksik, yanlış ya da farklı birimde (bayt/öğe).

### Tamsayı taşması, alttan taşma, kırpma ve işaret

Boyut hesabı taşınca küçük ayırma ve büyük kopya; işaretli/işaretsiz karışıklığı; 64→32 bit kırpma.

### Birim ve işaretçi derinliği karışıklığı

Bayt ile öğe sayısı, karakter ile kod birimi, `sizeof(p)` ile `sizeof(*p)` karışıklığı.

### İlklendirilmemiş ya da kısmen ilklendirilmiş veri

Doldurma baytları, ilklendirilmemiş yığın değişkenleri ya da kısmen doldurulmuş yapılar dışarı sızıyor ya da kararı etkiliyor.

### Serbest bırakma sonrası kullanım, bayat görünüm ve çift serbest bırakma

Kapsayıcı büyürken eski işaretçi/dilim/yineleyici kullanılıyor; hata yolunda iki kez serbest bırakma.

### Tür karışıklığı ve geçersiz aşağı dönüşüm

Etiketli birleşimde etiket denetlenmeden okuma; `static_cast`/`transmute` ile yanlış tür.

### Referans sayımı ve sahiplik yarışları

Atomik olmayan referans sayacı, eşzamanlı serbest bırakma; `Send`/`Sync` sözleşme ihlali.

### Ortak durum yarışları ve TOCTOU

Kilitsiz paylaşılan durum, denetim ile kullanım arasında değişen dosya ya da bellek.

### Kilit sırası, kilitlenme ve açlık

Ters sırada alınan kilitler; güvenilmeyen girdinin kilit tutarken engelleyici işlem yaptırması.

### İşaretçi-uzunluk ve sahiplik sözleşmesi uyuşmazlığı (FFI)

FFI sınırında kimin serbest bırakacağı, uzunluğun bayt mı öğe mi olduğu, NUL sonlandırma beklentisi farklı.

### Yerleşim, hizalama ve enum uyuşmazlığı

İki dil arasında yapı yerleşimi, hizalama ya da enum ayırıcı değerleri farklı.

### Çözülme, istisna ve iş parçacığı yakınlığı ihlalleri

İstisna/panik FFI sınırından geçiyor; iş parçacığına bağlı nesne başka iş parçacığında kullanılıyor.

### Kütüphane, eklenti ve yürütülebilir arama sırası güveni

`LD_LIBRARY_PATH`, göreli `dlopen`, çalışma dizininden yükleme, PATH ile çağrılan yardımcı; saldırgan yazılabilir konum.

### Eksik yapıt kimliği ya da imza bağlama

Yüklenen eklenti ya da ikili için kimlik/imza doğrulaması yok ya da yükleme sonrası yapılıyor.

### Bozuk ikili üst veri ve yer değiştirme işleme

ELF/PE/Mach-O, font, resim ya da arşiv üstbilgilerindeki sayılara ve uzaklıklara doğrulamasız güven.

### JIT ve üretilmiş kod tutarlılığı

Optimizasyon sonrası sınır denetimi kaldırılıyor; W^X ihlali; önbellek geçersizleştirme hatası.

### Boşaltma, yeniden yükleme ve sökme güvenliği

Eklenti boşaltılırken geri çağırmalar kayıtlı kalıyor; kapanışta yarış.

### Kullanıcı kopyası sınırları ve tekrarlı okumalar (çekirdek)

Kullanıcı belleğinden iki kez okuma (double fetch), `copy_from_user` uzunluk denetimi eksikliği.

### Ayrıcalıklı nesne yaşam döngüsü ve dağıtım tutarlılığı

ioctl/syscall işleyicilerinde nesne ömrü, referans sayımı ve yetki denetimi yolları tutarsız.

### Yetersiz yetkilendirilmiş güçlü arayüzler

Güçlü bir ioctl, sysfs/procfs girdisi ya da aygıt düğümü yetenek (capability) denetimi olmadan açık.

## Evrensel hamleler

- Düzeltmeleri ve kopyalanmış yolları aynı kaynaktan hedefe biçimi için denetle. Bir çağırandaki, mimarideki, protokol
  rolündeki, özellik bayrağındaki ya da uyumluluk yolundaki denetim kardeşlerini korumaz.
- Her ayrıştırıcı ya da FFI sınırı için tablo kur: kabul edilen uzunluk/tür, denetlenen gösterim, ayırma sahibi, tüketici,
  iş parçacığı ve sökme. Yerel bulguların çoğu bu tablodaki bir uyuşmazlıktır.
- Var olan derlemleri ve yerelde üretilen küçük sınır fikstürlerini kullan. Tam temizleyici/çalışma zamanı çıktısını ve
  tetikleyen girdi özelliğini kaydet; büyük kaynak tüketiminden ve canlı hedeften kaçın.

## Doğrulama kuralları

1. Güvenilmeyen girdinin kusurlu koda ulaştığını giriş noktasından izle.
2. Temizleyici ya da çalışma zamanı çıktısını `guvenlik kum --kanit` ile kanıt olarak sakla.
3. Etkiyi gözlenenle sınırla: okuma taşması bilgi ifşası olabilir, kod yürütme iddiası ayrıca kanıt ister.
4. ABI, ayırıcı, mimari ya da derleme bayrağı belirleyiciyse ve görünmüyorsa `dogrulama-gerekli`.
5. Sömürü geliştirme; ihlal edilen değişmez gösterilince dur.
