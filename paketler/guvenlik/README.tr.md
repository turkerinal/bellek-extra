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
```

Her komut `--json` verir. Çıkış kodları: `0` tamam, `1` hata, `2` kapsam bekçisi reddi / kullanım hatası.

## Veri

`~/.config/guvenlik/kapsam.json` (0600). Koşular ve durum `~/.local/share/guvenlik/` altında. `GUVENLIK_EV` ikisini
tek köke taşır (testler bunu kullanır). Bulgulardaki göreli yollar proje köküne göredir.

## Etik

Yalnız sahibi olduğunuz ya da yazılı izniniz olan sistemlerde kullanın; kapsam bekçisi bu yüzden var. Bulguyu
kanıtlayın, sömürmeyin: veri silme/değiştirme, hesap ele geçirme, hizmet engelleme (DoS) yok.
