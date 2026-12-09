# guvenlik

Kendi uygulamalarınız ve ev ağınız için güvenlik taraması: sızan anahtarlar, açıklı bağımlılıklar, kod hataları,
web uygulaması yanlış yapılandırması, TLS, açık portlar ve cihazlar, bu makinenin dinleyen servisleri.

Bir yığın kurmaz. Düşünen ajan sizin kendi CLI'ınız (OpenCode, Claude Code, agy); bu paket ona araçları, bir
**kapsam bekçisini**, tek ortak bulgu biçimini, uzman rehberlerini ve `bellek` köprüsünü verir.

- **Bağlamda hafif.** MCP sunucusu yok (araç şemaları her oturuma girer). Tek skill, tek satırlık açıklamayla;
  ayrıntılı rehberler `rehber/` altında ve yalnız o iş yapılırken okunur. CLI çıktısı kısa özet; ham araç çıktısı
  koşu klasöründe kalır.
- **İstenince dolu.** Kod (SAST, sır, bağımlılık, IaC, SBOM), web (yerleşik başlık/çerez/CORS/TLS, testssl, nuclei,
  ZAP, nikto, sqlmap, gobuster), ev ağı (cihaz keşfi, port/servis, envanter farkı, yönetim paneli denetimi) ve bu
  makine (lynis, dinleyen servisler, güvenlik duvarı).
- **Kapsam önce gelir.** Kapsam listesinde olmayan hedefe istek gitmez. Özel ağlar (RFC1918, loopback, `.local`,
  tek etiketli ad) doğrudan kabul edilir; genel bir host için sahiplik beyanı (`--genel`) gerekir. Yönlendirmeler
  kapsam dışına izlenmez; ters DNS yalnız çözümleyicinin kendisi kapsamdaysa yapılır.
- **Seviyeler.** `pasif` yalnız okur, `kesif` güvenli şablonlarla port/servis tarar, `aktif` saldırgan denetimleri
  (sqlmap, nikto, dizin kaba kuvveti) çalıştırır ve her seferinde `--onay` ister. Ev cihazları için en çok `kesif`.
- **Root yok.** Paket hiçbir zaman `sudo` çağırmaz; eksik araçlar için resmi depo kurulum komutunu yazdırır. Root
  gerektiren tarama türleri (nmap `-sS`/`-O`, `arp-scan`) root'suz karşılıklarıyla değiştirilir.
- **Yalnız standart kütüphane.** Eksik dış araç "atlandı: araç yok" olur, hata olmaz.
- **Kaynak öncelikli denetim (0.2).** Tarayıcılar bilinen kalıpları bulur; bozuk yetkilendirmeyi, iş mantığı ve güven
  sınırı hatalarını kaçırır. `guvenlik denetim`, Cloudflare'in
  [security-audit-skill](https://github.com/cloudflare/security-audit-skill) iş akışından uyarlanmış bir ajan
  denetimi yürütür: alt ajanlar kodu okur, her adayı onu bulmayan taze bir ajan çürütmeye çalışır, kapsama bir
  defterde izlenir ve hedef kodu yalnız `bwrap` kumunda (`guvenlik kum`) çalışır.

## Hızlı başlangıç

Kurulum için `AGENTS.md` izlenir (sarmalayıcı `sablon/`, skill `sablon/skill/`). Sonra:

```sh
guvenlik araclar --kur-komutu          # ne kurulu; gerisi için resmi depo komutu
guvenlik kapsam ekle 192.168.1.0/24 --seviye kesif
guvenlik kod ~/projeler/uygulama       # sır, bağımlılık, kod
guvenlik web http://127.0.0.1:3000/    # başlık, çerez, CORS, TLS
guvenlik ag kesfet && guvenlik ag tara && guvenlik ag fark
guvenlik yerel
guvenlik bulgular --ciddiyet orta+
```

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
guvenlik araclar [--kur-komutu]
guvenlik kapsam liste|ekle|sil
guvenlik kod <dizin> [--hizli]
guvenlik web <url> [--seviye pasif|kesif|aktif] [--onay] [--parametre AD]
guvenlik ag kesfet [--cidr ..] | tara [--host ..] [--derin] | fark
guvenlik yerel
guvenlik kosular | bulgular | goster <id> | isaretle <id> <durum> | rapor
guvenlik duzelt <id> [--devret --ajan opencode|claude|agy]
guvenlik bellege [--esik yuksek] [--kuru]
guvenlik yeniden <koşu>
guvenlik denetim baslat <dizin> [--profil hizli|standart|derin] [--yol Y]... [--butce N]
guvenlik denetim durum | birimler | birim | birim-ekle | ata | istem | isle | karar | elestirmen | dogrula | rapor | sema
guvenlik kum [--denetim D --ajan A] [--hedef DIZIN] [--kopya] [--kanit GORELI]... [--ro DIZIN]... [--ortam AD=DEGER]... -- <komut>
```

Her komut `--json` verir. Çıkış kodları: `0` tamam, `1` hata, `2` kapsam bekçisi reddi / kullanım hatası.

## Veri

`~/.config/guvenlik/kapsam.json` (0600). Koşular ve durum `~/.local/share/guvenlik/` altında. `GUVENLIK_EV` ikisini
tek köke taşır (testler bunu kullanır). Bulgulardaki göreli yollar proje köküne göredir.

## Etik

Yalnız sahibi olduğunuz ya da yazılı izniniz olan sistemlerde kullanın; kapsam bekçisi bu yüzden var. Bulguyu
kanıtlayın, sömürmeyin: veri silme/değiştirme, hesap ele geçirme, hizmet engelleme (DoS) yok.

## Teşekkür

Denetim iş akışı, saldırı sınıfları ve alan ekleri Cloudflare'in security-audit-skill'inin (MIT) kısaltılmış Türkçe
uyarlamalarıdır. Bkz. `UCUNCU-TARAF.md`.
