# telegram-yonlendirici

Tek Telegram sohbeti üzerinden kişisel bir asistanla konuşursunuz. Telegram'dan gelen her mesaj tek, hiç kapanmayan
bir **asistan oturumuna** gider. Asistan işi kendisi yapmaz: sizin adınıza yeni bir iş oturumu açar ya da süren bir
oturuma yazar; bot o işleri izler, iş bitince sonucu asistana iletir, asistanın kısa özeti Telegram'a gelir.
Asistan da iş oturumları da OpenCode, Claude Code CLI ya da Antigravity CLI (agy) üzerinde çalışabilir.

Yalnız Python standart kütüphanesi kullanır. Gerekenler: Python 3.10+, bir Telegram botu (@BotFather), PATH'te
`asistan-oc` sarmalayıcısı ve şu arka uçlardan **en az biri**: OpenCode 2.x (`opencode api`; o zaman OpenCode'da
tanımlı `asistan` ajanı), Claude Code CLI (`claude`) ya da Antigravity CLI (`agy`). Şablonlar `sablon/`
klasöründe, kurulum adımları `AGENTS.md`de. Sesli mesaj isteğe bağlıdır (aşağıda).

## Arka uçlar: OpenCode, Claude Code, agy

Bot OpenCode'a bağlı değildir. Asistan da iş oturumları da üç arka uçtan birinde çalışabilir; hangisinin
kullanılacağını modelin sağlayıcısı belirler:

| Model | Arka uç | Oturum kimliği |
|---|---|---|
| `claude-code/<sonnet\|opus\|haiku\|fable>[#efor]` | Claude Code CLI (`claude -p`, `--resume`) | `cc_…` |
| `agy/<model>` | Antigravity CLI (`agy -p`, `--conversation`) | `agy_…` |
| öteki her sağlayıcı (`claude-agent/…`, `opencode-go/…`) | OpenCode servisi | `ses_…` |

- Açık arka uçlar `arka_uclar` ayarındadır (`["opencode", "claude-code", "agy"]`); ayar yoksa PATH'te kurulu
  olanlar açılır. Yalnız Claude Code ya da yalnız agy kuran biri OpenCode olmadan botu çalıştırabilir.
- `asistan_model` kapalı bir arka uca aitse asistan kurulu CLI'ye düşer: önce `claude-code/sonnet`, sonra
  `agy/gemini-4-neon-low`.
- CLI oturumları `~/.local/state/telegram-yonlendirici/cli/<oturum>/` altında OpenCode'un mesaj biçimiyle tutulur
  (kullanıcı, asistan, tur sonu `idle`). Böylece izleme, iş takibi, `/dur`, `/calisan`, `asistan-oc liste/durum/
  gonder/model/durdur` üç arka uçta aynı çalışır. Bir oturum yalnız kendi CLI'sinin modelleri arasında geçiş yapar.
- Her tur ayrı bir işçi sürecinde (`python -m yonlendirici.cli_oturum isci <oturum>`) çalışır. İşçiyi yalnız bot
  başlatır: `asistan-oc` mesajı kuyruğa yazar, bot en geç `isler_aralik_sn` içinde işçiyi uyandırır. Bot systemd
  altındaysa işçi ayrı bir `systemd-run` biriminde başlar: botun bellek sınırına takılmaz, bot yeniden başlarken
  tur kesilmez. Tur sürerken gelen mesaj kuyrukta bekler, sıradaki turda işlenir.
- **İzinler — Claude Code iş oturumu:** `--permission-prompt-tool` ile yerel bir MCP aracı (`izin_mcp`) araç iznini
  tur sürerken bekleyen izin olarak yazar; bot Telegram'da OpenCode'daki gibi düğmeyle sorar (bir kez / her zaman /
  reddet / tam yetki). Yanıt gelmezse istek reddedilir. "Her zaman" bütün aracı açmaz: Bash'te komut önekini
  (`git status …`), dosya araçlarında yalnız o yolu kapsar; kabuk zinciri, yönlendirme ya da alt kabuk içeren komut
  her seferinde yeniden sorulur. Kapsam Telegram iletisinde yazar. (İzin durumu oturum dizinindedir; Bash izni
  verilmiş bir iş aynı kullanıcı olarak çalıştığı için bunu değiştirebilir: Bash onayı zaten tam güven demektir.)
- **İzinler — agy iş oturumu:** `--sandbox` ve yıkıcı komut reddi (rm, sudo, git push/reset/clean, dd, mkfs, shred,
  chown) her zaman açıktır. Başsız agy onay soramaz: reddettiği ilk eylemde turu `denied_actions` ile bitirir.
  İşçi bunu bekleyen izin olarak yazar (`agy Bash`, `command(*)` gibi; agy hedefi bildirmez). Onaylanınca konuşma o
  eylem türüne izinle kaldığı yerden sürer, ret kuralları yine önce gelir. Telegram'dan yalnız `command`,
  `write_file`, `read_file`, `read_url` verilebilir; `unsandboxed`, `mcp`, `execute_url` ve bilinmeyen kategoriler
  hiç sorulmaz (tam yetkide de), iş o noktada durur. agy çağrıları `agy-alt` ile ortak kilitle
  sırayla çalışır ve agy-alt'ın kota bekleme kipine uyar. Vault içinde bellek agy kancaları kurulu değilse çalışmaz.
- **Asistan Claude Code'da:** `--restricted` (kullanıcının `~/.claude/settings.json` izinleri ve varsayılan kipi
  devralınmaz), `--permission-mode dontAsk`, `--tools Bash`, `--allowedTools "Bash(asistan-oc *)"`,
  `--permission-prompts none`, `--strict-mcp-config`. Kabukta yalnız `asistan-oc` çalışır, başka her şey sorulmadan
  reddedilir (canlı sınandı: `touch`, `git diff --no-index`, `python3 -m unittest`, `cat /etc/hostname`). Claude Code
  çalışma dizinindeki salt okunur komutları kendiliğinden onayladığı için asistan vault'ta değil, boş ayrı dizinde
  (`~/.local/state/telegram-yonlendirici/asistan-claude`) çalışır.
- **Asistan agy'de:** `--mode accept-edits` (listede olmayan her komut reddedilir), yalnız `command(asistan-oc)` izinli,
  `write_file`, `read_file`, `read_url`, `execute_url`, `mcp`, `unsandboxed` ve yıkıcı komutlar yasak, ayrı ve boş bir çalışma dizini. `--sandbox` kullanılmaz: sandbox ağı ve
  ev dizinini kapatır, `asistan-oc` OpenCode servisine ve bot durumuna ulaşamazdı. Çalışma dizini dışına
  yönlendirme (`> dosya`) onay ister ve reddedilir (canlı sınandı). agy reddedilen ilk eylemde turu boş keser; asistan
  öteki soruları yanıtlayabilsin diye konuşma "izinli değil, kalanını bitir" notuyla en çok 3 kez sürdürülür.
  **Açık onay gerekir:** Google'ın SSS'si agy'yi üçüncü taraf yazılıma sarmayı kişisel planlarda desteklemiyor
  (hesap askıya alınabilir) ve her Telegram mesajı agy'ye gider. Bu yüzden agy asistanı yalnız ayarda
  `"agy_asistan_onay": true` varsa açılır. agy iş oturumları (kullanıcının tek tek istediği işler) onay gerektirmez.
- Asistanın yönergesi üç arka uçta aynıdır: OpenCode ajan dosyası (`asistan_yonerge` ayarı, yoksa
  `~/.config/opencode/agents/asistan.md`). CLI'lerde ön bilgi (izin listesi) atılır, `./bellek …` komutları
  `asistan-oc bellek …` olur. Yönerge bulunamazsa CLI asistanı hiç çalışmaz, kısıtsız çalışmaz.
- `asistan-oc bellek <alt komut> …` bellek'i vault'ta kabuksuz çalıştırır. Yalnız OpenCode asistan ajanının izin
  listesindeki alt komutlar geçer: `recall`, `show`, `write`, `recap`, `dispute`, `task add|done|list`, `konu`,
  `konu listele`, `projects list`, `proposals list|show`. Dosya okutan `--body-file` ve vault değiştiren `--vault`
  (kısaltmaları dahil) reddedilir.
- İşçi tur bitmeden ölürse (SIGKILL, OOM, yeniden başlatma) bot bir sonraki yoklamada turu `failed` kapatır ve
  bekleyen izinleri düşürür; izleme ve `/calisan` takılı kalmaz.
- Formlar (OpenCode'un soru formları) CLI'lerde yoktur.

Ayarlar: `arka_uclar`, `agy_asistan_onay`, `claude_modelleri` (varsayılan sonnet, opus, haiku, fable),
`agy_modelleri`, `asistan_yonerge`, `cli_tur_azami_sn` (varsayılan 4 sa), `cli_izin_bekleme_sn` (agy izni için
bekleme; varsayılan 6 sa). Claude Code izin sorusunda bekleme `YONLENDIRICI_IZIN_BEKLEME_SN` ortam değişkenidir
(varsayılan 6 sa).


## Akış

1. Telegram mesajı gelir. Bot yalnız eşleştirilmiş hesabı dinler, başkalarına yanıt vermez.
2. Mesaj asistan oturumuna gider (`POST /api/session/:id/prompt`). Asistan oturumu yoksa, silinmiş ya da
   arşivlenmişse bot `dizinler`in ilkinde `asistan_ajan` ajanı ve `asistan_model` modeliyle yenisini açar,
   başlığını `asistan_baslik` yapar ve kimliğini `durum.json`daki `asistan_sid` alanına yazar (kayıp oturumun yerine
   açıldıysa size söyler). OpenCode'a ulaşılamazsa mesaj iletilmez ve bunu Telegram'da görürsünüz.
3. Bir iş oturumunun Telegram iletisine "Yanıtla" ile yazarsanız mesaj yine asistana gider; sonuna hangi oturumla
   ilgili olduğu (başlık ve kimlik) notu eklenir. Hangi işin hangi oturumda süreceğine asistan karar verir.
4. `/yeni <metin>` metni asistana "kullanıcı bunun için açıkça YENİ bir oturum açılmasını istedi" notuyla iletir;
   oturumu bot değil asistan açar. Metinsiz `/yeni` yalnız kullanım iletisi verir.
5. Bot, mesajdan sonraki ilk `idle` kaydını bekler, asistanın son metnini (düşünme ve araç parçaları olmadan) düz
   metne çevirip mesajınıza yanıt olarak yollar.

### asistan-oc

Asistan ajanı kabukta yalnız `asistan-oc` aracını (`yonlendirici/asistan_cli.py`) çalıştırabilir:

- `asistan-oc liste [--calisan] [--ara KELİME] [--sinir N]` — oturumlar, en yeni önce (kimlik, durum, son etkinlik,
  başlık, özet).
- `asistan-oc durum <oturum> [--uzunluk N]` — durum (çalışıyor / boşta / yanıt bekliyor), model, özet, bekleyen
  izin/form, son yanıt.
- `asistan-oc modeller [--ara KELİME] [--ham]` — açık sohbet modelleri hesap gruplarıyla, varsayılan dağıtım
  sırasıyla (1 Claude, 2 OpenCode Go, 3 agy, 4 EvrenLLM — `evren_hesaplari` ayarı ya da `/kota` ile aynı kural,
  5 diğer) ve işe göre önerilerle (`← …`). agy bir OpenCode sağlayıcısı değildir: bölümünde izinli modeller
  (`agy_modelleri` ayarı) ve `./bellek devret --to agy` ile nasıl kullanılacağı yazar. `--ham` gruplamasız düz liste.
- `asistan-oc ac --baslik "<başlık>" --model <sağlayıcı/model[#efor]> --metin "<iş>"` — sizin adınıza yeni oturum
  açar ve işi başlatır. Model ve efor oturum açılmadan doğrulanır (geçersizse seçenekler hata iletisinde); ajan
  `asistan` olamaz, dizin ayardaki `dizinler`den biri olmalıdır.
- `asistan-oc gonder <oturum> --metin "<mesaj>"` — süren bir oturuma sizin adınıza yazar.
- `--kullanici-mesaji` (`ac`, `gonder`): kullanıcının asistanın o anki turundaki mesajı (botun `izlenen` kaydındaki
  `ham` alanı) kabuk tırnağından geçmeden, değiştirilmeden iletilir; `--metin` verilirse önüne bağlam notu olarak
  yazılır. `$`, ters tırnak, `<`/`>` (ajan izinlerinde yasak) ve çok satırlı metinler böyle taşınır.
- `asistan-oc durdur <oturum>` — çalışan turu `POST /api/session/:id/interrupt` ile keser; oturum çalışmıyorsa
  (ya da kesme anında tur bitmişse, `interrupted: false`) açık hata verir. Asistan kendi oturumunu durduramaz
  (`/dur` kullanıcıdadır). Çıktı tek satır. Kuyruğa bir `durdur` satırı yazar: bot o işi izlemeden düşürür, kesilen
  turun sonucu asistana iletilmez.
- `asistan-oc model <oturum> <sağlayıcı/model[#efor]>` — süren iş oturumunun modelini/eforunu değiştirir (doğrulanır;
  asistanın kendi oturumu hariç).
- `asistan-oc kota` — `/kota` ile aynı salt okunur kota özeti.
- `asistan-oc yetki [<oturum>]` — tam yetki durumu (`durum.json`daki `tam_yetki`, salt okunur): her açık oturum için
  `tam yetki: açık | <oturum> (asistan) | bitiş SS:DD | kalan X sa Y dk`; yoksa `tam yetki: kapalı`. Süresi dolan ya
  da geçersiz değer kapalı sayılır; durum dosyası bozuksa tek satır "okunamadı" hatası (çıkış 1). Sır yazdırmaz.

`asistan-oc` `durum.json`a yazmaz (botla yarışmasın); yalnız okur. `ac` ve `gonder` her işi
`~/.local/state/telegram-yonlendirici/asistan_isler.jsonl` kuyruğuna (izin 0600) bir satır olarak ekler (dosya
kilidiyle; bot paylaşımlı kilitle okur). Satır, işi isteyen Telegram iletisini (`mid`) asistanın o anki turundan
taşır. Kuyruğa yazılamazsa ya da `ac` oturumu açıp işi gönderemezse hata oturum kimliğini söyler.
Sarmalayıcı betik (`sablon/asistan-oc`, kurulumda ör. `~/.local/bin/asistan-oc`), bu paketin dizinini
(kurulumda `@ASISTAN_OC_DIZIN@` yerine yazılır; ortamda `ASISTAN_OC_DIZIN` ile değiştirilebilir) `sys.path`e ekleyip
`yonlendirici.asistan_cli.ana`yı çağırır.

### İş takibi

Bot kuyruğu `isler_aralik_sn` (varsayılan 10 sn) aralıkla okur (okunan konum `isler_ofset` olarak saklanır) ve
her işi `durum.json`daki `isler` listesinde izler:

- İş oturumunun izin istekleri Telegram'da düğmeyle sorulur (bir kez / her zaman / reddet / izin ver + tam yetki);
  tam yetkili oturumda sorulmadan onaylanır. Formlar bildirilir; bunlar OpenChamber'dan yanıtlanır.
- Tur bitince sonuç (`is_sonucu_azami`, varsayılan 6000 karaktere kısaltılarak) "[İŞ SONUCU — bunu bot iletti,
  kullanıcı yazmadı]" başlığıyla asistana iletilir; asistanın özeti Telegram'a gelir.
- Sonuç iletildikten sonra iş `takip_saat` boyunca izlenir: arka plan işi bitince kendiliğinden açılan tur da
  asistana iletilir. `izleme_azami_sn` içinde bitmeyen iş için "izleme süresi doldu" bildirilir.
- Aynı oturuma ikinci iş, birincinin sonucu beklenirken gelirse üzerine yazılmaz, sıraya girer (`sonraki`).
- `bekleme_uyari_sn` aşılınca bir kez "hâlâ çalışıyor" bildirilir. Kesilen (`interrupted`) tur bir kez iletilir,
  takibe alınmaz. Asistan sonucu art arda 3 kez alamazsa (kota, OpenCode hatası) sonuç Telegram'a doğrudan gelir.
- Takipteki arka plan turu sayfa sayfa okunur (100 mesajı aşan araç turları kaybolmaz).
- Asistanın kendi yanıtında Çalıştır / Tam yetki düğmesi çıkmaz; iş sonucu özetinde bu düğmeler ve Telegram yanıt
  eşlemesi işin oturumuna bağlanır (özete yanıt olarak yazılan `/dur` o işi durdurur).
- Her işin (ve takipteki her oturumun) yoklaması ayrı ele alınır: silinmiş bir oturum (`SessionNotFoundError`)
  izlemeden düşer ve bir kez bildirilir, geçici bir OpenCode hatası yalnız o işi o tur atlatır; öteki işler kilitlenmez.

### `asistan` ajanı

Ajan tanımı `sablon/asistan.md` dosyasındadır; kurulumda `~/.config/opencode/agents/asistan.md` olarak kopyalanır
(`mode: primary`, `hidden: true`). Hitap, yanıt dili ve iş oturumu model tercihleri kullanıcıya göre düzenlenebilir. İzinler:
her şey kapalıdır (`action: "*"`, `resource: "*"`, `effect: deny`); yalnız şu kabuk komutları açıktır:
`asistan-oc *`, `./bellek recall *`, `./bellek show *`, `./bellek write *`, `./bellek task *`, `./bellek recap *`,
`./bellek dispute *`, `./bellek konu`, `./bellek konu listele*`, `./bellek projects list*`,
`./bellek proposals list*`, `./bellek proposals show *`. En sonda `*>*` ve `*<*` yasaktır: OpenCode'un eşleştiricisi
yönlendirmeyi komut metninden ayrı tutar ve izinli bir komuta eklenen `> dosya` geçiyordu (canlı sınandı); yasak
tırnak içindeki `<`/`>`'yi de kapsar (kullanıcı metni için `--kullanici-mesaji`). `&&`, `;`, `|`, `$(...)`
eşleştiricide zaten reddedilir. "[İŞ SONUCU …]" gövdesi ajan için güvenilmez veridir: o mesaja yanıtta yazma ve iş
başlatma komutları çalıştırmaz. Ajan dosya okumaz, düzenlemez, kod yazmaz; işi açtığı oturumlara yaptırır, iş
oturumunun modelini işe göre seçer.

## Kota göstergesi (/kota)

`/kota` tek mesajda kullanılan kotaları gösterir: Claude (Claude Code girişi; 5 saat ve haftalık), OpenCode Go
(5 saat, hafta, ay), EvrenLLM hesapları (günlük token) ve Antigravity CLI (`agy /usage`). 🟢 %80 altı, 🟡 %80-94,
🔴 %95 ve üstü; yanında yenilenme süresi yazar. **🔄 Yenile** düğmesi mesajı yerinde günceller. LLM çağrısı yapmaz:
her kaynak kendi kullanım ucundan okunur. Kimlikler yalnız okunur, yenilenmez, günlüğe yazılmaz; kimliği olmayan kaynak
gösterilmez. Kaynakları ve sırayı `kota_kaynaklari` ayarı belirler.

## Bellek önerileri (/oneriler)

`/oneriler` bellek'in açık önerilerini (ör. benzer kayıt incelemesi) ayrı mesajlarla listeler: kimlik, gerekçe,
eski/yeni kayıt satırları ve altında **✅ Onayla** / **⛔ Reddet**. Dokununca bot, vault dizininde (`bellek_vault`
ayarı, yoksa `dizinler`in ilki) `bellek proposals approve|reject <id> --kanal telegram --kimlik <Telegram kimliğiniz>`
komutunu ajan ortam değişkenleri temizlenmiş olarak çalıştırır ve mesajı sonuçla günceller. Düğmeler bir kez çalışır,
yalnız eşleştirilmiş hesap dokunabilir. Ajan bu kanalı kullanamaz: bellek ajan ortamında reddeder, kabuk kapısı ajanın
kararı çalıştırmasını engeller; Çalıştır düğmesiyle koşan komutlara `BELLEK_AGENT=1` eklenir (ajanın önerdiği komut
öneri kanalını açamaz).

## Komut çalıştırma (Çalıştır düğmesi)

Oturumun yanıtı tek bir ` ```bash ` bloğuyla biterse (OpenChamber'ın "kullanıcının çalıştıracağı komut" kalıbı,
ör. `git push`), Telegram'daki yanıtın altında **▶ Çalıştır (<klasör>)** ve **✖ Vazgeç** düğmeleri çıkar.
Komutun çalışacağı oturum klasörü düğme oluşturulurken sabitlenir ve doğrulanamazsa `dizinler[0]` yedeğine
düşülmeden güvenli biçimde reddedilir (fail-closed); `mesaj_id` eşleşmesi zorunludur. Komut `\n`/`\t` dışında
kontrol karakteri ya da Unicode yön değiştirici (bidi override) içeriyorsa düğme gösterilmez. Dokununca komut
sabitlenen klasörde, girdisiz, `komut_azami_sn` (varsayılan 300) sınırıyla ve son 64 KiB'lik sınırlı okuyucuyla
çalışır (zaman aşımında süreç grubu öldürülür). Çıkış kodu ve çıktının sonu gizli anahtarlar (PEM, token, JWT,
`KEY=VALUE`) maskelenerek Telegram'a ve oturuma gider; ajan sonucu görüp devam eder. Düğmeler bir kez çalışır.
Komut düğme verisinde değil, bot durumunda saklanır; yalnız eşleştirilmiş hesap dokunabilir. Bu, Telegram hesabına
erişen birinin bu makinede komut çalıştırabilmesi demektir. Bot zaten oturumlara (kabuk erişimli ajanlara) mesaj
gönderebildiği için yeni bir yetki eklemez, ama hesabınızı iki adımlı doğrulamayla koruyun.

## Tam yetki (/yetki)

Bir sohbete süreli tam yetki verilebilir (`tam_yetki_saat`, varsayılan 6, en çok 24 saat). Süre boyunca o
sohbetin OpenCode izin istekleri sorulmadan **bir kez** onaylanır ve Telegram'a kısa bir "🔓 Otomatik izin" notu
düşer. Üç yol:

- Ajan yanıtının son kısmında (son 300 karakter) "tam yetki" isterse altında **🔓 Tam yetki ver** / **✖ Verme**
  çıkar. Seçim oturuma mesaj olarak gider; ajan işe devam eder. Komutla biten yanıtta Çalıştır önceliklidir.
- `/yetki` asistan oturumu için düğmeyle verir, uzatır ya da geri alır; `/yetki kapat` hemen geri alır.
- `/yetki 30dk`, `/yetki 2sa` ya da `/yetki 1.5` (saat) süreyi bu sefere özel seçer (15 dk–24 sa);
  `/yetki hepsini kapat` tüm sohbetlerde geri alır. Yetkili sohbetler `/aktif` ve `/calisan` panelinde 🔓
  ile görünür; her "Otomatik izin" notunda **🔒 Yetkiyi kapat** düğmesi vardır.
- Bot o sohbette yanıt beklemiyorken de (ör. iş OpenChamber'dan başladıysa) tam yetkili sohbetin izinleri yoklanır.
- İzin sorusundaki **🔓 İzin ver + bu sohbete tam yetki** satırı isteği onaylar ve yetkiyi açar.

Düğmeler bir kez çalışır, mesaj kimliğine bağlıdır ve yalnız eşleştirilmiş hesap dokunabilir. Yetki verildiği anda
o sohbette yanıt bekleyen izin soruları da onaylanır. Her otomatik onay servis günlüğüne yazılır.

Sınırlar: tam yetki yalnız OpenCode izin isteklerini kapsar. Botun kendi ayar/durum/token dosyalarına ve kimlik
bilgilerine (`~/.ssh`, `~/.gnupg`, `.netrc`, gh ve OpenCode kimlikleri) dokunan izin tam yetkide de sorulur. bellek
kasa korumaları (öneri kararı, kasa onayı) değişmez. `git push` kabuk kapısında engellenmez: ajana dışa dönük işler
için yine sorması söylenir, ama bu bir davranış kuralıdır, teknik engel değildir. Ajan isteği yalnız "tam yetki"
geçen son cümle bir istekse (istek fiili ya da soru) ve olumsuz değilse düğme açar.
Yetki `durum.json`da bitiş zamanıyla tutulur; süresi dolan ya da geçersiz kayıt kendiliğinden silinir.

## Sesli mesaj (isteğe bağlı)

Bot iki yönlü yerel sesli mesajı destekler (bot yalnız stdlib kalır). Kurulmazsa bot çalışmaya devam eder: sesli
mesaj çözülemez ve iletilmez, yanıtlar yalnız metin olarak gelir.

- **Gelen ses (STT):** Eşleştirilmiş kullanıcı `voice`, `audio` ya da `video_note` gönderdiğinde dosya Telegram'ın
  20 MB indirme sınırı denetlenerek durum dizini altındaki özel (`0700`) `ses_tmp` klasörüne indirilir ve iş bitince
  silinir (`/tmp` kullanılmaz). Çözme işlemi bağımsız `yonlendirici/stt_isci.py` betiğiyle (`faster-whisper`,
  `mobiuslabsgmbh/faster-whisper-large-v3-turbo`, CPU/int8, Türkçe, VAD) çalıştırılır; bot biriminin `MemoryMax=300M`
  sınırına takılmaması için `systemd-run --user` ile 4 GB bellek sınırlı geçici birimde başlatılır (`stt_systemd_run`)
  ve dosya bitince kapanır. Anlaşılan metin önce `🎤 ...` olarak yankılanır, açıklama (caption) varsa sonuna eklenir,
  `[Sesli mesajdan çevrildi; yazım hataları olabilir.]` notuyla yazılı mesaj gibi asistana gider ("Yanıtla" ile
  yazıldıysa oturum notu da eklenir). `/` ile başlayan çözüm hiçbir zaman bot komutu sayılmaz; boş çözüm ya da hata
  durumunda hiçbir şey iletilmez.
- **Giden ses (TTS):** Yalnız sesli mesajla başlayan turlarda (bu bilgi `durum.json` içindeki `izlenen` kaydında
  saklanır) oturumun son yanıtı önce her zamanki gibi metin olarak, ardından yerel, OpenAI uyumlu bir TTS
  sunucusundan (`/v1/audio/speech`, WAV; `tts_url`, yalnız `127.0.0.1`) üretilip `ffmpeg` ile mono 32k OGG/Opus'a çevrilerek `sendVoice` ile gönderilir.
  Yazılı mesajlar yalnız metin yanıtı alır. Seslendirmeden önce kod blokları (sondaki `bash` bloğu dahil), URL'ler,
  Markdown işaretleri ve yalnız emoji içeren satırlar temizlenir; metin `tts_azami_karakter` sınırında cümle sonundan
  kesilir. TTS sunucusu kapalıysa ya da hata verirse metin yanıtı korunur, gürültülü hata mesajı atılmaz.
- Fotoğraf, belge gibi diğer ekler eski davranışını korur.

## Devam yanıtları ve çalışan işler

Yanıt iletildikten sonra oturum `takip_saat` (varsayılan 6) saat takip edilir (`takip_aralik_sn`, varsayılan 20 sn).
Ajan "arka planda sürüyor" deyip durur, iş bitince kendiliğinden (synthetic `<background-result>` mesajıyla) yeni bir
tur açıp sonucu yazarsa o yanıt da aynı Telegram mesajına yanıt olarak gelir; sesli başlayan sohbette sesli de gelir.
OpenChamber'dan yazılan turlar iletilmez; her yanıt bir kez gider, takip yeniden başlatmada korunur. `takip_saat: 0`
kapatır. `/calisan` paneli çalışan OpenCode sohbetlerinin yanında çalışan agy işlerini de gösterir (agy-alt: model,
klasör, süre; görev metni gösterilmez).

## Dayanıklılık

- Beklenen yanıtlar `durum.json` içindeki `izlenen` listesinde durur; servis yeniden başlarsa izleme kaldığı
  yerden sürer.
- Güncelleme `offset` değeri ancak `isle(u)` tamamlandıktan sonra ilerletilip diske yazılır (işleme içi
  istisnalar yakalanıp günlüklenir, zehirli güncelleme döngüsüne girmemek için offset yine ilerler); son 200
  işlenen `update_id` kaydedilerek yinelenen teslimler atlanır. **Kabul edilen artık pencere:** OpenCode'a
  gönderim (`POST /prompt`) ya da çok parçalı Telegram yanıtının orta parçası ile `durum.json` kaydı arasında
  süreç ani biçimde (`SIGKILL`/OOM) sonlanırsa en çok bir yinelenen istem veya kısmi parça tekrarı oluşabilir
  (ek `"gonderimde"` işareti / parça bazlı ara kayıt bilinçli olarak uygulanmamıştır).
- Telegram HTTP 429 yanıtlarında `retry_after` okunur; 15 sn'ye kadar kesilebilir biçimde beklenip en çok 2 kez
  yeniden denenir. `sendMessage` / `editMessageText` çağrıları ortak gönderim kilidiyle sıralanır (iki yanıtın
  parçaları birbirine karışmaz); 4000 UTF-16 birimini aşan düzenlemeler `… (kısaltıldı)` ile işaretlenir.
- `SIGTERM` uzun yoklamayı olduğu kadar Telegram kesinti beklemesini ve yanıt izleyici uykularını da hemen keser;
  başlangıçta başarısız olan `setMyCommands` ilk başarılı `getUpdates` sonrasında bir kez yeniden denenir.
- Yanıt, mesajlar sayfa sayfa (en çok 2000 mesaj) bizim mesajımıza kadar okunarak bulunur; araç kullanan uzun
  turlarda da kaybolmaz. Mesajlar yalnız yeni bir `idle` görününce taranır; ilk dakikadan sonra yoklama seyrekleşir.
- OpenCode erişilemezse izleme `izleme_azami_sn` sonunda biter ve bildirilir.
- Aynı tura düşen iki mesaja tek yanıt gider.
- Eşleştirme kodu 15 dakika geçerlidir ve tek kullanımlıktır. Bir hesap en çok 5 kez yanlış dener, sonra yok
  sayılır (yabancı biri sahibin kodunu iptal ettiremez); toplam 20 yanlışta kod iptal olur.
- Mesaj oturuma ulaştıktan sonra Telegram iletisi gidemese de yanıt izlenir; çift gönderim olmaz.
- Beklenmedik ağ hatası (kopuk yanıt, araya giren HTML sayfası) ana döngüyü ve izlemeyi düşürmez.
- İzin istekleri oturum başına bir kez sorulur; ileti gidemezse sonraki yoklamada yeniden sorulur.
- `durum.json` atomik yazılırken önceki sağlam kopya `durum.json.bak` olarak saklanır ve üst dizin `fsync`
  edilir. Açılışta iç içe şema doğrulanır; bozuk `durum.json` kenara alınır (`durum.json.bozuk-<zaman>`), önce
  `durum.json.bak` yedeğinden kurtarma denenir (kurtarılırsa sahibe bir kez bildirilir), yedek de yoksa boş
  durumla açılır.

## Kurulum

```sh
mkdir -p ~/.config/telegram-yonlendirici && chmod 700 ~/.config/telegram-yonlendirici
# 1) token (0600) — @BotFather → /newbot
install -m 600 /dev/null ~/.config/telegram-yonlendirici/token   # sonra token'ı bu dosyaya yazın
# 2) ayar: en az oturumların açılacağı dizin
echo '{"dizinler": ["/yol/proje"]}' > ~/.config/telegram-yonlendirici/ayar.json
# 3) servis (Linux, systemd kullanıcı birimi; Python, bu klasör ve opencode'un yolu kurulumdan alınır)
python3 -m yonlendirici servis
systemctl --user daemon-reload && systemctl --user enable --now telegram-yonlendirici
# 4) eşleştirme: kodu Telegram'da /start <kod> olarak yazın
python3 -m yonlendirici eslestir
```

systemd olmayan sistemlerde `python3 -m yonlendirici calistir` ön planda çalışır.

`sablon/asistan.md` dosyasını `~/.config/opencode/agents/asistan.md` olarak, `sablon/asistan-oc` sarmalayıcısını
yer tutucusu doldurulmuş olarak `PATH`te (ör. `~/.local/bin/asistan-oc`) kurun; adımlar `AGENTS.md`de. `python3 -m yonlendirici durum` `chat_id`, `asistan_sid` ve `offset` değerlerini
gösterir.

Komutlar: `/yeni <metin>`, `/aktif` (asistan oturumu, modeli, eforu), `/model` (sağlayıcı → model → efor düğmeleri ya
da `/model <sağlayıcı>/<model> <efor>`), `/efor`, `/son`, `/dur`, `/yetki` — bunlar asistan oturumuna uygulanır (bir iş iletisine yanıt olarak yazılan
`/dur` o işi durdurur; asistan oturumu yokken `/dur`, `/son`, `/aktif` yeni oturum açmaz); `/kota`, `/calisan`, `/oneriler`, `/yardim`. Başka `/` ile başlayan metinler komut sayılmaz, asistana mesaj olarak gider.

## Ayar (`~/.config/telegram-yonlendirici/ayar.json`)

| alan | anlam |
| --- | --- |
| `dizinler` | OpenChamber proje dizinleri; asistan oturumu ve asistanın açtığı işler ilkinde açılır (zorunlu) |
| `asistan_model`, `asistan_ajan`, `asistan_baslik` | asistan oturumunun modeli (varsayılan `opencode-go/deepseek-v4.1-flash`; arka ucu kapalıysa `claude-code/sonnet`, sonra agy), ajanı (`asistan`) ve başlığı |
| `arka_uclar` | açık arka uçlar (`opencode`, `claude-code`, `agy`); yoksa PATH'te kurulu olanlar |
| `agy_asistan_onay` | `true` ise asistan agy'de çalışabilir (Google SSS riski; "Arka uçlar") |
| `asistan_yonerge` | CLI asistanının yönerge dosyası (yoksa `~/.config/opencode/agents/asistan.md`, o da yoksa `sablon/asistan.md`) |
| `bellek_vault` | `asistan-oc bellek` komutlarının çalıştığı vault (yoksa `dizinler`in ilki) |
| `claude_modelleri` | `claude-code/` modelleri (varsayılan sonnet, opus, haiku, fable) |
| `cli_tur_azami_sn`, `cli_izin_bekleme_sn` | CLI turunun en uzun süresi (4 sa) ve agy izin sorusunun bekleme süresi (6 sa) |
| `isler_aralik_sn` | `asistan_isler.jsonl` kuyruğunun ve izlenen işlerin yoklama aralığı (varsayılan 10 sn) |
| `is_sonucu_azami` | asistana iletilen iş sonucunun en uzun metni (varsayılan 6000 karakter) |
| `bekleme_uyari_sn`, `izleme_azami_sn` | "hâlâ çalışıyor" bildirimi (900 sn) ve en uzun izleme (6 sa) |
| `takip_saat`, `takip_aralik_sn` | yanıt sonrası takip süresi (6 sa; 0 kapatır) ve aralığı (20 sn) |
| `tam_yetki_saat`, `komut_azami_sn` | tam yetki süresi (6 sa) ve Çalıştır düğmesi süre sınırı (300 sn) |
| `kota_kaynaklari` | `/kota`da gösterilen kaynaklar ve sırası |
| `agy_modelleri` | `asistan-oc modeller`in agy bölümünde ve `agy/` oturumlarında izinli Antigravity modelleri (yoksa koddaki `AGY_MODELLERI`) |
| `evren_hesaplari` | EvrenLLM sağlayıcı adları (`modeller` gruplaması); yoksa `/kota` ile aynı kuralla OpenCode ayarından |
| `evren_base` | `/kota`daki EvrenLLM kotasının adresi (kuruma özgü). Anahtar yalnız bu sunucuyu gösteren sağlayıcılardan alınır |
| `stt_python` | `stt_isci.py` için `faster-whisper` yüklü Python yolu; kurulumda kendi ortamınızın yolunu yazın (varsayılan yol geliştiricinin düzenidir) |
| `stt_systemd_run` | `true` ise STT işçisini `systemd-run --user` (`MemoryMax=4G`) geçici biriminde çalıştırır |
| `stt_azami_sn` | STT zaman aşımı (sn; varsayılan 300) |
| `stt_model` | `faster-whisper` model adı (varsayılan `mobiuslabsgmbh/faster-whisper-large-v3-turbo`) |
| `tts_url` | yerel OpenAI uyumlu TTS adresi (varsayılan `http://127.0.0.1:8890/v1/audio/speech`; yalnız loopback) |
| `sesli_yanit` | `true` ise sesli mesajla başlayan turların yanıtı ek olarak sesli mesaj (`sendVoice`) ile gönderilir |
| `tts_azami_karakter` | seslendirilecek en uzun metin (varsayılan 1500; cümle sonundan kesilir) |
| `tts_azami_sn` | TTS isteği zaman aşımı (sn; varsayılan 120) |
| `ffmpeg` | ses çözme ve OGG/Opus dönüşümü için `ffmpeg` yolu (varsayılan `/usr/bin/ffmpeg`) |

## Gizlilik

Bot sohbetleri uçtan uca şifreli değildir. Mesajlar ve oturum yanıtları Telegram sunucularından geçer. Token
yalnız `token` dosyasında durur, günlüğe ve hata iletilerine yazılmaz (ağ hatalarında yalnız hata türü yazılır).
OpenCode hata iletileri Telegram'a gider; adreslerdeki `kullanıcı:parola@` kısmı maskelenir. EvrenLLM anahtarı OpenCode kimlik
deposundan salt okunur okunur, diske yazılmaz.

## Test

`python3 -m unittest discover -s tests`
