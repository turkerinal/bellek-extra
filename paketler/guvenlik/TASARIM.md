# guvenlik — tasarım (0.4.0)

Kendi uygulamalarımızın ve ev ağımızın güvenliğini tarayan, bulguları bellek'e görev olarak yazan ve
düzeltmeyi kodlama ajanına yaptıran bellek-extra paketi. PentAGI'nin yeteneklerini (keşif → analiz →
doğrulama → rapor → düzeltme) ayrı bir LLM yığını kurmadan sağlar: düşünen ajan zaten kullanıcının CLI'ı
(OpenCode, Claude Code, agy); paket ona araçları, kapsam bekçisini, rehberleri ve ortak bulgu biçimini verir.

## İlkeler

1. **Bağlamı şişirmez.** MCP sunucusu yok (araç şemaları her oturumda bağlama girer). Tek bir skill vardır;
   oturuma yalnız tek satırlık açıklaması girer. Ayrıntılı rehberler `rehber/*.md` dosyalarındadır ve yalnız
   o iş yapılırken okunur. CLI çıktıları kısa özet verir; ham çıktı dosyada kalır.
2. **İstenince dolu dolu.** Kod (SAST, sır, bağımlılık, IaC, SBOM), web (TLS, başlık, DAST, aktif enjeksiyon
   denemesi), ev ağı (cihaz envanteri, port/servis, değişiklik takibi, modem denetimleri) ve yerel makine
   denetimi (lynis, dinleyen portlar) tek CLI'dadır.
3. **Kapsam bekçisi her şeyin önündedir.** Ağ ve web komutları hedef kapsam listesinde ya da kayıtlı cihazlarda değilse
   çalışmaz. Genel IP/alan adı yalnız kullanıcı sahipliğini beyan edip `kapsam ekle --genel` dediğinde girer.
4. **Seviyeler:** `pasif` (yalnız okuma: kod, yerel denetim, başlık okuma), `kesif` (port/servis tarama,
   güvenli şablonlar), `aktif` (sqlmap, nikto, dizin kaba kuvveti, saldırgan nuclei şablonları, ZAP aktif tarama).
   `aktif` izni kapsamdan değil, kayıtlı cihazın servisi için verilen yetkiden gelir (aşağıda). Modem, IoT, telefon ve
   `diger` sınıfı aktif teste kapalıdır.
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

## Kapsayıcıdaki araçlar (0.4)

- PATH'teki araç önce gelir; yoksa `kap.py` aynı komutu Docker ya da Podman kapsayıcısında çalıştırır. lynis ve bwrap hariç.
- İmajlar tabloda `sha256` kimliğiyle sabittir ve yalnız `araclar --hazirla` ile iner; tarama imaj indirmez
  (`--pull=never`). Sürüm yükseltmek tabloyu değiştirmektir. sqlmap'in resmi imajı, gobuster'ın sabit sürümlü imajı
  olmadığından ikisi tabloda yoktur; nmap imajı topluluğundur, resmisi yoktur.
- Kapsayıcı yetkisiz çalışır: bütün yetenekler düşürülür, kök dosya sistemi salt okunurdur, bellek, işlemci ve süreç
  sınırlıdır. Yalnız koşunun `ham/` klasörü ve aracın kendi önbelleği yazılabilir; taranan klasör aynı yolda salt okunurdur.
- Ağ: gitleaks, bandit ve syft'e ağ verilmez. Veritabanı indirenler köprü ağını kullanır. Hedefe gidenlerde hedefin adresi
  ana makinede çözülüp sabitlenir; hedef bu makineyse ana makinenin ağı açılır.
- Süre dolunca ya da kesilince kapsayıcı adıyla durdurulur. Uzak Docker sunucusu kabul edilmez.
- Kapsayıcının bıraktığı çıktıya, durduğu doğrulanmadan dokunulmaz; düz dosya ve dizin dışındaki her şey (sembolik bağ,
  FIFO) silinir ve adım hata sayılır. Doğrulanamazsa o klasör bir daha kullanılmaz.
- Kapsayıcıdaki nuclei, ZAP ve nikto adımı, hedefin tarama boyunca yanıt verdiği gösterilemezse hata sayılır; bulguları
  kalır ama eski bulgular düzelmiş sayılmaz. Bunun için ZAP ve nikto'dan sonra hedefe bir istek daha gider.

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
  | `web-tarama` | nikto, nuclei (`dos` hariç), gobuster | süresiz; istenirse 5 dakika - 90 gün |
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
- **Hız:** yerleşik istekler hedef başına saniyede en çok 10. Dış araçlar: nmap `--max-rate 100`, nuclei `-rl 20 -c 5`,
  nikto `-Pause 0.05`, sqlmap `--delay 0.1`, gobuster `-t 2 --delay 100ms`, ZAP'ta plan içinde 2 iş parçacığı ve 100 ms.
  testssl'in hız bayrağı yok.
- **Süre:** araç başına 900 sn (`ayar.json`, `zaman_asimi_sn`), `ag tara --derin` 4 katı; nikto en çok 600 sn, ZAP aktif
  tarama en çok 10 dakika. Süresi dolan ya da kesilen araç alt süreçleriyle birlikte kapatılır. `--derin` tek cihaz ister.

## Kalan riskler

- **Aynı kullanıcıyla çalışan ajan:** `cihazlar.json`, `yetkiler.json`, `kapsam.json` ve `ayar.json` dosyalarını elle
  değiştirebilir; `ayar.json` ile sahte bir kasa gösterip onayı atlatabilir. Dosyalar 0600'dür ama imzalı değildir.
- **Ortam değişkenleri:** `GUVENLIK_EV`, `XDG_CONFIG_HOME` ya da `HOME` başka bir klasörü gösterirse oradaki kayıtlar
  geçerli olur. Kasa yalnız `ayar.json`dan okunur; PATH'teki `bellek`e
  güvenilmez. PATH'teki sahte bir `ip` ya da `nmap` ise yine yanıltabilir.
- **Doğrudan araç:** aynı ajan nmap ya da sqlmap'i paket dışında da çalıştırabilir. Bu denetimler hataya ve yanıltılmış
  ajana karşıdır; işletim sistemi düzeyinde bir sınır değildir.
- **Kapsayıcı katmanı gerçek Docker ya da Podman ile denenmedi**, testler sahte komut kullanır. İlk kullanımda bir aracın
  imajı salt okunur kökle ya da farklı kullanıcıyla çalışmayabilir; adım hata yazar, sonuç temiz sayılmaz.
- **Kapsayıcı bir güven sınırıdır, garanti değildir.** Köklü Docker'da kapsayıcıdan kaçış root demektir; köksüz Podman
  önerilir. İmaj sabit olsa da içindeki yazılıma güvenilir. Hedef bu makineyken araç ana makinenin ağını görür.
- **Zorla öldürülen süreç:** guvenlik SIGKILL ile ölürse Docker kapsayıcısı, sonraki guvenlik komutu motoru kullanana
  kadar sürebilir (o zaman süresi geçmişse silinir). Podman'da süre sınırı motorun kendisindedir.
- **Ham çıktı:** nmap betik çıktısı (sayfa başlığı, dosya adı) rapora girmez, `ham/` ve ağ envanterinde durur.
- **Yerel ad:** `.lan`, `.local` ve noktasız adlar kapsayıcı açılırken yeniden çözülür; ad o arada başka bir cihaza
  dönerse keşif isteği oraya gidebilir. Aktif testte cihaz MAC adresiyle doğrulanır.
- **UPnP yönlendirmesi** iç adresiyle tanınır; o cihazın IP'si değişirse yeni bulgu gibi görünür.
- **Dış veri tabanı sorguları:** osv-scanner paket adlarını ve sürümlerini OSV'ye sorar. httpx ve nuclei alan adlı
  hedefi genel DNS'e de sorabilir. Makine adı yerelde çözülemiyorsa lynis çalıştırılmaz.
- **Duvar denetimi kayıtlı ayarı okur**, yüklü kuralları görmek root ister. Elle eklenmiş kural sonucu değiştirebilir.
- **Hız bayrakları gerçek araçlarla denenmedi.** Testler sahte betik kullanır; bir sürüm bayrağı tanımazsa adım hata
  verebilir ya da hız beklenenden farklı olabilir.
- **ARP verisi bayat olabilir.** Komşu tablosu eski MAC'i gösterebilir, ayrıca 5 saniye bellekte tutulur; MAC taklit de
  edilebilir. IP yeni el değiştirdiyse kısa süre yanlış cihaza istek gidebilir.

- **Dış araçların yolu:** nuclei ve nikto verilen adresin yol kısmının dışına, aynı sunucunun başka yollarına da bakar;
  onay metni bunu söyler. nuclei yalnız HTTP şablonlarıyla (`-pt http -ni`) çalışır, ZAP hedefin adresine sabitlenir.
  Bu sınırlar gerçek araçlarla denenmedi.
- **IP değişince bulgu kimliği de değişir:** ağ bulgusu IP ve portla (varsayılan parola riski yalnız IP'yle) tanınır.
  Cihazın IP'si değişirse eski bulgunun açık kaydı `bulgular` listesinde kalır, yenisi ayrı görünür. Genel rapor taşındığını bildiği cihazınkini yinelemez.
- **Yanıtsız kalan port:** açık bir port ilk yanıtsız taramada "bakılamadı" sayılır, cihaz yanıt verdiği hâlde ikinci
  taramada da yanıtsızsa kapanmış sayılır ve bulgusu düşer. Portu duvarla kapatmak da geçerli bir düzeltmedir; art arda
  iki paket kaybı ise bulguyu yanlışlıkla düşürebilir. Port yeniden yanıt verirse bulgu geri gelir.
- **"Düzeldi" kararı temkinlidir.** Bulguyu bulan denetim aynı hedefte aynı yere yeniden bakmadıysa (araç yok, yetki dar,
  cihaz ya da sunucu yanıtsız, tarayıcı farklı) bulgu açık kalır; elle `isaretle` gerekir. 0.2'nin ağ koşuları hangi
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
    kap.py zayif.py    kapsayıcıdaki araçlar; cihazların salt okunur zayıf ayar denetimi
    cihaz.py yetki.py  cihaz listesi ve test yetkileri
    izin.py onay.py    izin kararı; bellek motorundan insan onayı
    bekci.py sinir.py  ağ kapısı; yineleme ve hız sınırları
    temiz.py           dış metni zararsızlaştırma
    karsilastir.py     eski bulgu düzeldi mi: `yeniden` ve genel raporun ortak kuralı
    kurulum.py         `kur`: komut, skill, kasa yolu
    denetim.py         kapsama defteri, kayıt doğrulayıcı, bağımsızlık, istem kurma, denetim raporu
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
guvenlik araclar [--kur-komutu]           hangi araç nerede (yerel, kapsayıcı, yok); eksikler için resmi pacman komutu
  --hazirla [AD ...] | --kaldir [--kuru]  eksiklerin kapsayıcı imajlarını indirir | imajları ve önbelleği siler
guvenlik kur [--kuru] [--uzerine]         komutu ve skill'i kurar, kasa yolunu yazar; farklı dosyayı --uzerine
                                          verilmeden ezmez (eskisi .yedek)
guvenlik kapsam liste|ekle|sil            ekle <hedef> [--seviye pasif|kesif] [--not ..] [--genel]
                                          hedef: dizin, URL, host, IP, CIDR (en çok /16). Dizin ve loopback onaysız;
                                          ötekiler onay ister. Genel hedef ayrıca --genel ile sahiplik beyanı ister.
guvenlik cihaz liste|ekle|sil             ekle <ad> --sinif bilgisayar|sunucu|telefon|modem|iot|diger
                                          --yerel|--ip ..|--mac ..|--alan .. [--servis URL]... [--not ..]
guvenlik yetki liste|ver|geri-al          ver <cihaz> --tur web-tarama|web-enjeksiyon|riskli [--servis URL]
                                          [--sure DAKIKA]; geri-al <cihaz> [--tur ..] [--servis URL]
guvenlik kod <dizin> [--hizli]            gitleaks, osv-scanner, trivy fs (vuln,secret,misconfig), bandit (py),
                                          semgrep (varsa, --config auto yerine yerel kurallar/p/default),
                                          syft SBOM, yerleşik sır deseni taraması
guvenlik web <url> [--seviye pasif|kesif|aktif] [--parametre AD]
                                          yerleşik başlık/çerez/CORS/TLS; testssl.sh; httpx (kesif); nikto (aktif); nuclei
                                          (varsa; kesif: -severity, saldırgan etiketler hariç); zaproxy baseline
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

## Sonraki sürümler

- `guvenlik pentagi`: kurulu bir PentAGI örneğine REST API ile akış başlatma, rapor alma, bulguları ortak
  biçime çevirme (isteğe bağlı, Docker gerektirir; token yalnız 0600 dosyada).
