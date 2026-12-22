# guvenlik — kurulum talimatı (LLM için)

Bu klasör, kişisel uygulamaların kodunu, web uygulamalarını, ev ağını ve bu makineyi güvenlik açısından tarayan
ve kaynak koduna dayalı ajan denetimini yürüten bir araç takımıdır. Bir yığın kurmaz: düşünen ajan zaten sizsiniz (OpenCode, Claude Code, agy). Paket size araçları,
**kapsam bekçisini**, ortak bulgu biçimini, uzman rehberlerini ve bellek köprüsünü verir.

Kullanıcı sizi bu klasöre yönlendirdiyse göreviniz şudur: önkoşulları denetle, testleri çalıştır, sarmalayıcıyı ve
skill'i kur, eksik araçları kullanıcıya **resmi depolardan** kurdur, ilk kapsam kaydını birlikte yap ve küçük bir
deneme taramasıyla çalıştığını göster. Kullanıcıyla Türkçe konuş. **Kurulum isteği onay sayılır: ne yaptığınızı
söyleyin, adım adım yeniden sormayın.** Kapsama hedef eklemeyi, taramayı ve aşağıda onay istenen adımları yine sorun.

## Kesin kurallar

- **Bu paket hiçbir zaman `sudo` çalıştırmaz.** Araç kurulumunda yalnız resmi Arch/CachyOS depolarından
  `pacman -S` komutunu yazdırırsınız; komutu kullanıcı kendisi çalıştırır. AUR ve resmi olmayan kaynaklar yasak.
- **Kapsam dışına istek gitmez.** Ağ ve web komutları kapsam listesine sorar; bekçi reddederse etrafından dolaşma
  (curl, nmap, sqlmap'i doğrudan çalıştırma). Genel IP/alan adı yalnız kullanıcı sahipliğini açıkça beyan edip
  `--genel` verdiğinde eklenir.
- **Seviye:** `pasif` (yalnız okuma), `kesif` (port/servis, güvenli şablonlar), `aktif` (sqlmap, nikto, dizin kaba
  kuvveti). `aktif` her çalıştırmada `--onay` ister. Modem ve IoT cihazlarında `aktif` önerme.
- **PoC sınırı:** açığı kanıtla, sömürme. Veri silme/değiştirme, hesap ele geçirme, DoS, kalıcılık yok.
- **Sırlar:** sır değerini sohbete, göreve, commit iletisine yazma. Kanıttaki bilinen belirteç biçimleri
  (AWS, GitHub, Telegram, özel anahtar…) maskelenir (ilk 4 karakter + `…`); genel parola/DSN değerleri
  maskelenmemiş olabilir, paylaşmadan önce `guvenlik goster` çıktısını denetle.
  Gerçek bir sır bulunduysa kullanıcıya **iptal edip döndürmesini** söyle; git geçmişinden silmek tek başına yetmez.
- **Bağlamı şişirme:** rehber dosyalarını yalnız o iş yapılırken oku; tüm taramaları tek turda anlatma.

## 1. Önkoşullar

```sh
python3 --version        # 3.10 ya da üstü
bellek --help >/dev/null && echo bellek-tamam   # isteğe bağlı: bellek köprüsü için
```

Araç durumunu gör:

```sh
python3 -m guvenlik araclar --kur-komutu
```

Yerleşik denetimler (başlık, çerez, CORS, TLS, sır deseni, TCP yoklama, `ss`) **hiçbir araç olmadan** çalışır.
Dış araçlar yalnız derinlik katar.

## 2. Testler

Bu klasörde çalıştır; hepsi geçmeli:

```sh
python3 -m unittest discover -s tests -q
```

Geçmezse hatayı kullanıcıya kısa bildir ve kuruluma devam etme.

## 3. Sarmalayıcı

```sh
GUVENLIK_DIZIN="$(pwd)"
mkdir -p ~/.local/bin
sed "s|@GUVENLIK_DIZIN@|$GUVENLIK_DIZIN|" sablon/guvenlik > ~/.local/bin/guvenlik
chmod 755 ~/.local/bin/guvenlik
guvenlik --surum
```

`~/.local/bin` PATH'te değilse kullanıcıyla PATH'teki başka bir dizini seçin. Sarmalayıcı `/usr/bin/python3`
kullanır; Python başka yerdeyse o satırı kullanıcıyla düzeltin. Klasör sonradan taşınırsa sarmalayıcıyı yeniden üretin
(ya da ortamda `GUVENLIK_DIZIN` verin).

## 4. Skill

Skill, ajana paketin ne zaman kullanılacağını söyler; bağlama yalnız tek satırlık açıklaması girer.

```sh
for d in ~/.claude/skills ~/.config/opencode/skills; do
  mkdir -p "$d/guvenlik" && cp sablon/skill/guvenlik/SKILL.md "$d/guvenlik/SKILL.md"
done
bellek ortak --uygula        # bellek varsa öteki CLI'lara da dağıtır; yoksa atlanır
```

`~/.claude/skills/guvenlik/SKILL.md` hedefte varsa önce kullanıcıya gösterin; kullanıcı düzenlemiş olabilir.

## 5. Araçlar (isteğe bağlı, resmi depolardan)

`guvenlik araclar --kur-komutu` çıktısındaki komutu kullanıcıya göster; sen çalıştırma. Önerilenler:

- **Kod:** `gitleaks`, `osv-scanner`, `trivy`, `bandit`, `syft`
- **Web:** `testssl.sh`, `nikto`, `zaproxy`, `sqlmap`, `gobuster` (aktif), `nuclei` (resmi depoda yok; atlanır)
- **Ağ:** `nmap`
- **Yerel:** `lynis`
- **Denetim kumu:** `bubblewrap` (`bwrap`). Yoksa `guvenlik denetim` yine çalışır ama hedef kodu çalıştırılmaz;
  yerel kanıt gereken adaylar `dogrulama-gerekli` kalır.

Kurulumdan sonra tekrar `guvenlik araclar` ile doğrula. Kumu denemek için (ağ yok, ev dizini görünmez):

```sh
guvenlik kum -- sh -c 'echo $HOME; ls /home 2>&1 | head -1'
```

## 6. İlk kapsam kaydı

Kullanıcıya sor ve yalnız onayladığı hedefleri ekle:

```sh
guvenlik kapsam ekle <proje dizini>                     # kod: kapsam gerekmez ama izlenecek hedef olsun
guvenlik kapsam ekle 192.168.1.0/24 --seviye kesif      # ev ağı (kendi alt ağınız)
guvenlik kapsam ekle http://127.0.0.1:3000/ --seviye kesif   # yerel uygulama
guvenlik kapsam liste
```

Genel bir alan adı yalnız kullanıcı "bu benim / yazılı iznim var" dediğinde:

```sh
guvenlik kapsam ekle <alan-adı> --seviye pasif --genel
```

## 7. Deneme

```sh
guvenlik kod . --hizli          # bu klasörün kendisi: temiz çıkmalı (tests/ .guvenlik-yoksay ile elenir)
guvenlik yerel                  # bu makine: dinleyen portlar, güvenlik duvarı
guvenlik bulgular
```

Kullanıcıya özeti göster: kaç bulgu, en yüksek ciddiyet, rapor yolu. Ev ağı için ilk keşif:

```sh
guvenlik ag kesfet
guvenlik ag tara --host <modem ip>        # yalnız kesif seviyesi
guvenlik ag fark
```

Projelerde testlerde kasıtlı sahte anahtar varsa `.guvenlik-yoksay` dosyasını önerin (`tests/` gibi); bulguları
tek tek yanlış-pozitif işaretlemek yerine bu dosya kalıcıdır.

## 8. bellek köprüsü (isteğe bağlı)

`bellek` PATH'teyse açık bulgular görev olarak yazılabilir:

```sh
guvenlik bellege --esik yuksek --kuru   # önce göster
guvenlik bellege --esik yuksek          # yaz (aynı bulgu ikinci kez yazılmaz)
```

Bellek başka yerdeyse `~/.config/guvenlik/ayar.json` içine `"bellek_vault": "<vault dizini>"` ya da
`"bellek_komutu": "..."` yaz.

## 9. Düzeltme döngüsü

```sh
guvenlik duzelt <bulgu-id>              # dosya, satır, öneri, doğrulama komutu
# düzeltmeyi yap (ya da kullanıcı onayıyla `bellek devret`)
# projenin testlerini çalıştır
guvenlik yeniden <koşu>                 # görülmeyen bulgular düzeltildi olur
```

Rehberler: `rehber/kod.md`, `rehber/web.md`, `rehber/ag.md`, `rehber/yerel.md`, `rehber/duzeltme.md`,
`rehber/bulgu-dogrulama.md`.

## 10. Kaynak öncelikli denetim (isteğe bağlı)

Araç taramasının bulamadığı mantık, yetki ve güven sınırı açıkları için. Alt ajan açabilen bir CLI (OpenCode,
Claude Code) gerekir; tek ajanla yalnız `hizli` profil anlamlıdır ve bağımsız doğrulama eksik kalır. Akış
`rehber/denetim.md`'dedir; kısaca:

```sh
guvenlik denetim baslat <proje dizini>    # keşif + kapsama defteri; aynı hedefin önceki denetimini okur
guvenlik denetim durum                    # sayımlar ve sonraki adım
guvenlik denetim rapor                    # rapor.md, bulgu-ayrinti.md, dogrulama-gereken.md
```

Tam denetim çok alt ajan çalıştırır (kota harcar); kullanıcı açıkça istemeden başlatma.

## Kaldırma

```sh
rm ~/.local/bin/guvenlik
rm -rf ~/.claude/skills/guvenlik ~/.config/opencode/skills/guvenlik
rm -r ~/.config/guvenlik ~/.local/share/guvenlik
```

Kurulan dış araçlar isteğe bağlıdır; kaldırmak için kullanıcı `pacman -Rs <paket>` çalıştırır (bağımlılık denetimi
temiz çıkmalı).
