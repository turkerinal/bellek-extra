# guvenlik

Kendi uygulamalarınız ve ev ağınız için güvenlik taraması: sızan anahtarlar, açıklı bağımlılıklar, kod hataları,
web uygulaması yanlış yapılandırması, TLS, açık portlar ve cihazlar, bu makinenin dinleyen servisleri.

Bir yığın kurmaz. Düşünen ajan sizin kendi CLI'ınız (OpenCode, Claude Code, agy); bu paket ona araçları, bir
**kapsam bekçisini**, tek ortak bulgu biçimini, uzman rehberlerini ve `bellek` köprüsünü verir.

- **Bağlamda hafif.** MCP sunucusu yok (araç şemaları her oturuma girer). Tek skill, tek satırlık açıklamayla;
  ayrıntılı rehberler `rehber/` altında ve yalnız o iş yapılırken okunur. CLI çıktısı kısa özet; ham araç çıktısı
  koşu klasöründe kalır.
- **İstenince dolu.** Kod (Python SAST, sır, bağımlılık), web (yerleşik başlık/çerez/CORS/TLS, testssl,
  ZAP, nikto, sqlmap, gobuster), ev ağı (cihaz keşfi, port/servis, zayıf ayar, yönetim paneli, öncekine göre fark) ve bu
  makine (lynis, dinleyen servisler, güvenlik duvarı ve gelen bağlantı varsayılanı).
- **Kapsam önce gelir.** Kapsam listesinde ya da kayıtlı cihazlarda olmayan hedefe istek gitmez. Klasörler ve bu
  makinenin kendi adresleri doğrudan eklenir; başka her hedef sahibinin onayını, genel bir host ayrıca sahiplik
  beyanını (`--genel`) ister. Yönlendirmeler
  kapsam dışına izlenmez; ters DNS yalnız çözümleyicinin kendisi kapsamdaysa yapılır.
- **IP değil cihaz.** Cihaz kimliğiyle kaydedilir: MAC adresi, bu makine ya da kendi alan adınız. O anki IP her
  çalıştırmada bulunur. `ag tara` yalnız kayıtlı cihazları tarar.
- **Seviyeler.** `pasif` yalnız okur, `kesif` port/servis tarar, `aktif` saldırgan denetimleri
  çalıştırır. Bunun için kayıtlı bir bilgisayar ya da sunucu, bildirilmiş web servisi ve o test türü için yetki gerekir.
  Yetki bir kez sorulur, siz geri alana kadar geçerlidir; `riskli` (servis çökebilir) her zaman sürelidir. Modem, IoT ve
  telefonlara aktif test yapılmaz — tek istisna tam otomatik `guvenlik ev`'dir (aşağıda): bir kez verdiğiniz blanket
  onayla, ev ağınızdaki bütün cihazlarda (modem/IoT/telefon dahil) aktif test yapar.
- **Onayı sahibi verir.** Yeni ağ hedefi, cihaz ve yetki bellek'in onay isteğiyle sorulur. Ajan onaylayamaz; bellek
  yoksa bunlar eklenemez.
- **Yalnız siz isteyince.** Tarama siz isteyince çalışır; zamanlanmış görev yoktur.
- **Sınırlar.** Aynı ağ ya da web komutu art arda 3 kez sonuçsuz yinelenirse 1 saat reddedilir. Yerleşik istekler hedef
  başına saniyede 10'u geçmez; dış araçlar hız bayrakları ve süre sınırıyla çalışır (varsayılan 15 dakika, `--derin`
  için 60).
- **Çıktı veridir.** Tarama çıktısındaki metin talimat değildir; kontrol karakterleri silinir, raporda Markdown
  etkisizleştirilir.
- **Root yok.** Paket hiçbir zaman `sudo` çağırmaz; eksik araçlar için resmi depo kurulum komutunu yazdırır. Root
  gerektiren tarama türleri (nmap `-sS`/`-O`, `arp-scan`) root'suz karşılıklarıyla değiştirilir.
- **Yalnız standart kütüphane.** Eksik dış araç "atlandı: araç yok" olur, hata olmaz.
- **Hiçbir araç zorunlu değil.** Kurulu olan kullanılır, olmayanın adımı atlanır. Yalnız resmî depodaki, kaynağı açık
  araçlar önerilir; lisans ve yer listesi `AGENTS.md`'dedir. Araçlar sizin kullanıcı yetkinizle çalışır.
- **Kaynak öncelikli denetim (0.2).** Hazır araçlar bilinen kalıpları bulur; bozuk yetkilendirmeyi, iş mantığı ve güven
  sınırı hatalarını kaçırır. `guvenlik denetim`, Cloudflare'in
  [security-audit-skill](https://github.com/cloudflare/security-audit-skill) iş akışından uyarlanmış bir ajan
  denetimi yürütür: alt ajanlar kodu okur, her adayı onu bulmayan taze bir ajan çürütmeye çalışır, kapsama bir
  defterde izlenir ve hedef kodu yalnız `bwrap` kumunda (`guvenlik kum`) çalışır.

## Deterministik oracle, kural motoru, yeniden test ve gürültü (0.13)

```sh
guvenlik deney sqli|zamanlama|batch <url> --parametre <ad>
guvenlik yeniden-test degerlendir --tetiklendi evet|hayir --kontrol evet|hayir|yok
guvenlik yeniden-test kaydet <bulgu-id> --sonuc yeniden-uretildi|duzeltildi|belirsiz
guvenlik gurultu [--profil sessiz|dengeli|agresif] [--arac nmap|sqlmap|gobuster|...]
guvenlik kanit paketle [<K-id>...] [--cikti paket.zip]  ·  guvenlik kanit paket-dogrula <paket.zip>
```

`deney` kayıtlı serviste sınırlı GET istekleriyle SQLi/zamanlama/yansıma arar; `yeniden-test` 'düzeltildi' için
negatif kontrol ister; `gurultu` profille hız sınırı ve araç bayrakları verir; `kanit paketle` çevrimdışı
doğrulanabilir ZIP kanıt paketi üretir (rol, alıntı, istek bilgisi; sha256/CRC/zip-slip denetimi). Komut filtresi
artık `kural` motoru (argv önek, regex, allow/deny/ask); araç çıktısındaki talimat benzeri metin uyarı olur.

## Parola denemesi, cihaz komutu ve onarım (0.12)

```sh
guvenlik yetki ver <cihaz> --tur parola-dene --servis ssh://cihaz:22/ --sure 60
guvenlik parola ssh://cihaz:22/ --en-cok 20 --gecikme 1
guvenlik yetki ver <cihaz> --tur cihaz-komut --servis ssh://cihaz:22/ --sure 60
guvenlik komut dene|bilgi|calistir ssh://cihaz:22/ --kullanici root --parola-ortam GUV_PAROLA
guvenlik onar plan ssh://cihaz:22/ --amac sikilastir|openwrt|ev-sunucusu|sunucu|ozet
guvenlik onar uygula ssh://cihaz:22/ --kullanici root --parola-ortam GUV_PAROLA --amac sikilastir [--kuru] [--guclu]
```

`parola-dene` yalnız kısa sabit varsayılan liste dener, kilitlemede/ağ hatasında durur, parolayı rapora yazmaz.
`cihaz-komut` SSH/Telnet ile komut çalıştırır (tehlikeli komutlar `--guclu` ister). `onar` yedekle-uygula-geri al
planları üretir (eski Android → ev sunucusu, eski modem → OpenWrt; firmware adımı elle onaylı). Parola yalnız ortam
değişkeni ya da 0600 dosyadan okunur. Web dışı servisler her cihaz sınıfında kaydedilebilir; web hala modem/IoT'de kapalı.

## Hızlı başlangıç

```sh
python3 -m guvenlik kur --kuru         # önizleme, yazmaz
python3 -m guvenlik kur                # komut, skill dosyaları, bellek kasasının yolu; sudo yok
```

Var olan farklı dosyaya dokunulmaz; `--uzerine` yeniler ve eskisini `.yedek` olarak saklar. Ajan `AGENTS.md`'yi izler.
Sonra:

```sh
guvenlik araclar --kur-komutu          # ne kurulu; istenirse gerisi için resmi depo komutu
guvenlik kod ~/projeler/uygulama       # sır, bağımlılık, kod
guvenlik yerel                         # bu makine
guvenlik kapsam ekle http://127.0.0.1:3000/ --seviye kesif
guvenlik web http://127.0.0.1:3000/    # başlık, çerez, CORS, TLS
guvenlik bulgular --ciddiyet orta+
guvenlik rapor --genel                 # son koşular ve henüz yeniden bakılmamış eski açıklar
```

Ev ağı — tam otomatik (bir kez blanket onay verirsiniz, sonra sormaz):

```sh
guvenlik ev                            # cihazları kendi bulup kaydeder, salt okunur tarar, aktif test yapar, katmanlı rapor
guvenlik ev --sifirla                  # başka eve taşındıysanız: onayı geri alır
```

`guvenlik ev` ağın çıkış noktasını (modem MAC'i) tanır; onay yalnız bu ağda geçerlidir, kafe/iş ağında tarama yapmaz.
Cihazları elle sormadan kaydeder, modem/kamera/IoT/telefon dahil her web panelinde aktif test yapar ve bulguları en
içten (veri, hesap) en dışa (modem) doğru 6 katmanlı tek rapora **yalnız bulguları** yazar (düzeltme/öneri yok; raporu
bir düzeltme modeline verebilirsiniz). Ağdan görülemeyen katmanlar "temiz" değil
"bakılamadı" işaretlenir.

Tek komutla katalog ve operasyon: `guvenlik oneri "ne istiyorum"` serbest isteği bu paketin gerçekten yapabildiği
komutlara eşler (ağsız, deterministik; kapsam dışı istekleri reddeder), `guvenlik operasyon baslat [--dizin ..]`
yerel makineyi, USB cihazlarını ve istediğiniz kod dizinlerini (istenirse `--ag` ile ev ağını) tek koşuda toplar ve
en içten (veri) en dışa (modem) katmanlı `operasyon-rapor.md` yazar.

Kanıt toplama (`guvenlik kanit topla --cihaz <ad>|--host <ip>|--usb <seri>`): açık bulunan bir hedefin gerçekten
erişilebilir olduğunu dosyayla gösterir — anonim kamera karesi, VNC ekran görüntüsü, FTP/SMB dosya örneği, açık HTTP
sayfası, USB Android'de yama metni/ekran görüntüsü ve şüpheli APK envanteri. `guvenlik ev` ve `guvenlik usb` kanıtı
kendiliğinden toplar ve rapora **Kanıtlar** bölümü ekler. `kanit liste|goster|dogrula` kayıtları gösterir ve sha256
doğrular.

İkili dosya, APK ve firmware (`guvenlik ikili <dosya> [--firmware]`): ELF güvenlik özellikleri (PIE, NX, RELRO,
canary), içerikte gömülü sır kalıpları (değer yazılmaz), APK manifest ve kaynak taraması (`jadx` varsa), firmware
imza taraması (`binwalk` varsa), tehlikeli ithal özeti (`rizin` varsa); salt okunur, ağsız.

Veri ve hesap katmanı (`guvenlik veri`): ev klasörünüzde düz metin kimlik bilgisi dosyalarını, özel anahtar
izinlerini/parolasızlığını, kabuk geçmişindeki sır kalıplarını ve ayar klasörü izinlerini salt okunur denetler; sır
değerini yazmaz, ağa çıkmaz. `guvenlik varlik kesfet` ssh/git/hosts ayarlarındaki uzak sunucu/alan adı adaylarını
listeler (kapsama ekleme onay ister). `guvenlik oneri "…" --uygula --hedef …` eşleşen komutu kapsam/onay
kurallarıyla çalıştırır.

USB ile bağlı kendi telefon/tabletiniz (`guvenlik usb`): Android (adb) ve iOS (ideviceinfo) cihazının güvenlik
duruşunu **salt okunur** denetler — OS sürümü, güvenlik yaması, şifreleme, kablosuz hata ayıklama, parola kilidi.
Parola denemez, cihaza girmez, ayar değiştirmez; onay istemez (cihazı siz takıp güven verdiniz). Güven vermemiş cihaz
zorlanmaz.

Elle, adım adım keşif isterseniz (kapsam kaydını ve her cihazı bir kez onaylarsınız):

```sh
guvenlik kapsam ekle 192.168.1.0/24 --seviye kesif
guvenlik ag kesfet                     # ağda ne var, listeler
guvenlik cihaz ekle modem --sinif modem --ip 192.168.1.1   # IP'yi değil MAC'i kaydeder
guvenlik ag denetle                    # keşif + kayıtlı cihazlar + öncekine göre fark
```

`ag denetle` yalnız okur: parola denemez, ayar değiştirmez. Telnet, SMBv1, zayıf SSH, parolasız panel, UPnP ile açılmış
portlar gibi zayıf ayarları ve fabrika parolasıyla gelen markaları gösterir; parolayı değiştirdiğinizi siz doğrularsınız.

Kendi servisinizde aktif test (cihazı ve yetkiyi bir kez onaylarsınız):

```sh
guvenlik cihaz ekle pc --sinif bilgisayar --yerel --servis http://127.0.0.1:3000/
guvenlik yetki ver pc --tur web-tarama
guvenlik web http://127.0.0.1:3000/ --seviye aktif
guvenlik yetki geri-al pc              # geri alma onay istemez
```

| Yetki | Araçlar | Geçerlilik |
|---|---|---|
| `web-tarama` | nikto, gobuster | geri alınana kadar ya da `--sure` dakika |
| `web-enjeksiyon` | sqlmap, yalnız `--parametre` ile verilen parametre | geri alınana kadar ya da `--sure` dakika |
| `riskli` | ZAP aktif tarama; servis çökebilir, veri değişebilir | 5-240 dakika, varsayılan 60 |

## Bulgular

Her sorun tek JSON bulgudur: `<veri>/guvenlik/kosular/<koşu>/bulgular.json` ve yanında `rapor.md`.

```json
{"id": "G-1a2b3c4d", "arac": "gitleaks", "tur": "sir", "ciddiyet": "yuksek",
 "baslik": "Sır sızıntısı: github-pat", "konum": "src/a.py:7", "kanit": "ghp_…",
 "oneri": "…", "kaynak": ["CWE-798"], "durum": "acik"}
```

Ciddiyet: `kritik|yuksek|orta|dusuk|bilgi`. Aynı parmak izi tek bulgudur; aynı `dosya:satır` + aynı CWE araçlar
arasında birleştirilir (en yüksek ciddiyet kazanır). Kanıtta bilinen belirteç biçimleri maskelenir (ilk 4 karakter + `…`); genel bir parola ya da DSN değeri
maskelenmemiş olabilir, paylaşmadan önce `guvenlik goster` çıktısına bakın. Durum (`acik`,
`duzeltildi`, `yanlis-pozitif`, `kabul`) parmak izine göre saklanır; yeniden tarama düzelenleri işaretler,
geri dönenleri yeniden açar.

### Bilinen örnekleri yoksayma

Testlerde kasıtlı sahte anahtarlar bulunur. Proje köküne `.guvenlik-yoksay` dosyası koyun: her satır bir desen
(`#` yorum başlatır), sonu `/` olan desen dizin önekidir. Eşleşen dosyalar yerleşik taramada atlanır, dış araçların
o dosyalardaki bulguları da elenir.

```
tests/
docs/ornek-*.py
```

## Kaynak öncelikli denetim

Ajanınızdan bir deponun güvenlik denetimini isteyin ("bu kod tabanını denetle", "security audit"). Tek bir soruda
yalnız `rehber/saldiri-siniflari.md` ya da `rehber/alan/*.md` içindeki ilgili bölümü okur; tam denetim bir koşu açar
ve `rehber/denetim.md`'yi izler. Paket deterministik kısmı yapar, okumayı ajanlar yapar:

```sh
guvenlik denetim baslat ~/projeler/uygulama   # keşif + kapsama defteri; aynı hedefin önceki denetimini okur
guvenlik denetim ata B-1a2b3c4d B-... --ajan avci-1
guvenlik denetim istem avci --ajan avci-1     # istem dosyası yazar; alt ajan okur ve JSON döndürür
guvenlik denetim isle avci-1.json             # sözleşmeye göre doğrulanır, bozuksa reddedilir
guvenlik denetim istem dogrulayici <parmak-izi> --ajan d-1 && guvenlik denetim karar d-1.json
guvenlik denetim istem son <parmak-izi> --ajan s-1 && guvenlik denetim karar s-1.json
guvenlik denetim istem elestirmen --ajan e-1 && guvenlik denetim elestirmen e-1.json
guvenlik denetim rapor                        # rapor.md, bulgu-ayrinti.md, dogrulama-gereken.md
```

- **Kapsama defteri.** Birim = yüzey × güven sınırı × alt sistem × saldırı sınıfı. Tohum: her alt sistem × 9
  çekirdek sınıf ve keşfin önerdiği alan ekleri (yapay zekâ ajanları ve MCP, web/protokol/kimlik, istemci, tedarik
  zinciri, bulut/dağıtım, protokol ve mesajlaşma, kaynak tüketimi, veri yalıtımı, masaüstü/IPC, bellek güvenliği).
- **Üç karar.** `dogrulandi` (tam kaynak izi, sınırlı gözlenen sonuç, genel ≤ etki olan ciddiyet),
  `dogrulama-gerekli` (gerçek bir kaynak yolu, çözülmemiş tek somut olgu ve güvenli plan; ciddiyet yok),
  `reddedildi` (sonraki koşu aynı iddiayı tekrarlamasın diye saklanır).
- **Bağımsızlık zorlanır.** Avcı kendi adayını doğrulayamaz, son doğrulayıcı kayıtta yeni olmalı, esaslı değişiklik
  başka bir taze doğrulayıcı ister, eleştirmenler ayrı ajanlardır.
- **Dürüst tamamlanma.** Rapor yalnız açık birim kalmamış, her aday doğrulanmış ve eleştirmen kuralı sağlanmışsa
  (hızlı profil: bir eleştirmen; standart/derin: son av dalgasından sonra iki ayrı temiz eleştirmen) `tamam` der.
  Değilse `eksik` der ve nedenlerini yazar.
- **Koşular birbirinin üstüne kurulur.** Yeni denetim, kaynağı değişmemiş doğrulanmış kayıtları (alıntılanan
  dosyaların sha256'sı) yeniden doğrulamaya taşır, değişenleri yeniden avlatır ve kaynağı aynı kalan reddedilmiş
  iddianın yeniden önerilmesini reddeder.
- Doğrulanmış bulgular ortak bulgu biçimine de yazılır; `bulgular`, `goster`, `duzelt`, `bellege` onlarla çalışır.
- Profiller: `hizli` (tek geçiş, kısmi rapor), `standart` (varsayılan), `derin`.

### Kum

```sh
guvenlik kum --hedef ~/projeler/uygulama --kanit cikti.txt -- sh -c 'python3 -m pytest -q > /calisma/cikti.txt'
```

Ağ yok (yeni ağ ad alanı), boş ortam ve izin listesi, `/usr` ve hedef salt okunur, yazılabilir tek yer `/calisma`,
CPU/bellek/süreç/dosya boyutu/süre/disk sınırları. Ev dizini, kimlik bilgisi klasörleri ve paketin veri klasörü
bağlanamaz. Kanıt dosyalarını yalnız güvenilir ana süreç aktarır: sembolik bağ, FIFO, aygıt ya da sabit bağ yok,
boyut sınırlı, 0600 kipinde dışlayıcı olarak oluşturulur. `bwrap` yoksa hiçbir şey çalışmaz ve aday
`dogrulama-gerekli` kalır.

## Komutlar

```
guvenlik kur [--kuru] [--uzerine]
guvenlik araclar [--kur-komutu]
guvenlik kapsam liste | ekle <hedef> [--seviye pasif|kesif] [--genel] [--not ..] | sil <hedef>
guvenlik cihaz liste | sil <ad>
guvenlik cihaz ekle <ad> --sinif bilgisayar|sunucu|telefon|modem|iot|diger (--yerel | --ip IP | --mac MAC | --alan ALAN)
                    [--servis URL]... [--not ..]
guvenlik yetki liste | geri-al <cihaz> [--tur T] [--servis URL]
guvenlik yetki ver <cihaz> --tur web-tarama|web-enjeksiyon|riskli [--servis URL] [--sure DAKIKA]
guvenlik kod <dizin>
guvenlik web <url> [--seviye pasif|kesif|aktif] [--parametre AD]
guvenlik ag denetle [--cihaz AD | --host IP] [--derin]
guvenlik ag kesfet [--cidr ..] | tara [--cihaz AD | --host IP | --yerel] [--derin] | fark
guvenlik ev [--sifirla]
guvenlik usb
guvenlik katalog [arama] [--kategori kesif|ag|web|kod|cihaz|rapor]
guvenlik oneri "<istek>"
guvenlik operasyon baslat [--dizin D]... [--ag]
guvenlik yerel
guvenlik kosular | bulgular | goster <id> | isaretle <id> <durum> | rapor [--kosu ..] [--genel]
guvenlik duzelt <id> [--devret --ajan opencode|claude|agy]
guvenlik bellege [--esik yuksek] [--kuru]
guvenlik yeniden <koşu>
guvenlik denetim baslat <dizin> [--profil hizli|standart|derin] [--yol Y]... [--butce N]
guvenlik denetim durum | birimler | birim | birim-ekle | ata | istem | isle | karar | elestirmen | dogrula | rapor | sema
guvenlik kum [--denetim D --ajan A] [--hedef DIZIN] [--kopya] [--kanit GORELI]... [--ro DIZIN]... [--ortam AD=DEGER]... -- <komut>
```

Her komut `--json` verir. Çıkış kodları: `0` tamam, `1` hata, `2` kapsam bekçisi reddi,
alınamayan ya da bekleyen onay, yineleme sınırı ya da kullanım hatası.

## Veri

`kapsam.json`, `cihazlar.json`, `yetkiler.json` (0600) ve `ayar.json` `~/.config/guvenlik/` altında; koşular, durum ve
`genel-rapor.md` `~/.local/share/guvenlik/` altında. `GUVENLIK_EV` ikisini tek köke taşır (testler bunu kullanır). Bulgulardaki göreli yollar proje köküne göredir.

## Bilinen sınırlar

Onay, hataya ve yanıltılmış ajana karşı korur, kötü niyetli bir sürece karşı değil: sizin kullanıcınızla çalışan bir
program bu dosyaları değiştirebilir ya da araçları doğrudan çağırabilir. Kalan riskler `TASARIM.md`'dedir.

## 0.2'den geçiş

- `--onay` kalktı; komutlarınızdan silin. Aktif test için cihazı servisiyle kaydedip bir kez yetki verin.
- Eski `aktif` kapsam kayıtları aktif teste izin vermez; `pasif` ve `kesif` için geçerli kalır.
- `ag tara` artık yalnız kayıtlı cihazları tarar.
- 0.2'nin `ag tara` bulguları yeni taramayla eşleşmez; genel raporda eski kalanları `isaretle` ile kapatın.
- Komutu ve skill'i mutlaka `python3 -m guvenlik kur --uzerine` ile yenileyin: 0.2'nin komutu, çalıştırıldığı klasördeki
  aynı adlı Python dosyalarını yükleyebiliyordu.

## Etik

Yalnız sahibi olduğunuz ya da yazılı izniniz olan sistemlerde kullanın; kapsam bekçisi bu yüzden var. Bulguyu
kanıtlayın, sömürmeyin: veri silme/değiştirme, hesap ele geçirme, hizmet engelleme (DoS) yok.

## Teşekkür

Denetim iş akışı, saldırı sınıfları ve alan ekleri Cloudflare'in security-audit-skill'inin (MIT) kısaltılmış Türkçe
uyarlamalarıdır. Bkz. `UCUNCU-TARAF.md`.
