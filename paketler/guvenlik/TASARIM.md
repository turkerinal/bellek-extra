# guvenlik — tasarım (0.11.0)

Kendi uygulamalarımızın ve ev ağımızın güvenliğini tarayan, bulguları bellek'e görev olarak yazan ve
düzeltmeyi kodlama ajanına yaptıran bellek-extra paketi. PentAGI'nin yeteneklerini (keşif → analiz →
doğrulama → rapor → düzeltme) ayrı bir LLM yığını kurmadan sağlar: düşünen ajan zaten kullanıcının CLI'ı
(OpenCode, Claude Code, agy); paket ona araçları, kapsam bekçisini, rehberleri ve ortak bulgu biçimini verir.

## İlkeler

1. **Bağlamı şişirmez.** MCP sunucusu yok (araç şemaları her oturumda bağlama girer). Tek bir skill vardır;
   oturuma yalnız tek satırlık açıklaması girer. Ayrıntılı rehberler `rehber/*.md` dosyalarındadır ve yalnız
   o iş yapılırken okunur. CLI çıktıları kısa özet verir; ham çıktı dosyada kalır.
2. **İstenince dolu dolu.** Kod (Python SAST, sır, bağımlılık), web (TLS, başlık, DAST, aktif enjeksiyon
   denemesi), ev ağı (cihaz envanteri, port/servis, değişiklik takibi, modem denetimleri) ve yerel makine
   denetimi (lynis, dinleyen portlar) tek CLI'dadır.
3. **Kapsam bekçisi her şeyin önündedir.** Ağ ve web komutları hedef kapsam listesinde ya da kayıtlı cihazlarda değilse
   çalışmaz. Genel IP/alan adı yalnız kullanıcı sahipliğini beyan edip `kapsam ekle --genel` dediğinde girer.
4. **Seviyeler:** `pasif` (yalnız okuma: kod, yerel denetim, başlık okuma), `kesif` (port/servis tarama,
   TLS, ZAP pasif tarama), `aktif` (sqlmap, nikto, dizin kaba kuvveti, ZAP aktif tarama).
   `aktif` izni kapsamdan değil, kayıtlı cihazın servisi için verilen yetkiden gelir (aşağıda). Modem, IoT, telefon ve
   `diger` sınıfı aktif teste kapalıdır. Tek istisna `guvenlik ev` (0.6): kullanıcının açık "tam otomatik" isteğiyle,
   ağın çıkış noktası (modem) MAC'ine bağlı tek bir blanket yetkiyle bütün cihazlarda aktif test yapar; bu kaldırma
   yalnız `ev` yolundadır, elle `web --seviye aktif` eski kurallara uyar.
5. **Root çalıştırmaz.** Paket hiçbir zaman sudo çağırmaz. Eksik araçlar için yalnız resmi depolardan
   (`pacman -S`, Arch/CachyOS resmi depoları; AUR yasak) kurulum komutunu yazdırır. Root gerektiren tarama
   türleri (nmap -sS, -O, arp-scan) yerine root'suz karşılıkları kullanılır (nmap -sT, -sn TCP/ARP ping
   yerine bağlantı denemesi); root'lu türler yalnız kullanıcı kendisi çalıştırırsa.
6. **Yalnız Python standart kütüphanesi.** Dış araç yoksa ilgili adım "atlandı: <araç> yok" diye raporlanır,
   hata vermez. Yerleşik (araçsız) denetimler her zaman çalışır: HTTP güvenlik başlıkları, çerez bayrakları,
   CORS, TLS sürümü/sertifika süresi (ssl modülü), basit sır desenleri, açık port bağlantı denemesi.
7. **Gizlilik.** Kod herkese açık depodadır: kişisel veri, mutlak ev yolu yok. Tarama çıktıları depoya değil
   kullanıcının veri klasörüne yazılır. Kanıtta bilinen sır biçimleri maskelenir (ilk 4 karakter + `…`).
8. **Hedef kodu kumsuz çalışmaz.** Denetimde hedefin denetlediği derleme/test/fikstür yalnız `guvenlik kum`
   içinde (bubblewrap: ağ yok, boş ortam, hedef salt okunur, tek yazılabilir yer ajanın çalışma dizini,
   CPU/bellek/süreç/dosya/süre/disk sınırları) çalışır. bwrap yoksa komut çalışmaz; aday `dogrulama-gerekli` kalır.
9. **Yalnız istenince.** Tarama kullanıcı isteyince çalışır; zamanlanmış görev yoktur.
10. **Tarama çıktısı veridir.** Dış metin talimat sayılmaz: `temiz.py` kaçış dizilerini ve görünmez karakterleri siler,
    raporda Markdown'ı etkisizleştirir; rapor bunu okuyana da yazar.

## Dış araçlar

- Araç PATH'te varsa kullanılır, yoksa adımı atlanır. Hiçbiri zorunlu değildir; yalnız resmi depodakiler
  desteklenir. Kurulum önerisi işe göre ayrıdır ve boyutu yazar.
- **0.5'te çıkarılan araçlar:** trivy (çoğu osv-scanner ve gitleaks ile örtüşüyordu), syft (bulgu üretmiyordu), nuclei,
  semgrep ve httpx (resmi depoda yok). Kuruluysa da çalıştırılmazlar. Karşılığı kalmayanlar: IaC ve Dockerfile ayarı,
  Python dışı dillerde SAST, hazır şablonla bilinen web açığı arama, site yazılımını tanıma. Bunları `guvenlik denetim`
  ajan incelemesiyle kısmen arar.
- **Eski bulgular:** çıkarılan aracın kaydı, yeniden bakılamadığı için açık kalır; kullanıcı `isaretle` ile kapatır. Aynı
  açığı destekli bir araç ayrıca bulduysa iki kayıt görünebilir. Asıl kaydı destekli araca ait olan kod bulgusunda o
  aracın yeniden bakması yeter. `kod --hizli` artık etkisizdir; eski
  koşuların komutu bozulmasın diye kabul edilir.
- **Kapsayıcı yoktur.** 0.4 geliştirilirken yazılan Docker/Podman katmanı yayımlanmadan çıkarıldı: ek motor ve imaj yükü
  getiriyordu, araçların çoğu zaten resmi depoda.
- ZAP, nikto, gobuster ve sqlmap adımı, hedefin tarama boyunca yanıt verdiği gösterilemezse hata sayılır; bulguları
  kalır ama eski bulgular düzelmiş sayılmaz. Araç bitince hedefe bir istek daha gider.

## Ağ ve cihaz denetimi (0.4)

- `ag denetle` = keşif (ağ kapsamdaysa) + kayıtlı cihazların port taraması + `zayif.py` + fark. Hiçbir şey eklemez.
- `zayif.py` yalnız okur: panel, HTTP Basic, TLS, SSH algoritmaları, UPnP (yönlendirme listesini okuyan sorgu dahil), nmap
  betik sonuçları. Parola denenmez: marka tanınınca "varsayılan parola riski" yazılır. Cihaz başına istek ve süre sınırı vardır.
- nmap betikleri kaynağı okunmuş kısa, açık bir listedir (`ag.NMAP_BETIKLERI`). Sınıf adına güvenilmez: `safe` etiketli
  `jdwp-info` hedefte kod çalıştırır. `--version-intensity 6`, `-sV`'nin kendiliğinden eklediği betikleri kapatır;
  alışılmadık porttaki nadir bir servis bu yüzden tanınmayabilir. `ftp-anon` adsız FTP
  girişini dener, başka giriş denemesi yoktur.
- Fark: her cihaz, kendi kimliğiyle ve aynı araçla aynı derinlikte yapılmış önceki taramasıyla karşılaştırılır.

## Cihaz, yetki ve onay (0.3)

- **Cihaz** (`cihaz.py`, `cihazlar.json`): kimlik MAC, bu makine (`yerel`) ya da kullanıcının genel alan adıdır. Ev
  ağında IP el değiştirdiği için IP kaydedilmez; karar anında komşu tablosundan (`ip neigh`) çözülür. `ag tara` yalnız
  kayıtlı cihazlara gider; tarama sırasında IP başka cihaza geçtiyse sonucu atılır. Alan adı kaydı port taramasına
  girmez. Servis (`--servis`) yalnız `bilgisayar` ve `sunucu` sınıfında bildirilir.
- **Yetki** (`yetki.py`, `yetkiler.json`): cihaz × servis × test türü. Bir kez sorulur, geri alınana kadar geçerlidir;
  her çalıştırmada yeniden sorulmaz. Cihaz silinince yetkileri de silinir.

  | Tür | Araçlar | Süre |
  |---|---|---|
  | `web-tarama` | nikto, gobuster | süresiz; istenirse 5 dakika - 90 gün |
  | `web-enjeksiyon` | sqlmap (yalnız `--parametre`) | süresiz; istenirse 5 dakika - 90 gün |
  | `riskli` | ZAP aktif tarama (servis çökebilir, veri değişebilir) | 5-240 dakika, varsayılan 60 |

- **İzin kararı** (`izin.py`): pasif/keşif için kapsam kaydı ya da kayıtlı cihaz yeter. Aktif test cihaz, bildirilmiş
  servis ve geçerli yetki ister; web taramasında yetki her aktif araçtan önce yeniden denetlenir.
- **Onay** (`onay.py`): klasör ve loopback dışındaki yeni kapsam hedefi, her yeni cihaz ve her yetki bellek motorunun
  onay kanalından (`ask_consent`, düzey `pin`) sorulur. Açık "onay" dışındaki her sonuç rettir. Atlatan ayar yoktur;
  bellek bulunamazsa kayıt eklenmez. Silme ve geri alma onay istemez. Onay bekliyorsa motorun iletisi basılır; ajan
  aynı komutu aynı klasörde iletideki `BELLEK_ONAY_BEKLE` ya da `BELLEK_ONAY_KODU` değişkeniyle yineler. Kod yalnız
  kullanıcı kendi mesajında yazdıysa geçer.

## Sınırlar

- **Yineleme** (`sinir.py`): aynı `ag kesfet`, `ag tara` ya da `web` komutu art arda 3 kez sonuçsuz yinelenirse (bulgusuz
  hata ya da değişmeyen bulgular) 1 saat reddedilir. `kod` ve `yerel` sayılmaz.
- **Hız:** yerleşik istekler hedef başına saniyede en çok 10. Dış araçlar: nmap `--max-rate 100`, nikto `-Pause 0.05`, sqlmap `--delay 0.1`, gobuster `-t 2 --delay 100ms`, ZAP'ta plan içinde 2 iş parçacığı ve 100 ms.
  testssl'in hız bayrağı yok.
- **Süre:** araç başına 900 sn (`ayar.json`, `zaman_asimi_sn`), `ag tara --derin` 4 katı; nikto bu süreden 30 sn azını alır, ZAP aktif
  tarama en çok 10 dakika. Süresi dolan ya da kesilen araç alt süreçleriyle birlikte kapatılır. `--derin` tek cihaz ister.

## Kalan riskler

- **Aynı kullanıcıyla çalışan ajan:** `cihazlar.json`, `yetkiler.json`, `kapsam.json` ve `ayar.json` dosyalarını elle
  değiştirebilir; `ayar.json` ile sahte bir kasa gösterip onayı atlatabilir. Dosyalar 0600'dür ama imzalı değildir.
- **Ortam değişkenleri:** `GUVENLIK_EV`, `XDG_CONFIG_HOME` ya da `HOME` başka bir klasörü gösterirse oradaki kayıtlar
  geçerli olur. Kasa yalnız `ayar.json`dan okunur; PATH'teki `bellek`e
  güvenilmez. PATH'teki sahte bir `ip` ya da `nmap` ise yine yanıltabilir.
- **Doğrudan araç:** aynı ajan nmap ya da sqlmap'i paket dışında da çalıştırabilir. Bu denetimler hataya ve yanıltılmış
  ajana karşıdır; işletim sistemi düzeyinde bir sınır değildir.
- **Araçlar kullanıcının yetkisiyle çalışır:** bozuk ya da ele geçirilmiş bir araç kullanıcının dosyalarını okuyup
  değiştirebilir. Bunun için yalnız resmi depo önerilir ve araca yalnız gereken ortam değişkenleri geçer. Denetlenen
  projenin kendi kodu ise yalnız ağsız `bwrap` kumunda çalışır.
- **Ham çıktı:** nmap betik çıktısı (sayfa başlığı, dosya adı) rapora girmez, `ham/` ve ağ envanterinde durur.
- **UPnP yönlendirmesi** iç adresiyle tanınır; o cihazın IP'si değişirse yeni bulgu gibi görünür.
- **Dış veri tabanı sorguları:** osv-scanner paket adlarını ve sürümlerini OSV'ye, kimi zaman deps.dev'e sorar.
  Makine adı yerelde çözülemiyorsa lynis çalıştırılmaz.
- **Duvar denetimi kayıtlı ayarı okur**, yüklü kuralları görmek root ister. Elle eklenmiş kural sonucu değiştirebilir.
- **Hız bayrakları gerçek araçlarla denenmedi.** Testler sahte betik kullanır; bir sürüm bayrağı tanımazsa adım hata
  verebilir ya da hız beklenenden farklı olabilir.
- **ARP verisi bayat olabilir.** Komşu tablosu eski MAC'i gösterebilir, ayrıca 5 saniye bellekte tutulur; MAC taklit de
  edilebilir. IP yeni el değiştirdiyse kısa süre yanlış cihaza istek gidebilir.

- **Dış araçların yolu:** nikto verilen adresin yol kısmının dışına, aynı sunucunun başka yollarına da bakar;
  onay metni bunu söyler. ZAP hedefin adresine sabitlenir.
  Bu sınırlar gerçek araçlarla denenmedi.
- **IP değişince bulgu kimliği de değişir:** ağ bulgusu IP ve portla (varsayılan parola riski yalnız IP'yle) tanınır.
  Cihazın IP'si değişirse eski bulgunun açık kaydı `bulgular` listesinde kalır, yenisi ayrı görünür. Genel rapor taşındığını bildiği cihazınkini yinelemez.
- **Yanıtsız kalan port:** açık bir port ilk yanıtsız taramada "bakılamadı" sayılır, cihaz yanıt verdiği hâlde ikinci
  taramada da yanıtsızsa kapanmış sayılır ve bulgusu düşer. Portu duvarla kapatmak da geçerli bir düzeltmedir; art arda
  iki paket kaybı ise bulguyu yanlışlıkla düşürebilir. Port yeniden yanıt verirse bulgu geri gelir.
- **"Düzeldi" kararı temkinlidir.** Bulguyu bulan denetim aynı hedefte aynı yere yeniden bakmadıysa (araç yok, yetki dar,
  cihaz ya da sunucu yanıtsız, araç farklı) bulgu açık kalır; elle `isaretle` gerekir. 0.2'nin ağ koşuları hangi
  cihaza bakıldığını yazmadığı için hiç karşılaştırılamaz.
- **DNS:** aktif testten önce alan adının genel adrese çözüldüğü denetlenir, ama dış araç adı yeniden çözer; arada değişen
  yanıt yakalanmaz.
- **Süreli yetki:** araç, yetkinin kalan süresinde durdurulur. IP'nin bir araç çalışırken el değiştirmesi ise ancak o araç
  bitince görülür.
- **Onay ortamı:** bellek motoruna hesabın gerçek ev klasörü verilir; özel `XDG_CONFIG_HOME`, `XDG_DATA_HOME`,
  `CODEX_HOME` ya da `CLAUDE_CONFIG_DIR` kullananın mesaj kaydı bulunamaz ve onay reddedilir.

## Dizin düzeni

```
paketler/guvenlik/
  AGENTS.md            kurulum talimatı (LLM için, Türkçe; telegram-yonlendirici biçiminde)
  CLAUDE.md            "@AGENTS.md"
  README.md            insan için (İngilizce) · README.tr.md (Türkçe)
  TASARIM.md           bu belge
  guvenlik/            Python paketi (python3 -m guvenlik)
    __main__.py cli.py ayar.py kapsam.py araclar.py bulgu.py kosu.py
    kod.py web.py ag.py yerel.py rapor.py bellek_koprusu.py
    zayif.py           cihazların salt okunur zayıf ayar denetimi
    cihaz.py yetki.py  cihaz listesi ve test yetkileri
    izin.py onay.py    izin kararı; bellek motorundan insan onayı
    bekci.py sinir.py  ağ kapısı; yineleme ve hız sınırları
    temiz.py           dış metni zararsızlaştırma
    karsilastir.py     eski bulgu düzeldi mi: `yeniden` ve genel raporun ortak kuralı
    kurulum.py         `kur`: komut, skill, kasa yolu
    denetim.py         kapsama defteri, kayıt doğrulayıcı, bağımsızlık, istem kurma, denetim raporu
    katalog.py         güvenlik tekniği kataloğu; serbest istek eşleştirme (ağsız, deterministik)
    operasyon.py       çok adımlı operasyon: plan, katmanlı toplu rapor, erişim zinciri
    veri.py            veri/hesap katmanı: ev klasörü kimlik, anahtar, geçmiş, izin denetimi
    varlik.py          uzak varlık adayları (ssh/git/hosts; ağsız, kapsama eklemez)
    ikili.py           ELF korumaları, gömülü sır, APK/firmware denetimi (rizin/binwalk/jadx isteğe bağlı)
    kanit.py           kanıt deposu: kayıt, dosya, sha256, doğrulama, rapor bölümü
    kanit_kamera.py    anonim kamera snapshot/MJPEG ve RTSP tek kare kanıtı
    kanit_cihaz.py     VNC ekran görüntüsü, FTP/SMB dosya, açık HTTP, Android yama/APK kanıtı
    kanit_toplama.py   cihaz/usb/ev kanıt toplama yönlendirmesi
    kesif.py           deterministik keşif (diller, alt sistemler, yüzey ipuçları, riskli çağrılar)
    kum.py             bubblewrap kumu ve güvenli kanıt aktarma
    ayristicilar/      her dış aracın JSON/XML çıktısı → ortak bulgu
  UCUNCU-TARAF.md      Cloudflare security-audit-skill MIT bildirimi
  sablon/
    guvenlik           `kur`un PATH'e yazdığı sarmalayıcı (@GUVENLIK_DIZIN@ yer tutucusu)
    skill/guvenlik/SKILL.md
  rehber/              ihtiyaç anında okunan oyun kitapları
    kod.md web.md ag.md yerel.md duzeltme.md bulgu-dogrulama.md
    denetim.md denetim-istem.md saldiri-siniflari.md alan/*.md (10 alan eki)
  tests/               unittest; dış araçlar sahte betiklerle taklit edilir
```

## Veri yerleri

- Ayar: `$XDG_CONFIG_HOME/guvenlik/` (`~/.config/guvenlik/`): `kapsam.json`, `cihazlar.json`, `yetkiler.json`,
  `ayar.json`; paketin yazdığı dosyalar 0600.
- Koşular: `$XDG_DATA_HOME/guvenlik/kosular/<YYYYmmdd-HHMMSS>-<tur>-<hedef-kisa>/`
  içinde `ham/` (araç çıktıları), `bulgular.json`, `rapor.md`, `kosu.json` (komut, sürüm, süre, atlananlar).
- Ağ envanteri geçmişi: `$XDG_DATA_HOME/guvenlik/ag/envanter-<tarih>.json` ve `son.json`.
- Bulgu durumu (açık/düzeltildi/yanlış-pozitif/kabul): `$XDG_DATA_HOME/guvenlik/durum.json`, parmak izine göre.
- Genel rapor: `$XDG_DATA_HOME/guvenlik/genel-rapor.md`. Yineleme sayaçları: `sinir.json` (yalnız komut özetleri).
- `GUVENLIK_EV` ortam değişkeni hepsini tek köke taşır (testler bunu kullanır).

## Ortak bulgu biçimi

```json
{"id": "G-<parmak izinin ilk 8 hanesi>", "parmak_izi": "sha256(arac|kural|konum|hedef)",
 "arac": "gitleaks", "tur": "sir|sast|bagimlilik|yapilandirma|web|ag|yerel|denetim",
 "ciddiyet": "kritik|yuksek|orta|dusuk|bilgi", "baslik": "...", "aciklama": "...",
 "konum": "dosya:satir | url | ip:port", "kanit": "maskelenmiş kısa alıntı",
 "oneri": "...", "kaynak": ["CVE-…", "CWE-…", "url"], "durum": "acik"}
```

Ciddiyet eşlemesi araçtan araca tabloyla yapılır (`bulgu.py`). Aynı parmak izi tek bulgudur (araçlar arası
tekilleştirme: aynı dosya:satır + aynı CWE).

## Komutlar

```
guvenlik araclar [--kur-komutu]           hangi araç var/yok; eksikler için resmi pacman komutu
guvenlik kur [--kuru] [--uzerine]         komutu ve skill'i kurar, kasa yolunu yazar; farklı dosyayı --uzerine
                                          verilmeden ezmez (eskisi .yedek)
guvenlik kapsam liste|ekle|sil            ekle <hedef> [--seviye pasif|kesif] [--not ..] [--genel]
                                          hedef: dizin, URL, host, IP, CIDR (en çok /16). Dizin ve loopback onaysız;
                                          ötekiler onay ister. Genel hedef ayrıca --genel ile sahiplik beyanı ister.
guvenlik cihaz liste|ekle|sil             ekle <ad> --sinif bilgisayar|sunucu|telefon|modem|iot|diger
                                          --yerel|--ip ..|--mac ..|--alan .. [--servis URL]... [--not ..]
guvenlik yetki liste|ver|geri-al          ver <cihaz> --tur web-tarama|web-enjeksiyon|riskli [--servis URL]
                                          [--sure DAKIKA]; geri-al <cihaz> [--tur ..] [--servis URL]
guvenlik kod <dizin>                      gitleaks, osv-scanner, bandit (py), yerleşik sır deseni taraması
guvenlik web <url> [--seviye pasif|kesif|aktif] [--parametre AD]
                                          yerleşik başlık/çerez/CORS/TLS; testssl.sh; nikto (aktif); zaproxy baseline
                                          (varsa); sqlmap --batch --level 1 (aktif, yalnız verilen parametre);
                                          gobuster dir (aktif, küçük yerleşik kelime listesi)
guvenlik ag denetle [--cihaz ..|--host ..] [--derin]
                                          keşif + kayıtlı cihazlar ve bu makine + zayıf ayar + öncekine göre fark
guvenlik ag kesfet [--cidr ..]            varsayılan: yerel alt ağ (ip route). nmap -sn (root'suz) ya da yerleşik
                                          TCP ping; MAC/üretici (ip neigh + nmap), ad (mDNS/rDNS)
guvenlik ag tara [--cihaz ..|--host ..|--yerel] [--derin]
                                          yalnız kayıtlı cihazlar. nmap -sT -sV --top-ports 1000 (derin: -p-), NSE
                                          salt okunur betikler (açık liste); zayıf ayar ve yönetim paneli denetimi
guvenlik ag fark                          yeni/kaybolan cihaz, yeni/kapanan port, servis sürümü, yeni bulgu
guvenlik ev [--sifirla]                   ev ağı tam otomatik: çıkış noktası (modem) MAC'iyle tanınan ağda tek blanket
                                          onay; cihazları otomatik bulup kaydeder, salt okunur tarar, modem/IoT/telefon
                                          dahil web panellerinde aktif test; en içten (veri) dışa (modem) katmanlı
                                          ev-rapor.md. --sifirla: blanket onayı geri alır
guvenlik usb                              USB ile bağlı kendi telefon/tabletinin salt-okunur duruşu (adb/ideviceinfo):
                                          OS sürümü, güvenlik yaması, şifreleme, ADB-over-TCP, root, parola kilidi.
                                          Sömürmez, parola denemez; onay istemez (yerel gibi). Güven vermemiş cihaz zorlanmaz
guvenlik katalog [arama] [--kategori ..]  güvenlik tekniği kataloğu; bu paketin yapabildiği işler ve komutları
guvenlik oneri "<istek>"                  serbest isteği komutlara eşle (ağsız, deterministik; kapsam dışını reddeder)
guvenlik operasyon baslat [--dizin D]... [--ag]
                                          yerel + USB + kod (+ --ag ile ev) tek koşuda; 6 katmanlı operasyon-rapor.md
                                          ve plan.json. --ag yoksa ağa dokunmaz
guvenlik kanit topla --cihaz <ad>|--host <ip>|--usb <seri>
                                            anonim kanıt topla; liste|goster|dogrula
guvenlik ikili <dosya> [--firmware]         ikili dosya/APK/firmware denetimi (ELF korumaları, gömülü sır)
guvenlik veri                               veri/hesap katmanı: ev klasörü kimlik/anahtar/geçmiş/izin denetimi
guvenlik varlik kesfet [--dizin D]...      uzak sunucu/alan adı adayları (ağsız; kapsama eklemez)
guvenlik yerel                            lynis audit system --quick (root'suz kısım), ss -tulpn ile 0.0.0.0
                                          dinleyenler, güvenlik duvarı ve gelen varsayılanı; lynis'in dış sorguları kapalı
guvenlik kosular [--son N]                geçmiş koşular
guvenlik bulgular [--kosu ..] [--ciddiyet orta+] [--durum acik] [--json]
guvenlik goster <bulgu-id>                tek bulgu, ham kanıt yolu
guvenlik isaretle <bulgu-id> duzeltildi|yanlis-pozitif|kabul [--not ..]
guvenlik rapor [--kosu ..] [--genel]      rapor.md yolu + kısa özet; --genel: son koşular + yeniden bakılmamış açıklar, tek
                                          rapor, bakılmayan alanları da yazar
guvenlik duzelt <bulgu-id>                kodlama ajanına verilecek düzeltme özeti (dosya, satır, öneri,
                                          doğrulama komutu); --devret ile `bellek devret` önerisi yazdırır
guvenlik bellege [--kosu ..] [--esik yuksek]
                                          eşik üstü açık bulguları `bellek task add "guvenlik: …"` ile yazar;
                                          aynı parmak izi ikinci kez yazılmaz (durum.json'da işaret)
guvenlik yeniden <kosu>                   aynı koşuyu tekrarlar; aynı yere yeniden bakılıp görülmeyeni
                                          `duzeltildi` işaretler, bakılamayanı açık bırakır
                                          (denetim koşusu yeniden çalıştırılmaz: yeni denetim başlatılır)
guvenlik denetim baslat <dizin> [--profil hizli|standart|derin] [--yol P]... [--butce N]
guvenlik denetim durum|birimler|birim|birim-ekle|ata|istem|isle|karar|elestirmen|dogrula|rapor|sema
guvenlik kum [--denetim D --ajan A] [--hedef DIR] [--kopya] [--kanit REL]... [--ro DIR]... [--ortam AD=DEGER]...
             [--cpu --bellek --sure --dosya-boyutu --surec --disk] -- <komut>
```

Bütün komutlar `--json` verir. Varsayılan çıktı en çok ~20 satır özettir.

## Skill (SKILL.md)

- `name: guvenlik`, `description`: tek cümle, tetik sözcükleri içerir (güvenlik taraması, zafiyet, açık,
  pentest, sızma testi, ev ağı, açık port, gizli anahtar sızıntısı, security scan, vulnerability).
- Gövde kısa (≤ 70 satır, `tests/test_skill.py` denetler): iş akışı, kapsam kuralı, seviye kuralı, hangi rehberin ne zaman okunacağı,
  döngü bekçisi kuralı (aynı komutu aynı hedefe 3 kez sonuçsuz çalıştırma; dur ve kullanıcıya özet ver),
  PoC sınırı (açığı kanıtla, sömürme; veri silme/değiştirme yok, DoS yok), düzeltme döngüsü
  (duzelt → kodlama → testler → `guvenlik yeniden`).
- `guvenlik kur` Claude Code ve OpenCode klasörlerine yazar; `bellek ortak --uygula` öteki CLI'lara da dağıtır.

## Rehberler

Her rehber bir PentAGI uzman ajanının görevini ajana tarif eder: `kod.md` (kod denetçisi: bulguları önceliklendir,
yanlış pozitifi ayır, sır bulunca döndürme/iptal öner), `web.md` (OWASP Top 10 kontrol listesi, hangi seviye ne
yapar), `ag.md` (ev ağı: modem yönetim paneli, UPnP, WPS, varsayılan parola, IoT ayrı ağ önerisi, fark takibi),
`yerel.md`, `duzeltme.md` (düzeltme özeti → test → yeniden tarama), `bulgu-dogrulama.md` (kanıtla, sömürme;
üç karar, ciddiyet ölçeği, kaçınılacaklar). Denetim rehberleri aşağıda.

## Kaynak öncelikli denetim (0.2)

Araç taraması bilinen kalıpları bulur; mantık, yetki ve güven sınırı açıklarını bulmaz. Cloudflare'in
security-audit-skill'inden (MIT, `UCUNCU-TARAF.md`) uyarlanan iş akışı bunu ajanların kendisine yaptırır; paket
yalnız deterministik kısmı taşır. Skill gövdesi bu yüzden yalnız birkaç satır büyüdü; ayrıntı `rehber/denetim.md`.

- **Kip:** soru ya da odaklı inceleme rehberlik kipidir (yalnız ilgili sınıf/alan bölümü okunur, koşu açılmaz).
  Tam denetim yalnız açık istekle.
- **Keşif** (`kesif.py`): git ref ve kirli ağaç, diller, alt sistemler, yüzey ipuçları, riskli çağrılar,
  önerilen alan ekleri. İpucu kanıt değildir.
- **Kapsama defteri** (`kapsama.json`): birim = yüzey × sınır × alt sistem × saldırı sınıfı (+ yaşam döngüsü).
  Kimlik, kanonik başvuruların yüzde kodlanıp `::` ile birleştirilmesidir; kısa kimlik `B-xxxxxxxx`. Durumlar
  `planli|uygulanamaz|kapsam_disi|ertelendi|inceleniyor|engellendi|kapsandi|aday`; her durumun alan kuralları
  doğrulayıcıda. Tohum: her alt sistem × 9 çekirdek sınıf + önerilen alan ekleri; `hizli` profilde tek alt sistem.
- **Roller ve bağımsızlık:** avcı (atanan birimler), aday doğrulayıcı, son doğrulayıcı, eleştirmen. Avcı kendi
  adayını doğrulayamaz; son doğrulayıcı kayıtta görev almamış olmalı; esaslı değişiklik yeni bir taze doğrulayıcı
  ister; eleştirmen avcı/doğrulayıcı olamaz. Yeniden atanan birim önceki ajana verilemez.
- **İstemler:** `denetim istem` rehber bloklarını (`dosya.md#Başlık`) olduğu gibi kopyalayan bir dosya yazar;
  alt ajana yalnız dosya yolu verilir. Böylece ana ajan bağlamı şişmez.
- **Kayıtlar:** `dogrulandi` (tam iz, gözlenen sonuç, ciddiyet; genel ≤ etki), `dogrulama-gerekli` (engel + plan,
  ciddiyetsiz), `reddedildi` (gerekçe). Yollar depo göreli ve hedefte var; satır dosyada var; iz `giris → yayilim →
  hedef`. Son onaylı doğrulanmış kayıtlar ortak bulgu biçimine (`tur: denetim`) de yazılır.
- **Tamamlanma:** rapor yalnız planlı/incelenen birim, bekleyen doğrulama ve doğrulayıcı hatası yoksa ve son av
  dalgasından sonra eleştirmen kuralı (hizli: 1; standart/derin: iki ayrı, ikisi de temiz) sağlanmışsa `tamam` olur;
  değilse `eksik` ve nedenleri raporun başındadır.
- **Önceki koşu:** yeni denetim aynı hedefin son denetimini okur. Kaynağı (sha256) aynı kalan doğrulanmış/doğrulama
  gerekli kayıtlar yeniden doğrulamaya taşınır, değişenler yeniden av birimi olur, kaynağı aynı reddedilen iddia
  yeniden önerilemez. Araya yarım bir koşu girse de taşınan kayıtlar zincirde kalır.
- **Kum** (`kum.py`): bwrap `--unshare-all --unshare-user --disable-userns --clearenv`, `/usr` ve izinli `/etc`
  dosyaları salt okunur, hedef `/hedef` salt okunur, `/calisma` yazılabilir. Sınırlar kum içinde küçük bir Python
  yardımcısıyla `setrlimit` sonra `execvp` (NPROC bwrap'ten önce konursa ad alanı açılamıyor). Ev dizini, hassas
  konumlar ve guvenlik veri dizini bağlanamaz. Kanıt aktarma: dizin tanıtıcılarıyla `O_NOFOLLOW` yürüme, düzenli
  dosya + tek bağ + boyut sınırı, okuma sonrası `fstat` yeniden denetimi, hedefte `O_EXCL` 0600.

## Testler

- Ayrıştırıcılar: her araç için test dosyasının içinde küçük, elle yazılmış örnek çıktı.
- Kapsam bekçisi: özel/genel ayrımı, CIDR içerme, seviye reddi, eski `aktif` kayıtların izin vermemesi.
- Cihaz, yetki, izin, onay: IP el değiştirme, süre dolumu, bozuk dosya, ret ve arıza yolları; onay sahte motorla.
- CLI uçtan uca: sahte araç betikleri geçici PATH'te; `GUVENLIK_EV` geçici klasör; bellek köprüsü sahte
  `bellek` betiğiyle (gerçek vault'a yazılmaz).
- Yerleşik web denetimi: `http.server` ile yerel sunucu.
- Denetim: kayıt doğrulayıcı, kanonik kimlik, defter durumları, bağımsızlık, eleştirmen kuralları, önceki koşu
  taşıma, rapor tamamlanma; kum: kanıt aktarma saldırıları (sembolik bağ, FIFO, sabit bağ, boyut), bwrap varsa
  yalıtım (ağ, salt okunur hedef, ev dizini, süre, disk).
- Depo kökündeki `tests/test_katalog.py` (gizlilik) geçmeli.

## 0.2'den geçiş

`--onay` kalktı. Eski `aktif` kapsam kayıtları aktif teste izin vermez, pasif ve keşif için geçerli kalır. Aktif test
için `cihaz ekle ... --servis <url>`, sonra bir kez `yetki ver`. `ag tara` için ev cihazlarını kaydedin.

## Katalog, niyet eşleştirme ve operasyon (0.8)

İki açık kaynak projeden yalnız fikir alındı (kod kopyalanmadı; bildirimler `UCUNCU-TARAF.md`): hackingtool'un
AI katmanı ve Decepticon'un kapsam→operasyon→katmanlı rapor akışı.

- **Katalog** (`katalog.py`): bu paketin gerçekten yapabildiği işlerin tek listesi (id, kategori, etiketler,
  komut, araç, onay). `guvenlik katalog [arama] [--kategori]` listeler; `guvenlik oneri "<istek>"` serbest metni
  etiket aramasıyla en çok 5 girişe eşler. Deterministik ve ağsızdır; model çağırmaz. Kapsam dışı istekler
  (DoS, kimlik avı, zararlı yazılım, parola kırma, hesap ele geçirme) ağa çıkmadan reddedilir. Katalog yalnız
  paket içi komutları önerir; kapsam bekçisi dışında araç çalıştırma önerilmez.
- **Operasyon** (`operasyon.py`): `guvenlik operasyon baslat [--dizin]... [--ag]` planı `plan.json`a yazar
  (yerel, usb, verilen kod dizinleri, `--ag` ile ev). Her adım normal koşu üretir; operasyon bulguları tek
  listede tekilleştirir, `bulgu.katman` benzeri kuralla altı katmana (veri, hesap, cihaz, servis, ağ, modem)
  yerleştirir, erişim zincirini görülen katmanlardan çıkarır ve `operasyon-rapor.md` yazar (yalnız açık
  bulgular, düzeltme/öneri yok, dış metin temizlenir). Bir adım hata verirse kalanlar sürer. `--ag` yoksa ağa
  istek gitmez. Operasyon koşusu `yeniden` ile çalıştırılmaz (adımlar kendi koşularında yeniden çalıştırılır).

## Veri/hesap katmanı, varlık keşfi, `oneri --uygula` (0.9)

- **`veri.py`:** Ev klasöründe salt okunur denetim: `.ssh` izinleri, özel anahtar izni ve parolasızlığı
  (`ssh-keygen -y -P ""`), `authorized_keys` dünya yazılabilirliği, düz metin kimlik dosyaları (`.git-credentials`,
  `.netrc`, `.aws/credentials`, `.pypirc`, `.npmrc`, `gh/hosts.yml`, Docker `config.json`), kabuk geçmişinde sır
  kalıbı, `.config/bellek` ve `.config/guvenlik` izinleri. Sır değeri hiçbir zaman yazılmaz. Ağa çıkmaz, onay istemez.
- **`varlik.py`:** Yerel ayarlardan (ssh known_hosts/config, git uzak adresleri, `/etc/hosts`) uzak hedef adayları
  çıkarır; özel adlar ve genel SaaS adları elenir. Ağa istek atmaz, kapsama eklemez (ekleme onaylıdır). Amaç VPS /
  alan adı gibi hedefleri kullanıcıya sormadan *görünür* kılmak; ekleme yine sahibin onayındadır.
- **`oneri --uygula`:** En iyi katalog eşleşmesini paket içi CLI ile çalıştırır; kapsam bekçisi, seviye ve onay
  kuralları değişmez. Hedef gerektiren girişler `--hedef`, sqlmap `--parametre` ister.
- **Operasyon:** Plan artık `veri` adımıyla başlar ve `--url` verilen kapsamdaki web hedeflerini (`web --seviye kesif`)
  ekler; böylece ev dışı sunucu/alan adı da aynı katmanlı rapora girer.

## İkili dosya, APK ve firmware (0.10)

EvrenLLM (hesap B ve C, deepseek-v4.1-flash high efor) ile yapılan tersine mühendislik araçları araştırmasının
(ImHex, Ghidra, Binary Ninja, Rizin & Cutter, x64dbg, GDB+Pwndbg, Frida, JADX, Binwalk) sonucu: yalnız Linux'ta,
resmi depoda, başsız ve salt okunur kullanılabilen araçlar gömüldü; ticari (Binary Ninja), Windows'a özgü (x64dbg),
GUI ağırlıklı (ImHex, Cutter) ve enjeksiyon yapan (Frida) araçlar paket dışı bırakıldı.

- **`ikili.py` + `guvenlik ikili <dosya> [--firmware]`:** dosya türü (ELF/PE/Mach-O/APK/firmware); yerleşik ELF
  güvenlik özellikleri (PIE, NX, RELRO/BIND_NOW, canary, W+X, saf Python yapı ayrıştırma); ikili/APK içeriğinde
  gömülü sır desenleri (değer yazılmaz) ve URL'ler; ELF/PE/Mach-O için `rizin` başlık + tehlikeli ithal; APK için
  `jadx` (geçici dizin, iş sonu silinir) manifest ve kaynak taraması; firmware/`--firmware` için `binwalk` tarama
  (çıkarma yok). GDB/Pwndbg statik checksec'i yerleşik ELF çözümüyle karşılandı; dış araç yoksa adım atlanır.
- **Operasyon:** `--dosya` ile `ikili` adımı; bulgular katmana (`sir` → veri, yapılandırma → modem/cihaz) düşer.
- Araştırma notları: `arac-arastirma` çalışma dizini (geçici); kalıcı özet bu bölümdedir.

## Kanıt toplama (0.11)

Kullanıcı isteği: "bulgu değil, kanıt" — açık bulunan bir hedefin gerçekten erişilebilir olduğu dosyayla gösterilir.
Üç Evren hesabı (hesap A → çekirdek, hesap B → kamera, hesap C → cihaz/Android) ayrı worktree dallarında paralel çalıştı;
lider kod birleştirdi, entegrasyonu yaptı ve test etti.

- **`kanit.py` (hesap A):** kanıt deposu `<veri>/kanit/<K-xxxxxxxxxx>/`; kayıtlar `kanit.json` + `kanitlar.json`
  indeksi; dosya adı güvenliği, 25 MB sınırı, 0600 dosya/0700 klasör, sha256+boyut doğrulama, `rapor_bolumu` (Kanıtlar)
  ve kısa CLI satırları; kayıt `kosu` alanıyla koşuya bağlanır.
- **`kanit_kamera.py` (hesap B):** anonim HTTP snapshot/MJPEG yolları, RTSP DESCRIBE 200 + ffmpeg tek kare; gerçek
  JPEG/PNG imza doğrulaması; HTML/JSON reddi; tüm istekler `bekci` kapısından.
- **`kanit_cihaz.py` (hesap C):** RFB anonim el sıkışma + Raw framebuffer → saf stdlib PNG (≤1920×1200); anonim FTP
  listesi + küçük dosya; `smbclient -N` paylaşım/dosya örneği; açık HTTP sayfa özeti; Android `getprop` yama metni +
  `screencap` PNG, şüpheli APK envanteri (erişilebilirlik/cihaz yöneticisi/mağaza dışı) + APK sha256/dosya.
  Kapsam dışı hedefte `KapsamHata` yutulmaz.
- **`kanit_toplama.py`:** port→kanıt yönlendirmesi; `cihaz_kanitlari`, `usb_kanitlari`, `ev_kanitlari`; bozuk yük
  toplamayı durdurmaz.
- **Entegrasyon (lider):** `guvenlik kanit liste|goster|dogrula|topla`; `ev` sonrası açık portlardan otomatik kanıt
  ve `ev-rapor.md`de Kanıtlar bölümü; `usb` yetkili Android'de kanıt; `operasyon --url` açık sayfa kanıtı; koşu
  raporlarına Kanıtlar; katalogda `kanit`.
- **Sınır:** yalnız anonim/salt okunur erişim; parola denemez, veri değiştirmez, hedefte kod çalıştırmaz. Kanıt
  dosyaları hassas olabilir ve veri dizininde (0600) kalır; rapora yol, sha256 ve özet yazılır.

## Saldırı, komut ve onarım (0.12)

Kullanıcı geri bildirimi: anonim salt-okunur kanıt zayıf parolayı / cihazda kod çalıştırmayı göstermiyor; paket
eski cihazları güvenli hale getirip yeni amaçla kullanabilmeli. Üç Evren hesabı (hesap A → parola, hesap B → komut,
hesap C → onar) ayrı dallarda sırayla çalıştı; lider çekirdeği ve CLI'yi birleştirdi.

- **Çekirdek:** `cihaz.py` web dışı servis şemalarını (ssh/ftp/telnet/smb/rtsp/vnc/rdp) her sınıfa açar, web
  http/https kapalı kalır; `servis_cihazi` ve `_hedef_host`. `yetki.py` `parola-dene` ve `cihaz-komut` süreli
  türlerini (tüm sınıflar, tür başına servis şemaları, 5–240 dk) ekler. `izin.servis_hedefi(servis, tur)` kayıt +
  yetki + süre + genel adres denetimini tek kapıda toplar.
- **`saldiri_parola.py` (hesap A):** sabit `DENEMELER` listesiyle HTTP (Basic/form), SSH (`sshpass -e`, `SSHPASS`),
  FTP, Telnet, RTSP, SMB denemeleri; kilitleme/ağ hatası/iptal/`en_cok` sınırları; başarıda maskeli kanıt yükü
  (parola değeri asla metne/kanıta girmez).
- **`komut.py` (hesap B):** `Oturum` (SSH `sshpass` + `SSHPASS`; kalıcı Telnet soketi), `calistir` (temiz çıktı,
  1 MB sınırı), `_tehlikeli_mi` filtresi (`guclu=True` ile bazıları, `passwd`/boru-çalıştırma her zaman yasak),
  `profiller_bilgi`, `kanit_yuku`, `dene_baglanti`.
- **`onar.py` (hesap C):** `plan_uret` (`sikilastir`, `openwrt`, `ev-sunucusu`, `sunucu`, `ozet`; determinist, her
  adımda `geri_al`), `bilgi_topla`, `uygula` (kuru/atlandı/hata/sinyal, tehlikeli komut reddi), `geri_al` (ters sıra),
  `kanit_yuku`; OpenWrt `sysupgrade` firmware yolu+sha256 gelmeden `elle_onay`.
- **CLI (lider):** `guvenlik parola`, `guvenlik komut dene|bilgi|calistir`, `guvenlik onar plan|bilgi|uygula`;
  parola yalnız `--parola-ortam` ya da 0600 `--parola-dosya`; `tests/test_saldiri_cli.py`.

## Oracle, kural motoru, yeniden test ve gürültü (0.13)

ARTEX (baarai/artex) ve PentAGI (vxcontrol/pentagi) incelemesi (`guvenlik-arastirma/rapor-artex.md`,
`rapor-pentagi.md`; lisanslar AGPL-3.0 — kod değil fikir/desen uyarlandı, bkz. `UCUNCU-TARAF.md`). Önce iki Evren
hesabı araştırmayı sırayla yaptı; sonra üç hesap ayrı worktree'lerde modülleri yazdı, lider entegre etti.

- **`kural.py` (hesap A):** `allow/deny/ask` kural motoru; argv önek kuralları yalnız tek basit komutta (`shlex`,
  sarmalayıcı/boru/yönlendirme/ikame reddi); `YASAK_REGEX` allow ile ezilemez, `GUCLU_REGEX` `guclu=True` ister;
  `komut._tehlikeli_mi` buna bağlandı.
- **`veri_cerceve.py` (hesap A):** nonce'lu veri çerçevesi, sohbet token/bidi/ANSI temizliği, enjeksiyon kalıpları;
  `komut.kanit_yuku` uyarıları; `rehber/denetim-istem.md#Güvenilmeyen içerik` tüm alt ajan istemlerinde.
- **`deney.py` (hesap A):** deterministik SQLi/zamanlama/yansıma oracle'ları (yalnız GET, sınırlı istek, kanıt yükü).
- **`yeniden_test.py` + `gurultu.py` (hesap C):** negatif kontrollü yeniden test kaydı + rapor bölümü; gürültü
  profilleri, araç hız bayrakları, token-bucket, 429/503 geri çekilme, süre/bayt bütçesi.
- **Çekirdek (lider):** `kanit.py` rol/alıntı/istek alanları, `paketle`/`paket_dogrula` ZIP paketi (manifest, sha256,
  CRC, zip-slip); `bulgu.py` `poe/dogrulama/karsi_kanit/guven_gerekcesi`; CLI `deney`, `yeniden-test`, `gurultu`,
  `kanit paketle|paket-dogrula`; katalog girdileri; testler.

## Sonraki sürümler

- `guvenlik pentagi`: kurulu bir PentAGI örneğine REST API ile akış başlatma, rapor alma, bulguları ortak
  biçime çevirme (isteğe bağlı, Docker gerektirir; token yalnız 0600 dosyada).
