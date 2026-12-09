# guvenlik — tasarım (0.2.0)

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
3. **Kapsam bekçisi her şeyin önündedir.** Ağ ve web komutları hedef kapsam listesinde değilse çalışmaz.
   Kapsam dışı genel IP/alan adı yalnız kullanıcı sahipliğini beyan edip `kapsam ekle --genel` dediğinde girer.
4. **Seviyeler:** `pasif` (yalnız okuma: kod, yerel denetim, başlık okuma), `kesif` (port/servis tarama,
   güvenli şablonlar), `aktif` (sqlmap, nikto, dizin kaba kuvveti, saldırgan nuclei şablonları). `aktif` her
   çalıştırmada `--onay` ister ve hedefin kapsam kaydı `aktif` seviyesine izin vermelidir. Ev ağındaki
   cihazlara (modem, IoT) varsayılan üst seviye `kesif`tir.
5. **Root çalıştırmaz.** Paket hiçbir zaman sudo çağırmaz. Eksik araçlar için yalnız resmi depolardan
   (`pacman -S`, Arch/CachyOS resmi depoları; AUR yasak) kurulum komutunu yazdırır. Root gerektiren tarama
   türleri (nmap -sS, -O, arp-scan) yerine root'suz karşılıkları kullanılır (nmap -sT, -sn TCP/ARP ping
   yerine bağlantı denemesi); root'lu türler yalnız kullanıcı kendisi çalıştırırsa.
6. **Yalnız Python standart kütüphanesi.** Dış araç yoksa ilgili adım "atlandı: <araç> yok" diye raporlanır,
   hata vermez. Yerleşik (araçsız) denetimler her zaman çalışır: HTTP güvenlik başlıkları, çerez bayrakları,
   CORS, TLS sürümü/sertifika süresi (ssl modülü), basit sır desenleri, açık port bağlantı denemesi.
7. **Gizlilik.** Kod herkese açık depodadır: kişisel veri, mutlak ev yolu yok. Tarama çıktıları depoya değil
   kullanıcının veri klasörüne yazılır. Bulgulardaki sır değerleri maskelenir (ilk 4 karakter + `…`).
8. **Hedef kodu kumsuz çalışmaz.** Denetimde hedefin denetlediği derleme/test/fikstür yalnız `guvenlik kum`
   içinde (bubblewrap: ağ yok, boş ortam, hedef salt okunur, tek yazılabilir yer ajanın çalışma dizini,
   CPU/bellek/süreç/dosya/süre/disk sınırları) çalışır. bwrap yoksa komut çalışmaz; aday `dogrulama-gerekli` kalır.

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
    denetim.py         kapsama defteri, kayıt doğrulayıcı, bağımsızlık, istem kurma, denetim raporu
    kesif.py           deterministik keşif (diller, alt sistemler, yüzey ipuçları, riskli çağrılar)
    kum.py             bubblewrap kumu ve güvenli kanıt aktarma
    ayristicilar/      her dış aracın JSON/XML çıktısı → ortak bulgu
  UCUNCU-TARAF.md      Cloudflare security-audit-skill MIT bildirimi
  sablon/
    guvenlik           PATH'e kopyalanan sarmalayıcı (@GUVENLIK_DIZIN@ yer tutucusu)
    skill/guvenlik/SKILL.md
  rehber/              ihtiyaç anında okunan oyun kitapları
    kod.md web.md ag.md yerel.md duzeltme.md bulgu-dogrulama.md
    denetim.md denetim-istem.md saldiri-siniflari.md alan/*.md (10 alan eki)
  tests/               unittest; dış araçlar sahte betiklerle taklit edilir
```

## Veri yerleri

- Ayar ve kapsam: `$XDG_CONFIG_HOME/guvenlik/` (`~/.config/guvenlik/`), `kapsam.json` 0600.
- Koşular: `$XDG_DATA_HOME/guvenlik/kosular/<YYYYmmdd-HHMMSS>-<tur>-<hedef-kisa>/`
  içinde `ham/` (araç çıktıları), `bulgular.json`, `rapor.md`, `kosu.json` (komut, sürüm, süre, atlananlar).
- Ağ envanteri geçmişi: `$XDG_DATA_HOME/guvenlik/ag/envanter-<tarih>.json` ve `son.json`.
- Bulgu durumu (açık/düzeltildi/yanlış-pozitif/kabul): `$XDG_DATA_HOME/guvenlik/durum.json`, parmak izine göre.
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
guvenlik kapsam liste|ekle|sil            ekle <hedef> --seviye pasif|kesif|aktif [--not ..] [--genel]
                                          hedef: dizin, URL, host, IP, CIDR. Özel ağlar (RFC1918, loopback)
                                          --genel istemez; genel hedef sahiplik beyanı ister.
guvenlik kod <dizin> [--hizli]            gitleaks, osv-scanner, trivy fs (vuln,secret,misconfig), bandit (py),
                                          semgrep (varsa, --config auto yerine yerel kurallar/p/default),
                                          syft SBOM, yerleşik sır deseni taraması
guvenlik web <url> [--seviye kesif|aktif --onay]
                                          yerleşik başlık/çerez/CORS/TLS; testssl.sh; nikto (aktif); nuclei
                                          (varsa; kesif: -severity, saldırgan etiketler hariç); zaproxy baseline
                                          (varsa); sqlmap --batch --level 1 (aktif, yalnız verilen parametre);
                                          gobuster dir (aktif, küçük yerleşik kelime listesi)
guvenlik ag kesfet [--cidr ..]            varsayılan: yerel alt ağ (ip route). nmap -sn (root'suz) ya da yerleşik
                                          TCP ping; MAC/üretici (ip neigh + nmap), ad (mDNS/rDNS)
guvenlik ag tara [--host ..] [--derin]    nmap -sT -sV --top-ports 1000 (derin: -p-), NSE güvenli betikler
                                          (default,safe); UPnP, telnet, SMB, açık yönetim paneli denetimi
guvenlik ag fark                          son iki envanter: yeni cihaz, kaybolan cihaz, yeni/kapanan port
guvenlik yerel                            lynis audit system --quick (root'suz kısım), ss -tulpn ile 0.0.0.0
                                          dinleyenler, güvenlik duvarı durumu (nft/ufw/firewalld okunabiliyorsa)
guvenlik kosular [--son N]                geçmiş koşular
guvenlik bulgular [--kosu ..] [--ciddiyet orta+] [--durum acik] [--json]
guvenlik goster <bulgu-id>                tek bulgu, ham kanıt yolu
guvenlik isaretle <bulgu-id> duzeltildi|yanlis-pozitif|kabul [--not ..]
guvenlik rapor [--kosu ..]                rapor.md yolu + kısa özet
guvenlik duzelt <bulgu-id>                kodlama ajanına verilecek düzeltme özeti (dosya, satır, öneri,
                                          doğrulama komutu); --devret ile `bellek devret` önerisi yazdırır
guvenlik bellege [--kosu ..] [--esik yuksek]
                                          eşik üstü açık bulguları `bellek task add "guvenlik: …"` ile yazar;
                                          aynı parmak izi ikinci kez yazılmaz (durum.json'da işaret)
guvenlik yeniden <kosu>                   aynı koşuyu tekrarlar, düzelenleri `duzeltildi` işaretler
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
- `bellek ortak --uygula` ile öteki CLI'lara da dağıtılır (AGENTS.md kurulum adımı).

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

- Ayrıştırıcılar: her araç için `tests/ornekler/` içinde küçük, elle yazılmış örnek çıktı.
- Kapsam bekçisi: özel/genel ayrımı, CIDR içerme, seviye reddi, `--onay` zorunluluğu.
- CLI uçtan uca: sahte araç betikleri geçici PATH'te; `GUVENLIK_EV` geçici klasör; bellek köprüsü sahte
  `bellek` betiğiyle (gerçek vault'a yazılmaz).
- Yerleşik web denetimi: `http.server` ile yerel sunucu.
- Denetim: kayıt doğrulayıcı, kanonik kimlik, defter durumları, bağımsızlık, eleştirmen kuralları, önceki koşu
  taşıma, rapor tamamlanma; kum: kanıt aktarma saldırıları (sembolik bağ, FIFO, sabit bağ, boyut), bwrap varsa
  yalıtım (ağ, salt okunur hedef, ev dizini, süre, disk).
- Depo kökündeki `tests/test_katalog.py` (gizlilik) geçmeli.

## Sonraki sürümler (0.3+)

- `guvenlik pentagi`: kurulu bir PentAGI örneğine REST API ile akış başlatma, rapor alma, bulguları ortak
  biçime çevirme (isteğe bağlı, Docker gerektirir; token yalnız 0600 dosyada).
- Zamanlanmış `ag fark` (kullanıcı isterse; OnFailure=hata-bildir@ ile).
