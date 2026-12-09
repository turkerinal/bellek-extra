# Rehber: kaynak öncelikli güvenlik denetimi (`guvenlik denetim`)

Araç taraması (`guvenlik kod`) bilinen kalıpları bulur. Denetim ise ajanların kodu okuyup **güven sınırı ihlali**
aradığı, her adayı onu bulmayan taze bir ajana çürütmeye çalıştırdığı ve kapsamayı defterde tuttuğu iş akışıdır.
Paket bu akışın deterministik kısmını üstlenir: keşif, kapsama defteri, istem kurma, sözleşme doğrulama, bağımsızlık
denetimi, rapor. Düşünen kısım (okuma, avlama, çürütme) senin ve alt ajanlarının işidir.
Uyarlama: Cloudflare security-audit-skill (MIT), bkz. `UCUNCU-TARAF.md`.

## Kip seçimi

- **Rehberlik kipi (varsayılan):** güvenlik sorusu, odaklı inceleme, tek bulgunun araştırılması. Yalnız ilgili
  `saldiri-siniflari.md` / `alan/*.md` bölümünü oku; denetim koşusu başlatma, dosya üretme.
- **Tam denetim kipi:** kullanıcı açıkça "kod tabanını denetle", "pentest yap", "kapsamlı/uçtan uca inceleme" ya da
  rapor dosyası isterse. İstek iki yöne de okunabiliyorsa tek bir soru sor.

## Profiller

- `hizli`: tek alt sistem kimliği, tek avcı dalgası, ardından tam bir eleştirmen; her adaya tek taze doğrulayıcı
  (aday ve son doğrulama birleşik). Eleştirmenin önerileri `ertelendi` olur. Rapor kendini kısmi geçiş olarak tanıtır.
- `standart` (varsayılan): her alt sistem ayrı; dalga sonrası eleştirmen + ayrı bir son temiz eleştirmen; aday ve son
  doğrulama ayrı taze ajanlar.
- `derin`: standart + kaynak aynı kalmış önceki kapsamaya ikinci bağımsız geçiş (eleştirmenden iste).

Profil genişliği değiştirir, kanıt çıtasını asla. Kapsamlı (`--yol`) koşu kapsam dışını `kapsam_disi` tutar.

## Akış

1. **Başlat:** `guvenlik denetim baslat <dizin> [--profil ..] [--yol alt/yol] [--butce N]`
   Kaynak ref'i ve kirli çalışma ağacını kaydeder, deterministik keşfi (`kesif.json`: diller, alt sistemler, yüzey
   ipuçları, riskli çağrılar, önerilen alan ekleri) çıkarır, `mimari.md` iskeletini ve kapsama defterini tohumlar.
   Aynı hedefin önceki denetimi varsa onu okur: kaynağı değişmeyen doğrulanmış kayıtları yeniden doğrulamaya taşır,
   değişenleri yeniden doğrulama birimi yapar, ertelenmiş/engellenmiş birimleri güncel işe çevirir.
2. **Keşif:** 2-4 salt okur alt ajanla (ürün/yığın; aktörler ve yetki denetimleri; giriş yüzeyleri ve hedefler;
   yerel yürütme ve dağıtım görünürlüğü) kodu oku. Hiçbiri dosya yazmaz; sonuçları sen `mimari.md`'ye işlersin
   (≤ ~1000 sözcük: aktörler, korunan kaynaklar, yığın, giriş yüzeyleri, güven sınırları, en güçlü denetim, başlangıç
   yolları, önceki boşluklar).
3. **Defteri ayarla:** uymayan tohum birimlerini gerekçeyle kapat (`guvenlik denetim birim <id> --durum uygulanamaz
   --neden ".."`); keşfin bulduğu somut yüzey × sınır birimlerini ekle (`guvenlik denetim birim-ekle <dosya.json>`).
   Alan ekini bağımlılık adı geçti diye değil, ekin "Ne zaman" bölümündeki güven sınırı bulunduğu için seç.
4. **Av dalgası:** birimleri önceliğe göre ata (kimliksiz/en düşük güvenli yüzey önce; en değerli kaynağı koruyan
   sınır; önceki boşluklar ve değişen kaynak; bu hedef türünde verimli sınıflar):
   `guvenlik denetim ata --ajan avci-1 <id>...` → `guvenlik denetim istem avci --ajan avci-1` istem dosyasının
   yolunu verir → alt ajana "şu dosyayı oku ve uygula" de → dönen JSON'u dosyaya kaydet →
   `guvenlik denetim isle <dosya>`. Bozuk sonuç reddedilir; birimi `ata --yeniden` ile başka taze ajana ver.
5. **Eleştirmen:** her dalgadan sonra taze bir eleştirmen (`istem elestirmen --ajan e-1` → `elestirmen <dosya>`).
   Kabul edilen eksik birimler ve yeniden atamalar yeni dalgaya girer. Standart/derinde temiz dalga sonrası
   eleştirmeni ayrı bir son temiz eleştirmen izlemeli.
6. **Aday doğrulama:** her aday için onu bulmayan taze bir doğrulayıcı (`istem dogrulayici <parmak-izi> --ajan d-1`
   → `karar <dosya>`). Araç bağımsızlığı denetler: avcı kendi adayına karar veremez.
7. **Son doğrulama:** her `dogrulandi` ve `dogrulama-gerekli` kayıt için başka bir taze ajan (`istem son <parmak-izi>
   --ajan s-1` → `karar <dosya>`). Esaslı değişiklik yeni bir taze doğrulayıcı ister.
8. **Doğrula ve raporla:** `guvenlik denetim dogrula` (defter + kayıtlar; satır numaraları hedefte gerçekten var mı)
   → `guvenlik denetim rapor`. Rapor ancak iki uç durumdan birinde biter: her şey tamam ve doğrulayıcılar temiz,
   ya da koşu `eksik` ve nedeni raporun başında.
9. Doğrulanmış bulgular ortak bulgu biçimine de yazılır: `guvenlik bulgular`, `duzelt`, `bellege`, `isaretle`
   bunlarla da çalışır.

Alt ajan yoksa (tek ajanlı CLI) bağımsızlık sağlanamaz: koşuyu `hizli` profilde yürüt, adayları kendin
doğrulama; `dogrulama-gerekli` bırak ve raporda bağımsız doğrulamanın eksik olduğunu yaz.

## Yürütme güvenliği

- Kaynak incelemesi salt okurdur. Hedefin denetlediği her derleme/test/süreç yalnız `guvenlik kum` içinde
  (`bwrap`: ağ yok, boş ortam, hedef salt okunur, yalnız ajan çalışma dizinine yazma, CPU/bellek/süreç/dosya/süre
  sınırları). Kum yoksa çalıştırma: aday `dogrulama-gerekli`, engel "işletim sistemi kumu yok".
- Kanıt dosyası yalnız `guvenlik kum --kanit <göreli-yol>` ile aktarılır (sembolik bağ, FIFO, aygıt, sabit bağlı ya da
  sınırı aşan dosya reddedilir). Çalışma dizinindeki her şey hedef denetimlidir; elle kopyalama.
- Sahte aktörler, fikstürler ve sırlar kullan. Dağıtılmış uçları, dış servisleri, üretim kimliklerini, başka
  kullanıcıların verisini yoklama; ücretli API kotası harcama; en küçük yerel etkiden sonra dur.
- Denetim hedef kaynağı değiştirmez; düzeltmeyi anlatır. Düzeltme `rehber/duzeltme.md` döngüsüyle ayrıca yapılır.

## Kayıt kararları

- `dogrulandi`: tam kaynak izi + sınırlı gözlenen sonuç + ciddiyet (genel ≤ etki).
- `dogrulama-gerekli`: kaynağa dayalı, belirli bir çözülmemiş olgu (engel) ve en az bir güvenli plan; ciddiyet yok.
  Spekülatif fikrin park yeri değildir.
- `reddedildi`: çürütülen aday ve gerekçesi; sonraki koşular aynı iddiayı kanıt değişmeden tekrarlamasın diye tutulur.

## Kaçınılacaklar

1. Kontrol listesi sapmasını açık diye sunmak.
2. Ulaşılabilir sınır ihlali olmayan derinlemesine savunma önerisi (A katmanı saldırıyı önlüyorsa B'nin yokluğu
   sıkılaştırma notudur).
3. Sınırlı yerel kanıt yeterken canlı ya da ortak ortamda test.
4. Kaynakta olmayan sağlayıcı, vekil, tarayıcı, kimlik ya da dağıtım davranışını tahmin etmek.
5. Aynı aktörün kendi yetkisini ya da kendine etkiyi sınır aşımı saymak.
6. Gözlenenden güçlü ayrıştırıcı/çalışma zamanı etkisi raporlamak.
7. Tekilleştirilemeyen, doğrulanamayan düzyazı avcı sonuçları.
8. Kaynağı aynı kalmış önceki doğrulanmış kayıtları yeniden raporlamak ya da avı onlarla çapalamak.
9. `dogrulama-gerekli` kayda ciddiyet vermek.
10. Bağımsız doğrulamadan önce rapor yazmak ya da düzyazı ile JSON'un çelişmesi.

Tek bir koşu hedefi tüketmez: Cloudflare'in ölçümünde tek koşu, tekrarlı koşuların toplamda bulduğunun yaklaşık
yarısını buldu. Yeni koşu öncekini otomatik okur ve boşluklara yönelir.
