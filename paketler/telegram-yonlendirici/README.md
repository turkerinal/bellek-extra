# telegram-yonlendirici

Tek Telegram sohbeti üzerinden kişisel bir asistanla konuşursunuz. Botun kendi işlediği komutlar dışında mesajlar tek, hiç kapanmayan
bir **asistan oturumuna** (OpenCode `asistan` ajanı) gider. Asistan işi kendisi yapmaz: sizin adınıza
yeni bir iş oturumu açar ya da süren bir oturuma yazar; bot o işleri izler, iş bitince sonucu asistana iletir,
asistanın kısa özeti Telegram'a gelir. OpenChamber gerekmez; kuruluysa OpenCode oturumlarını orada da görürsünüz.

Yalnız Python standart kütüphanesi kullanır. Gerekenler: Python 3.10+, OpenCode 2.x (`opencode api`), bir Telegram
botu (@BotFather) ve OpenCode'da tanımlı `asistan` ajanı (aşağıda).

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
  (kullanıcı, asistan, tur sonu `idle`). Böylece izleme, iş takibi, düz `"dur"`, `/calisan`, `asistan-oc liste/durum/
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
- **agy yalıtımı (bubblewrap):** agy yalnız proje klasörünü, kendi girişini (`~/.gemini`) ve sistem programlarını görür;
  ev dizininin kalanı ve öteki projeler yoktur. Git ayarı ve kancaları, agy ayarı ve projedeki ajan/eklenti ayar kökleri
  (`.agents`, `.agent`, `_agents`, `_agent`, eklenti bildirimleri dahil) salt okunurdur; worktree içinde Git çalışır.
  `bwrap` yoksa agy başlamaz ve nedenini yazar. Ev dizini, sistem ya da gizli ayar klasörü proje olamaz. Anahtarlık
  yalıtımın dışındadır: agy kendi giriş dosyasını kullanır; o yoksa bir kez `SSH_TTY=1 agy login` gerekir. Asistan
  agy'deyken bot durumu, kasa ve OpenCode servis bilgisi de görünür, bot anahtarı (`token`) görünmez. **Kalan risk:**
  ağ açıktır (yerel ağ dahil); agy'nin girişi, MCP ayarı ve eski konuşmaları içeriden okunabilir; projedeki betikler
  sonradan dışarıda çalıştırılırsa korumasızdır. İçeride yeni açılan ajan ayarları ve eklentileri iş bitince (zaman aşımı
  ve `SIGTERM`/`SIGHUP` kesintisi dahil) `.agy-karantina` ekiyle kenara alınır, yeni Git depolarının ayarı ve kancaları
  temizlenir; işçi zorla (`SIGKILL`) öldürülürse kurtarma kaydı sonraki bot yoklamasında ya da yeni kafes açılışında
  kendiliğinden temizlenir (kurtarmadan önce o klasörde elle kafessiz agy açılırsa dar bir pencere kalır). Sabit
  `agy models` ve `agy /usage` sorguları yalıtılmaz (model metin görmez).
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
- CLI'lerde soru formu aracı yoktur: tur, motorun `bellek soru` bloğuyla biterse bot aynı düğmeli formu gösterir ve
  yanıtı aynı oturuma yeni mesaj olarak gönderir (ayardaki `bellek_vault` kasası ve bellek 0.138.0+ gerekir).

Ayarlar: `arka_uclar`, `agy_asistan_onay`, `claude_modelleri` (varsayılan sonnet, opus, haiku, fable),
`agy_modelleri`, `asistan_yonerge`, `cli_tur_azami_sn` (varsayılan 4 sa), `cli_izin_bekleme_sn` (agy izni için
bekleme; varsayılan 6 sa). Claude Code izin sorusunda bekleme `YONLENDIRICI_IZIN_BEKLEME_SN` ortam değişkenidir
(varsayılan 6 sa).

## Akış

1. Telegram mesajı gelir. Bot yalnız eşleştirilmiş hesabı dinler, başkalarına yanıt vermez.
2. Bot `/pano` gibi yerel komutları kendisi yanıtlar. Sohbet mesajı asistan oturumuna gider (`POST /api/session/:id/prompt`). Asistan oturumu yoksa, silinmiş ya da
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
- `asistan-oc modeller [--ara KELİME] [--ham]` — açık sohbet modelleri hesap gruplarıyla, dağıtım sırasıyla
  (1 Claude, 2 OpenCode Go, 3 agy, 4 Evren — `evren_hesaplari` ayarı ya da `/kota` ile aynı kural, 5 diğer) ve işe
  göre önerilerle (`← …`). agy bir OpenCode sağlayıcısı değildir: bölümünde izinli modeller (`agy_modelleri` ayarı)
  ve `./bellek devret --to agy` ile nasıl kullanılacağı yazar. Sunulan bir agy modeli `agy models` çıktısında
  yoksa adıyla bildirilir ve seçilemez (`/model` ve `asistan-oc`). Model adları `asistan_cli.py` içindeki `AGY_ONERI`'dedir.
  `--ham` gruplamasız düz liste.
- `asistan-oc ac --baslik "<başlık>" --model <sağlayıcı/model[#efor]> --metin "<iş>"` — sizin adınıza yeni oturum
  açar ve işi başlatır. Model ve efor oturum açılmadan doğrulanır (geçersizse seçenekler hata iletisinde); ajan
  `asistan` olamaz, dizin ayardaki `dizinler`den biri olmalıdır.
  `--model` yerine `--kademe hafif|orta|guclu` verilebilir (bkz. "İş modelleri").
- `asistan-oc ac --cihaz <ad> … [--cli <ajan>] [--proje <ad>]` — işi yalnız bu kez seçilen cihazda açar; `--cihaz` yoksa
  `/cihaz` menüsündeki varsayılan cihaz geçerlidir. `durum`, `gonder`, `durdur` öteki cihazdaki işi kimliğinden tanır.
- `asistan-oc gonder <oturum> --metin "<mesaj>"` — süren bir oturuma sizin adınıza yazar. Oturum boştaysa
  mesaj her durumda hemen gider; çalışıyorsa:

  | | `--hemen` (müdahale) | `--bitince` (bağımsız ek iş) | seçeneksiz |
  |---|---|---|---|
  | OpenCode | araya girer (`delivery: steer`): sonraki model çağrısından önce okunur | iş bitince | `--hemen` gibi (sunucu varsayılanı) |
  | Claude Code, agy | reddedilir, iş durmaz | iş bitince | CLI kuyruğuna girer, tur bitince sonucuna bakılmadan okunur |
  | öteki cihaz | reddedilir, iş durmaz | iş bitince devam işi açılır | reddedilir |

  `--bitince` mesajını bot `durum.json`da tutar (yeniden başlatmada kaybolmaz, sıra korunur, aynı kimlikle yinelendiği
  için iki kez gitmez). Süren iş ve alt ajanları bitip sonucu size yazılmadan gönderilmez; ek işler birer birer gider.
  İş hata verir, durdurulur, yarıda kalır ya da sonucunda onay isterse ek iş gönderilmez, bot bildirir. Form ya da izin
  beklenirken de gitmez. OpenCode'un kendi sırası (`delivery: queue`) bu koşullara bakmadığından tek başına kullanılmaz.
- `asistan-oc sira liste | iptal <kimlik> | gonder <kimlik>` — bekleyen ek işler: listeler, siler ya da durmuş olanı
  gönderir. `asistan-oc durum` ve `/calisan` da gösterir; `/calisan` iletisinde iptal düğmesi vardır.
- `--kullanici-mesaji` (`ac`, `gonder`): kullanıcının asistanın o anki turundaki mesajı (botun `izlenen` kaydındaki
  `ham` alanı) kabuk tırnağından geçmeden, değiştirilmeden iletilir; `--metin` verilirse önüne bağlam notu olarak
  yazılır. `$`, ters tırnak, `<`/`>` (ajan izinlerinde yasak) ve çok satırlı metinler böyle taşınır.
- `asistan-oc durdur <oturum>` — çalışan turu `POST /api/session/:id/interrupt` ile keser; oturum çalışmıyorsa
  (ya da kesme anında tur bitmişse, `interrupted: false`) açık hata verir. Asistan kendi oturumunu durduramaz
  (düz `"dur"` kullanıcıdadır). Çıktı tek satır. Kuyruğa bir `durdur` satırı yazar: bot o işi izlemeden düşürür, kesilen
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
Sarmalayıcı betik `~/.local/bin/asistan-oc`, depo dizinini (`ASISTAN_OC_DIZIN` ile değiştirilebilir) `sys.path`e
ekleyip `yonlendirici.asistan_cli.ana`yı çağırır.

### İş takibi

Bot kuyruğu `isler_aralik_sn` (varsayılan 10 sn) aralıkla okur (okunan konum `isler_ofset` olarak saklanır) ve
her işi `durum.json`daki `isler` listesinde izler:

- İş oturumunun izin istekleri Telegram'da düğmeyle sorulur (bir kez / her zaman / reddet / izin ver + tam yetki);
  tam yetkili oturumda sorulmadan onaylanır. Formlar için aşağıdaki "Formlar" bölümüne bakın.
- Tur bitince sonuç (`is_sonucu_azami`, varsayılan 6000 karaktere kısaltılarak) "[İŞ SONUCU — bunu bot iletti,
  kullanıcı yazmadı]" başlığıyla asistana iletilir; asistanın özeti Telegram'a gelir.
- Sonuç iletildikten sonra iş `takip_saat` boyunca izlenir: arka plan işi bitince kendiliğinden açılan tur da
  asistana iletilir. `izleme_azami_sn` içinde bitmeyen iş için "izleme süresi doldu" bildirilir.
- Aynı oturuma ikinci iş, birincinin sonucu beklenirken gelirse üzerine yazılmaz, sıraya girer (`sonraki`).
- `bekleme_uyari_sn` aşılınca bir kez "hâlâ çalışıyor" bildirilir. Kesilen (`interrupted`) tur bir kez iletilir,
  takibe alınmaz. Asistan sonucu art arda 3 kez alamazsa (kota, OpenCode hatası) sonuç Telegram'a doğrudan gelir.
- Takipteki arka plan turu sayfa sayfa okunur (100 mesajı aşan araç turları kaybolmaz).
- Asistanın kendi yanıtında komut / Tam yetki düğmesi çıkmaz; iş sonucu özetinde bu düğmeler ve Telegram yanıt
  eşlemesi işin oturumuna bağlanır (özete yanıt olarak yazılan `"dur"` o işi durdurur).
- Her işin (ve takipteki her oturumun) yoklaması ayrı ele alınır: silinmiş bir oturum (`SessionNotFoundError`)
  izlemeden düşer ve bir kez bildirilir, geçici bir OpenCode hatası yalnız o işi o tur atlatır; öteki işler kilitlenmez.

### Formlar (iş oturumunun soruları)

OpenCode formları (soru aracı dahil) `form_aralik_sn` (varsayılan 5 sn) aralıkla okunur ve düğmeyle sorulur:

- **Hangi sohbet:** iş Telegram'dan açıldıysa (`asistan-oc ac`, asistan oturumu) ya da sohbetin son kullanıcı
  iletisini bot Telegram adına gönderdiyse. Alt ajanın sorusunda kök oturuma bakılır. OpenChamber'da kendi
  açtığınız sohbete kendiniz yazdıysanız soru orada kalır.
- Açıklamalar iletide numaralı yazılır; tek seçim tek dokunuş, çoklu seçim işaretleyip **Tamam**, serbest metin
  iletiyi "Yanıtla" ile yazarak (sesli de olur). Birden çok soru aynı iletide sırayla sorulur; **Geri** ve son
  özette **Gönder** vardır.
- Yanıt yalnız bir kez gider. Başka yerden yanıtlanan, iptal edilen ya da süresi dolan form Telegram'da kapanır.
  Yalnız eşleşmiş hesap yanıtlayabilir; asistanın form yanıtlama komutu yoktur.
- Bağlantı açmayı isteyen (`external`) alanlı formlar yalnız bildirilir.
- `/cihaz` ile öteki cihaza verilen iş karar isterse soruları işi veren bota döner; yanıt işi sürdürür (iki cihazda
  bellek 0.138.0+). Karar beklenirken o işten hiçbir şey birleştirilmez.

### `asistan` ajanı

Ajan tanımı `~/.config/opencode/agents/asistan.md` dosyasındadır (`mode: primary`, `hidden: true`). İzinler:
her şey kapalıdır (`action: "*"`, `resource: "*"`, `effect: deny`); yalnız şu kabuk komutları açıktır:
`asistan-oc *`, `./bellek recall *`, `./bellek show *`, `./bellek write *`, `./bellek task *`, `./bellek recap *`,
`./bellek dispute *`, `./bellek konu`, `./bellek konu listele*`, `./bellek projects list*`,
`./bellek proposals list*`, `./bellek proposals show *`. En sonda `*>*` ve `*<*` yasaktır: OpenCode'un eşleştiricisi
yönlendirmeyi komut metninden ayrı tutar ve izinli bir komuta eklenen `> dosya` geçiyordu (2026-12-08 canlı
sınandı); yasak tırnak içindeki `<`/`>`'yi de kapsar. `&&`, `;`, `|`, `$(...)` eşleştiricide zaten reddedilir.
Öneri onayı/reddi ayrıca bellek kabuk kapısında reddedilir (izin listesinden bağımsız). Ajan dosya okumaz,
düzenlemez, kod yazmaz; işi açtığı oturumlara yaptırır, iş oturumunun modelini işe göre seçer.

## Kota göstergesi (/kota)

`/kota` tek mesajda kullanılan kotaları gösterir: Claude (Claude Code girişi; 5 saat ve haftalık), OpenCode Go
(5 saat, hafta, ay), EvrenLLM hesapları (günlük token) ve Antigravity CLI (`agy /usage`). 🟢 %80 altı, 🟡 %80-94,
🔴 %95 ve üstü; yanında yenilenme süresi yazar. **🔄 Yenile** düğmesi mesajı yerinde günceller. LLM çağrısı yapmaz:
her kaynak kendi kullanım ucundan okunur. Kimlikler yalnız okunur, yenilenmez, günlüğe yazılmaz. OpenAI Codex
(ChatGPT aboneliği; 5 saat ve haftalık pencere, yenilenme zamanı) Codex CLI'nin kendi app-server arayüzündeki
`account/rateLimits/read` ile okunur: model çağrısı yok, kota harcamaz, Codex kimlik dosyası bu bot tarafından okunmaz.
OpenCode `openai` grubu aynı ChatGPT hesabındaysa aynı havuz olarak tek satırda söylenir; farklı hesap ya da API
anahtarıysa ayrıca belirtilir. Bağlı olmayan kaynak (CLI kurulu değil, giriş yok) `⚪ bağlı değil` satırında nedeniyle
görünür; okunamayan kaynak `⚠️ okunamadı` der, sıfır sayılmaz. Model seçicide olup kota kaynağı olmayan gruplar `ℹ️`
satırında listelenir. Kaynakları ve sırayı `kota_kaynaklari` ayarı belirler (eski dörtlü varsayılan Codex'i de alır).

## Bellek panosu (/pano)

Eşleşmiş hesap `/pano` yazdığında bot güncel durumu (🟢 yeşil, 🟡 sarı, 🔴 kırmızı), Açık, Eski ve Çözülen
sayaçlarını, öneri sayısını, bayat kayıt oranını ve senkron durumunu tek mesajda gösterir. `—` verinin bulunmadığını
ya da senkron ifadesinin tanınmadığını belirtir. Kayıt metinleri, dosya yolları, ham çıktı ve hata ayrıntıları
Telegram'a gönderilmez. Komut model çağırmaz, asistan oturumu açmaz ve onay yetkisi vermez.

`ayar.json` içinde `bellek_vault` alanına güvendiğiniz kasanın mutlak yolunu yazın (ör. `"bellek_vault": "~/bellek-vault"`).
Kasa dizini ve içindeki çalıştırılabilir `bellek` dosyası bot kullanıcısına veya root'a ait olmalı, grup ve diğer
kullanıcılar bunlara yazamamalıdır. Kasa yolunda ve `bellek` dosyasında sembolik bağlantı kullanmayın. `/pano` ilk proje dizinini yedek olarak
kullanmaz ve argüman kabul etmez.

Bot her istekte bu kasada `./bellek status --json` çalıştırır. Süre sınırı 10 saniyedir. Süre dolarsa yeniden
deneyin. JSON çıktısında `pano` alanı yoksa bot bellek motorunu güncellemenizi önerir.

## Bellek önerileri (/oneriler)

`/oneriler` bellek'in açık önerilerini (ör. benzer kayıt incelemesi) ayrı mesajlarla listeler: kimlik, gerekçe,
eski/yeni kayıt satırları ve altında **✅ Onayla** / **⛔ Reddet**. Dokununca bot, vault dizininde (`bellek_vault`
ayarı, yoksa `dizinler`in ilki) `bellek proposals approve|reject <id> --kanal telegram --kimlik <Telegram kimliğiniz>`
komutunu ajan ortam değişkenleri temizlenmiş olarak çalıştırır ve mesajı sonuçla günceller. Düğmeler bir kez çalışır,
yalnız eşleştirilmiş hesap dokunabilir. Ajan bu kanalı kullanamaz: bellek ajan ortamında reddeder, kabuk kapısı ajanın
kararı çalıştırmasını engeller; doğrudan çalıştırma açıkken botun koştuğu komutlara `BELLEK_AGENT=1` eklenir (ajanın önerdiği komut
öneri kanalını açamaz).

## İş modelleri (/kademe)

`/kademe` için bellek 0.148.0 veya üzeri gerekir (`bellek model ata`). Daha eski sürümlerde bot güncelleme önerir.

bellek işleri üç kademeye ayırır: **hafif** (özet, tarama, listeleme), **orta** (kod, hata düzeltme, araştırma) ve
**güçlü** (mimari karar, inatçı hata, güvenlik incelemesi). Her kademe sıralı bir `cli:model#efor` zinciridir.
`/kademe` (ya da `/model` menüsündeki **⚙️ İş modelleri**) her kademenin ilk modelini ve yedeklerini, hazır olmayan
halkaların nedenini, %80'i geçen kotaları ve açık önerileri gösterir. Gün içinde bir kota bitince bellek geçici olarak
sıradaki modele geçer; sayfa bunu "Şu an: …" satırıyla, dolu modeli açılış saatiyle yazar. Düğmeler: öneri için **✅ Uygula** / **✖ Reddet**,
kademe için **… değiştir** (`/model` ile aynı gruplar ve sayfalar → model → efor; geri ve iptal kaydetmez),
**↩ Geri al**, **🔄 Tara** ve **✖ Kapat**. Hiçbir öneri siz dokunmadan uygulanmaz; her değişiklik geri alınabilir,
yeni seçim yalnız seçtiğiniz hedefi kullanır. Planı doğrulanamayan modeller listede görünür, kaydedilmez.

Sesle veya yazarak “Bundan sonra basit işler için DeepSeek V4.1 Flash maks kullan” gibi açık bir tercih bildirin.
Bot tam sağlayıcı/model ve eforu gösterir; **Kaydet** ile aynı tabloya işler. Tek işte `--model` kullanmak tabloyu değiştirmez.
“Kalıcı yönetici tercihim openai/gpt-6.3-astra#medium veya claude-agent/opus#low” gibi eşdeğer seçeneklerde
öncelik atanmaz. İş için birini belirtin. Basit işler ve alt ajanlar hafif, yönetici güçlü kademesine karşılık gelir.

Bot yeni bir öneri çıkınca günde en çok bir kez, 09:00-22:00 arasında haber verir; aynı öneri yeniden duyurulmaz
(`kademe_bildirim: false` kapatır). Komut da `/pano` gibi yalnız güvenilir `bellek_vault` kasasında çalışır, model
çağırmaz.

`asistan-oc ac --kademe hafif|orta|guclu` kademe zincirindeki, botun açabildiği ilk modelle iş açar (`--model` ile
birlikte verilmez). Tam seçimde sağlayıcı korunur. Eski zincirlerde codex halkaları atlanır (botta codex oturumu yoktur), atlananların adı çıktıda yazar; uygun halka yoksa iş başlamaz ve komut hata döndürür.
Model tablosunu yalnız eşleştirilmiş kullanıcı geçerli bir düğmeye dokunarak değiştirir.
Asistanın `asistan-oc bellek` üzerinden model tablosuna erişimi yoktur. Kullanıcının adını verdiği model her zaman kademeden önce gelir.

## Komut çalıştırma (Onayla / Reddet)

Oturumun yanıtı tek bir ` ```bash ` bloğuyla biterse (OpenChamber'ın "kullanıcının çalıştıracağı komut" kalıbı,
ör. `git push`), Telegram'daki yanıtın altında **✅ Onayla** ve **❌ Reddet** düğmeleri çıkar. Onaylarsanız bot
komutu KENDİSİ ÇALIŞTIRMAZ: kodu isteyen oturuma "Kullanıcı onay verdi: şu komutu kendin çalıştır" mesajı ve
komut gider; komutu o oturum kendi kabuğunda çalıştırır, çıktısı normal yanıt olarak Telegram'a döner.
Reddederseniz oturuma "Kullanıcı reddetti, çalıştırma." iletilir. Düğmeler bir kez işlenir; mesaj kimliği
eşleşmesi zorunludur ve yalnız eşleştirilmiş hesap dokunabilir. Önceki sürümlerden kalan Çalıştır/Vazgeç
düğmeleri de çökmeden bu akışa uyar.

`komut_dogrudan_calistir` ayarı `true` yapılırsa eski davranış geri gelir: düğme **▶ Çalıştır (<klasör>)**
/ **✖ Vazgeç** olur ve komut botun kendisinde, düğme anında sabitlenen oturum klasöründe çalışır. Bu yolda
klasör doğrulanamazsa `dizinler[0]` yedeğine düşülmeden reddedilir (fail-closed); komut `\n`/`\t` dışında
kontrol karakteri ya da Unicode yön değiştirici (bidi override) içeriyorsa düğme gösterilmez. Botun
çalıştırdığı komut `komut_azami_sn` (varsayılan 300) sınırıyla, girdisiz ve son 64 KiB'lik sınırlı okuyucuyla
koşar (zaman aşımında süreç grubu öldürülür); çıkış kodu ve çıktı gizli anahtarlar (PEM, token, JWT,
`KEY=VALUE`) maskelenerek Telegram'a ve oturuma gider.

Her iki yolda da komut düğme verisinde değil, bot durumunda saklanır. Bu, Telegram hesabına erişen birinin bu
makinede komut çalıştırabilmesi (doğrudan çalıştırma açıkken) ya da oturuma komut iletebilmesi demektir. Bot
zaten oturumlara (kabuk erişimli ajanlara) mesaj gönderebildiği için yeni bir yetki eklemez, ama hesabınızı
iki adımlı doğrulamayla koruyun.

## Tam yetki (/yetki)

Asistan sohbetinde yetki açıkken her kullanıcı iletisine, ayrıca açılınca, yenilenince ya da kapanınca (süre dolması dahil) bot bunu asistana gidecek
sonraki mesajın sonuna kısa bir not olarak ekler; ayrı ileti gönderilmez.

Bir sohbete süreli tam yetki verilebilir (`tam_yetki_saat`, varsayılan 6, en çok 24 saat). Süre boyunca o
sohbetin OpenCode izin istekleri sorulmadan **bir kez** onaylanır ve Telegram'a kısa bir "🔓 Otomatik izin" notu
düşer. Üç yol:

- Ajan yanıtının son kısmında (son 300 karakter) "tam yetki" isterse altında **🔓 Tam yetki ver** / **✖ Verme**
  çıkar. Seçim oturuma mesaj olarak gider; ajan işe devam eder. Komutla biten yanıtta komut düğmesi önceliklidir.
- `/yetki` düğmeli ekran açar: durum, kalan süre ve yetkili öteki sohbetler; aç, yenile, kapat, tek tek kapat ve hepsini
  kapat düğmeleri aynı iletide çalışır. Eskimiş ekran yetki vermez, yalnız güncel durumu gösterir. Ekranı yalnız
  eşleştirilmiş hesap açar; asistan ya da iş metni açtıramaz.
- Yazarak da olur: `/yetki kapat`, `/yetki hepsini kapat`, `/yetki 30dk`, `/yetki 2sa`, `/yetki 1.5` (15 dk–24 sa). Yetkili sohbetler `/aktif` ve `/calisan` panelinde 🔓
  ile görünür; her "Otomatik izin" notunda **🔒 Yetkiyi kapat** düğmesi vardır.
- Bot o sohbette yanıt beklemiyorken de (ör. iş OpenChamber'dan başladıysa) tam yetkili sohbetin izinleri yoklanır.
- İzin sorusundaki **🔓 İzin ver + bu sohbete tam yetki** satırı isteği onaylar ve yetkiyi açar.

Düğmeler bir kez çalışır, mesaj kimliğine bağlıdır ve yalnız eşleştirilmiş hesap dokunabilir. Yetki verildiği anda
o sohbette yanıt bekleyen izin soruları da onaylanır. Her otomatik onay servis günlüğüne yazılır.

**Onay soruları.** Asistan sohbetinde yetki açıkken asistanın evet/hayır sorusu `[[onay:otomatik]]` işaretiyle
bitiyorsa bot düğme çıkarmaz, soruyu "✅ Tam yetkiyle onaylandı" satırıyla gösterir ve onayı (onay kaydına bağlı,
bot verdiği yazılı) asistana kendisi iletir. İşaret yoksa, soruda tanınan sıradan sözler dışında
bir şey geçiyorsa, kullanıcı bu arada yeni ileti yazdıysa ya da art arda 5 onay olduysa düğme kalır. İş sonucunu işleyen
turda ve sonrasında, kullanıcı yeni ileti yazana dek hiçbir soru kendiliğinden onaylanmaz. Onaya yanıt olarak yazılan
"hayır", "iptal" ya da "vazgeç" asistana gider; asistan başlayan işi durdurur. Kalan risk: asistan sizin iletinizi işlerken
bir işin çıktısını `asistan-oc durum` ile okuyup ondan etkilenebilir.

**Kapsam.** Asistan sohbetinin yetkisi, yetki açıkken asistanın `asistan-oc ac` ile açtığı bu cihazdaki işleri aynı bitişe
kadar kapsar (her onayda kayda yeniden bakılır). Kendi açtığınız sohbet, asistan oraya yazdı diye kapsama girmez. Yetki
kapanınca bağ silinir; yeniden açmak eski işleri geri getirmez, bir işte ayrıca kapatılan yetki o işte kapalı kalır:

| Arka uç | Tam yetkide |
|---|---|
| OpenCode | izin istekleri onaylanır |
| Claude Code | izin köprüsünden gelen istekler onaylanır |
| agy | yalnız URL okuma isteği onaylanır; komut ve dosya izinleri sorulur (agy hedefi bildirmez). agy komutları ve dosya okumayı sormadan çalıştırır, ama yalıtım içinde yalnız proje klasörünü görür |
| Öteki cihaz (claude, codex, opencode, agy) | kapsanmaz: izin köprüsü yok, yetki bilgisi gönderilmez; iş orada kendi kipiyle çalışır |

Yalnız bilinen araçlar (kabuk, dosya, arama, web, alt ajan) onaylanır; MCP ve tanınmayan araçlar ile hedefsiz istekler sorulur. Her arka uçta yine sorulan: silme (`rm` vb.), `sudo`, zorla gönderme, gizli dosya ve anahtarlar, yetki ayarları, bellek
onay/cihaz komutları. Süzgeç yalnız tanıdığı sıradan komutları geçirir; tanımadığını, çözemediğini ve
4000 karakterden uzununu sorar. Bu bir metin süzgecidir: çalıştırılan betiğin ya da testin içini göremez.

Sınırlar (izin istekleri): Botun kendi ayar/durum/token dosyalarına ve kimlik
bilgilerine (`~/.ssh`, `~/.gnupg`, `.netrc`, gh ve OpenCode kimlikleri) dokunan izin tam yetkide de sorulur. bellek
kasa korumaları (öneri kararı, kasa onayı) değişmez. `git push` kabuk kapısında engellenmez: ajana dışa dönük işler
için yine sorması söylenir, ama bu bir davranış kuralıdır, teknik engel değildir. Ajan isteği yalnız "tam yetki"
geçen son cümle bir istekse (istek fiili ya da soru) ve olumsuz değilse düğme açar.
Yetki `durum.json`da bitiş zamanıyla tutulur; süresi dolan ya da geçersiz kayıt kendiliğinden silinir.

Tam yetki verildiğinde o oturumda bekleyen izinler de onaylanır; botun kendi dosyalarına ya da kimlik bilgilerine
dokunanlar ve 0.22.1'den önce sorulmuş olanlar onaylanmaz, kendi düğmelerini bekler. Yetki geri alınınca sıradakiler durur.

## İşaretlenen ileti

- **Yanıtla / bölüm seçip alıntılama:** asistana iletinin kimden geldiği, saati, metni (en çok 1500 karakter) ve seçilen
  bölüm (kısaltılmadan) gider. Sesli iletide metin karşılığı, fotoğraf ve dosyada açıklama ve dosya adı gider. Bağlı iş
  varsa başlığı ve oturum kimliği de eklenir. Başka sohbetteki iletide Telegram yalnız seçilen bölümü verir.
- **Emoji tepkisi ve sabitleme:** tek başına tur açmaz, hiçbir soruyu yanıtlamaz; 6 saat içindeki sonraki mesaja bağlam
  olarak eklenir. Telegram belgesi tepki için botun yönetici olmasını şart koşar; özel sohbette gelmezse özellik susar.
- Metin alıntı veri olarak ayrılır; sırlar, PIN ve onay kodları gizlenir. Tepkide ve sesli iletide Telegram metni
  vermediği için son 150 iletinin kısaltılmış, maskelenmiş metni durum dizinindeki `cache/isaret.json`da (0600) tutulur;
  bellek'in cihaz yedeği `cache` dizinini atlar, bu kayıt kasaya ve GitHub'a gitmez.
- Tepki gelince günlüğe `emoji tepkisi alındı: ileti <kimlik>` yazılır (metin yazılmaz).

## Hangi onay hangi soruya ait?

Her onay sorusunun kalıcı bir kimliği vardır; `durum.json`da soru metni, saati ve ilgili işle durur, bot yeniden
başlasa da kaybolmaz (24 saat). Birden çok iş aynı anda onay bekleyebilir:

- Düğmeye basınca oturuma giden metin sorunun kendisini, soruluş saatini, işin başlığını ve oturum kimliğini taşır.
- Yanıtlanan iletide karar görünür (`→ ✅ Onaylandı · 14:05`). İkinci basış bir şey başlatmaz, verilmiş kararı söyler.
- Soruya "Yanıtla" ile yazılan "evet" / "hayır" düğmeye basmak gibidir. Sesle söylenen evet yalnız evet/hayır sorusunda
  doğrudan sayılır; komut, izin ve yetkide düğmeyle doğrulatılır.
- Düz yazılan "evet" yalnız tek açık soru varsa ve ondan sonra başka yanıt gelmediyse kendiliğinden bağlanır. Öteki
  durumlarda bot hangisi olduğunu düğmeyle sorar; seçilene dek hiçbir yere uygulanmaz.

## Uzak onay (bellek, tek dokunuş / rastgele 4 haneli kod)

bellek hassas bir işlem için onay istediğinde, bilgisayar başında değilseniz aynı isteği Telegram'dan
yanıtlayabilirsiniz. Özellik varsayılan kapalıdır ve **bellek tarafında**, kendi terminalinizde
`bellek uzak-onay kur` ile açılır. **bellek 0.91.0 ve sonrası**, PIN düzeyindeki işler için **0.94.0 ve sonrası** gerekir
(uzak onay protokolü v2; v1 ayarı kapalı sayılır, `kur` yeniden çalıştırılmalıdır). Bot yalnız bellek'in root'a ait
`/etc/bellek-uzak-onay.json` dosyasındaki `surum` (2), `etkin` ve `sohbetler` alanlarını okur; `token` alanına bakmaz.
Yol sabittir, ortam değişkeni değiştiremez; dosya root'a ait değilse, başkası yazabiliyorsa ya da bağlantıysa yok
sayılır. Dosya yoksa, `surum` 2 değilse ya da `etkin` true değilse hiçbir şey yapmaz. Botta `"uzak_onay": false` özelliği tamamen kapatır.

- Onay mesajını **bellek kendisi gönderir** (bot duyuru yapmaz): başlık, özet, son geçerlilik zamanı, **özet kodu**
  (masaüstündeki pencerede de görünen ilk 12 hane) ve **✅ Onayla** / **❌ Reddet** düğmeleri. Onayı taşıyan sır
  (anahtar) **yalnız düğmenin içindedir**; hiçbir dosyaya ya da sokete yazılmaz, bu yüzden aynı hesapta çalışan bir
  ajan düğmeye basılmadan onu göremez.
- Düğmeye basıldığında bot, sohbet hem botun eşleşmiş sohbeti hem bellek'in `sohbetler` listesindeyse,
  `~/.local/state/bellek/uzak-onay/istek-<id>.json` dosyasını doğrular ve kararı anahtarla birlikte isteğin Unix
  soketine iletir; sonucu düğmenin kısa yanıtında gösterir. Karar verilince bellek kendi mesajını düzenler.
- **Geri alınabilir işler:** ✅ Onayla yeterlidir. **❌ Reddet** her zaman hemen uygulanır.
- **Geri alınamaz işler (root, kalıcı silme, geçmişi değiştiren gönderim; bellek 0.94.0+):** ✅ Onayla'dan sonra bellek
  bu sohbete **rastgele 4 haneli bir kod** ve altında bir tuş takımı gönderir; PIN gerekmez. Aynı 4 haneyi sohbete
  yazarsınız ya da tuşlayıp ✅ Tamam'a basarsınız. Kodu bellek üretir ve doğrular (tek kullanımlık, 5 dakika, 3 deneme,
  sabit zamanlı karşılaştırma); bot onu bilmez. Yazılan rakamlar asistana gitmez, günlüğe yazılmaz, sohbetten silinir;
  `/iptal` adımdan karar vermeden çıkar. Hızlı basışlar sırayla ve eksiksiz iletilir. Bot yeniden başlayıp adımı
  unutsa bile açık bir `kod` isteği varken yazılan 4 rakam silinir ve hiçbir yere iletilmez (canlı kod asistana
  sızmasın); ✅ Onayla'ya yeniden basılır.
- **Birden çok açık istek:** bot her kod adımında kodun hangi iş ve işlem için olduğunu yazar. Kodu o iletiye (ya da
  bellek'in kendi iletisine) "Yanıtla" ile yazın veya isteğin kendi tuş takımından girin; düz yazılan kod silinir ve
  hiçbirine iletilmez.
- **bellek 0.93.x ile:** PIN tuş takımı (PIN `bellek pin kur` ile kurulur); yazılan 6-12 rakamlık mesaj silinir. Bu
  yönlendirici sürümü hâlâ okur, ama 0.94.0'dan sonra bellek bu akışı kullanmaz.
- Eski sürümden (PIN'li v1) kalan bir düğmeye basılırsa bot yalnız "bellek'i güncelleyin" der.
- Bu istekler hiçbir koşulda kendiliğinden onaylanmaz; **tam yetki de bu akışa dokunmaz**. Yalnız kuyruk dizini
  içindeki soketler, bu kullanıcıya ait düzenli dosyalar (bağlantı değil) ve `surum: 2` istekleri kabul edilir.
  Anahtar ve kod `durum.json`'a, günlüğe ya da hata iletilerine yazılmaz.

## Sesli mesaj

Bot iki yönlü yerel sesli mesajı destekler (yalnız stdlib kalır):

- **Gelen ses (STT):** Eşleştirilmiş kullanıcı `voice`, `audio` ya da `video_note` gönderdiğinde dosya Telegram'ın
  20 MB indirme sınırı denetlenerek durum dizini altındaki özel (`0700`) `ses_tmp` klasörüne indirilir ve iş bitince
  silinir (`/tmp` kullanılmaz). Sesi varsayılan olarak `ses` paketindeki TinyASR Türkçe çözer (`ses stt coz --json`; tepe
  RAM ~95–155 MB, özel adlarda Whisper'dan zayıf). TinyASR kurulu değilse ya da çökerse o ileti yedek Whisper'la çözülür:
  bağımsız `yonlendirici/stt_isci.py` betiği (`faster-whisper`, `mobiuslabsgmbh/faster-whisper-large-v3-turbo`, CPU/int8,
  Türkçe, VAD). Bot biriminin `MemoryMax=300M` sınırına takılmaması için ikisi de `systemd-run --user` ile bellek sınırlı
  geçici birimde başlatılır (Whisper'da 4 GB, `stt_systemd_run`) ve dosya bitince kapanır. Hep Whisper istenirse:
  `"ses": {"model": "whisper"}`. Anlaşılan metin önce `🎤 ...` olarak yankılanır, açıklama (caption) varsa sonuna eklenir,
  `[Sesli mesajdan çevrildi; yazım hataları olabilir.]` notuyla yazılı mesaj gibi asistana gider ("Yanıtla" ile
  yazıldıysa oturum notu da eklenir). `/` ile başlayan çözüm hiçbir zaman bot komutu sayılmaz; boş çözüm ya da hata
  durumunda hiçbir şey iletilmez.
- **Giden ses (TTS):** Sesli mesajla başlayan turlarda ve yazılı mesajda açıkça sesli yanıt istenen turlarda
  ("sesli özetle", "sesli olarak anlat", "sesli oku", "ses at", "ses kaydı gönder", "yanıt sesli olsun" gibi
  Türkçe çekimler ve doğal söyleyişler; bu bilgi `durum.json` içindeki `izlenen` kaydında saklanır) oturumun son
  yanıtı önce her zamanki gibi metin olarak, ardından yerel EMA Lightning sunucusundan (`tts_url`, yalnız
  `127.0.0.1`) üretilip `ffmpeg` ile mono 32k OGG/Opus'a çevrilerek `sendVoice` ile gönderilir. İstek asistan
  tarafından bir iş oturumuna (`asistan-oc ac`/`gonder`) iletilirse `sesli_istek` iş kaydına da taşınır ve iş
  bitince gelen sonuç özeti de sesli gönderilir (iş takip evresine geçince temizlenir). "sesli istemiyorum",
  "sesli yazma", "ses atma", "sesli değil" gibi olumsuz ifadeler, ses sistemi hakkındaki sorular ve yeterlik
  soruları ("ses atabiliyor musun?") ses üretmez; normal yazılı mesajlar yalnız metin yanıtı alır. Seslendirmeden
  önce kod blokları (sondaki `bash` bloğu dahil), URL'ler, Markdown işaretleri ve yalnız emoji içeren satırlar
  temizlenir; metin `tts_azami_karakter` sınırında cümle sonundan kesilir. TTS hata verirse metin yanıtı her
  zaman korunur: sesli başlayan otomatik akışta gürültülü hata mesajı atılmaz, yazılı mesajda açıkça sesli yanıt
  istendiyse kısa bir hata notu da gönderilir.
  Sesi açıp kapatan ve üreten yalnız koddur; "sesli yanıt vermeyi kes" gibi sözler `/ses` ile aynı ayarı değiştirir,
  asistana ses notu gitmez.
  Kalıcı sesli yanıt açıkken (`/ses`) botun kendi yazdığı, okunması gereken iletiler de seslendirilir: iş oturumunun
  soruları (ses kaydına "Yanıtla" ile yazmak da soruyu yanıtlar), izin istekleri, "hâlâ çalışıyor"
  bildirimi ve öteki cihazdaki işin sonucu. Menüler, düğme sonuçları ve kısa onay iletileri yazılı kalır.
  Kod ya da PIN olabilecek ileti ve komut geçen satır hiçbirinde okunmaz.
- Fotoğraf, belge gibi diğer ekler eski davranışını korur.

### Sessiz gölge STT kıyası, ses arşivi ve model seçimi (`ses.*`)

İsteğe bağlı `ses` bloğu üç bağımsız ayar taşır; hiçbiri yoksa sesi TinyASR çözer, gölge ve arşiv kapalıdır:

- **Gölge STT (`ses.golge`):** Yalnız `ses.model` `"whisper"` iken çalışır. Whisper çözümü **bittikten** sonra arka iş parçacığında `ses stt coz --json <dosya>`
  (TinyASR) çalışır. Ana yanıt ve yönlendirme yalnız whisper'dan gelir, hiçbir bekleme eklenmez ve gölge sonucu
  Telegram'a/asistana gitmez. Süreç içi tek kilit vardır (aynı anda bir gölge, kuyruk en çok 3; fazlası günlükte
  `atlandı` olarak düşer, ses yine arşivlenir). Süre ve tepe RAM `yonlendirici/golge_isci.py` sarmalayıcısıyla
  `systemd-run --user` (`MemoryMax=2G`, `RuntimeMaxSec`, `Nice=10`, `CPUWeight=20`) altında ölçülür.
  Eski anahtarlar (`python`, `model_dizini`, `vad_model`, `azami_parca_sn`, `gunluk`) sessizce yok sayılır.
- **Ses arşivi (`ses.arsiv`):** Gölgeden bağımsızdır; gölge kapalıyken de açılabilir. Blok yoksa ya da `acik: false`
  ise kapalıdır. Telegram'dan inen özgün baytlar (`voice`, `audio`, `video_note`) `0700` dizine `0600` izinle
  `<YYYY-MM-DDTHHMMSS>_<sha256 ilk 12>.<uzanti>` adıyla ve `dizin.jsonl` satırlarıyla atomik yazılır.
  Aynı `sha256` ya da `file_unique_id` iki kez yazılmaz; metinler `_maskele` ile saklanır; bilinmeyen ek alanlar
  korunur. Dizin `~/.local/share/telegram-yonlendirici`, `~/.local/state`, `~/.config` altında, bir git deposunun
  içinde ya da `/tmp` altında ise arşivleme yapılmaz (cihaz yedeği o dizinleri GitHub'a yollar).
  - **PIN/kod koruması:** Metin bilinmeden (ya da çözüm hata verdiyse) arşive yazılmaz. Whisper ya da TinyASR
    metni PIN/kod, 4+ ardışık rakam (yalın yıl `19xx`/`20xx` hariç) veya 3+ ardışık tek haneli sayı sözcüğü
    içeriyorsa ya da uzak onay kodu beklenirken ses geldiyse ses de metin de saklanmaz; TinyASR sonradan kod
    bulursa yazılmış kayıt ve dosya silinir.
  - **Boyut bildirimi:** Toplam arşiv boyutu 1 GB'ı aşınca hiçbir dosya silinmez; bir kez (kalıcı işaretli) kısa
    Telegram haberi gider.
- **Ana model (`ses.model`):** `"tinyasr"` (0.26.0'dan beri varsayılan) veya `"whisper"`. `"tinyasr"` iken ana çözüm
  `ses stt coz --json` ile yapılır, whisper koşmaz, gölge kendiliğinden durur, arşiv sürer; TinyASR çökerse ya da kurulu
  değilse o iletide (uzun seste yalnız o parçada) whisper'a düşülür ve günlüğe yazılır. Tanınmayan değer varsayılana düşer.

| `ses.*` alanı | Varsayılan |
|---|---|
| `ses.model` | `"tinyasr"` (`"tinyasr"` \| `"whisper"`) |
| `ses.arsiv.acik` | `true` (blok varsa; blok yoksa kapalı) |
| `ses.arsiv.dizin` | `~/.local/share/ses-arsivi` |
| `ses.golge.acik` | `true` (blok varsa; blok yoksa kapalı) |
| `ses.golge.ses_komutu` | PATH'te `ses`, yoksa `~/.local/bin/ses` |
| `ses.golge.zaman_asimi_sn` | `15` |
| `ses.golge.bellek_siniri` | `2G` |
| `ses.golge.systemd_run` | `true` |
| `ses.uzun_esik_sn` | `120` |
| `ses.parca_sn` | `90` (60–120 sn aralığında sessizlikten kesim) |
| `ses.uzun_metin_karakter` | `12000` (üstü `.txt` belge + yerel 0600 dosya) |
| `ses.otomatik_azami_karakter` | `6000` (otomatik sesli yanıtta; açık istekte sınır yok) |

### Uzun ses tanıma, uzun seslendirme ve Telegram sınırları

- **İndirme dayanıklılığı:** `dosya_indir` 5xx, ağ hatası, zaman aşımı ve yarım gelen dosyada (`Content-Length`'ten az bayt) artan beklemeyle toplam en çok 5 deneme yapar; 404/410'da `getFile` bağlantısını bir kez yeniler; öteki 4xx'lerde hemen hata verir ve yarım dosya bırakmaz. İndirme hatası ile STT çözme hatası kullanıcıya ayrı bildirilir.
- **Uzun tanıma (`> ses.uzun_esik_sn`, varsayılan 120 sn):** Eşik altındaki sesler bugünkü yolla birebir çözülür. Eşiği aşan sesler `ffmpeg silencedetect` çıktısı akışla okunarak 60–120 sn (`ses.parca_sn`, varsayılan 90) aralığındaki en uzun sessizliğin ortasından bölünür (sessizlik yoksa üst sınırda kesilip 2 sn örtüştürülür; yalnız örtüşen kesimde sözcük dizisi tekilleştirilir, gerçek tekrarlar silinmez). Her parça çözülmeden hemen önce 16 kHz mono WAV olarak çıkarılıp çözülünce silinir. Whisper yolunda `stt_isci.py --parcalar` modeli bir kez yükler (`condition_on_previous_text=False`); TinyASR yolunda parça başına `ses stt coz --json` koşar. Parça hatasında ya da işçi çökmesinde yalnız o parça en çok 3 kez denenir (TinyASR yolunda üçüncü deneme Whisper'ladır), olmazsa `[… DD:SN-DD:SN arası çözülemedi]` işareti kalır.
- **Kalıcılık ve sıra:** İşler `<durum>/cache/ses_isleri/<kimlik>/` (0700; dosyalar 0600; cihaz yedeğine girmez) altında `is.json` ve parça başına `fsync`'li `sonuclar.jsonl` ile saklanır. Aynı anda en çok bir uzun iş çalışır; kısa sesler, yazılı iletiler ve onay/PIN kapıları hiç beklemez. Bot yeniden başlarsa yarım iş kaldığı parçadan ya da teslim aşamasından sürer; 7 günden eski yarım işler kullanıcıya bildirilip kaldırılır. 12.000 karakteri aşan transkript Telegram'a `.txt` belge (`sendDocument`) ve kısa özet satırıyla, asistana `0600` yerel dosya yoluyla iletilir. Uzun ses hiçbir zaman onay/"evet" yanıtı sayılmaz. Gölge TinyASR, whisper işi bittikten sonra ve başka uzun iş yokken aynı parçalama ile koşar.
- **Uzun seslendirme (TTS):** `tts_azami_karakter` (varsayılan 1500) artık kesme değil parça boyudur. Metin bütün olarak temizlenip PIN denetiminden geçer, sonra cümle sınırından bölünür (hiçbir metin düşmez). Otomatik sesli yanıtta `ses.otomatik_azami_karakter` (varsayılan 6000) üstünde cümle sonunda durulup `"Devamı yazılı iletide."` eklenir; kullanıcı açıkça istediyse sınır yoktur ve iş kesilirse açılışta kaldığı parçadan sürer. Parçalar tek tek diskte Opus'a çevrilir (birikmiş WAV RAM'de tutulmaz); kısa sesli yanıtlar parçalar arasında öncelik kilidiyle öne geçer. Çıktı 45 MB veya 60 dakikayı aşınca parça sınırında yeni dosyaya geçilir ve `"1/3"` gibi açıklamayla sırayla akıştan (`Content-Length` hesaplı, sabit RAM) gönderilir.
- **Telegram sınırları ve notlar:**
  - `getFile` indirme sınırı **20 MB**, `sendVoice`/`sendAudio`/`sendDocument` gönderme sınırı **50 MB**'tır. 32 kbit/sn'de 20 MB yaklaşık **87 dk**, 50 MB yaklaşık **3 sa 38 dk** eder; gerçek Telegram sesli iletileri yaklaşık 42 kbit/sn olduğundan 20 MB yaklaşık **66 dk** sürer.
  - 1 MB üstü sesli iletiler Telegram istemcisinde sesli mesaj yerine dosya olarak görünebilir.
  - `sendVoice` zaman aşımına düşüp sonucu belirsiz kaldığında yapılan yeniden denemede Telegram sunucusu ilk isteği işlemişse aynı ses parçası ikinci kez gidebilir.
  - Daha büyük dosyalar için seçenek olarak yerel Telegram Bot API sunucusu (indirme sınırsız, gönderme 2000 MB) kullanılabilir; bu paket onu kurmaz.

## Devam yanıtları ve çalışan işler

Yanıt iletildikten sonra oturum `takip_saat` (varsayılan 6) saat takip edilir (`takip_aralik_sn`, varsayılan 20 sn).
Ajan "arka planda sürüyor" deyip durur, iş bitince kendiliğinden (synthetic `<background-result>` mesajıyla) yeni bir
tur açıp sonucu yazarsa o yanıt da aynı Telegram mesajına yanıt olarak gelir; sesli başlayan sohbette sesli de gelir.
OpenChamber'dan yazılan turlar iletilmez; her yanıt bir kez gider, takip yeniden başlatmada korunur. `takip_saat: 0`
kapatır. `/calisan` paneli çalışan OpenCode sohbetlerinin yanında çalışan agy işlerini de gösterir (agy-alt: model,
klasör, süre; görev metni gösterilmez).

`/calisan` botun kendi izlediği işlerin yanında OpenCode servisindeki (`service.json`: adres + parola, Basic auth)
`GET /api/session/active` listesinden **gerçekten çalışan** oturumları gösterir; OpenChamber'da elle açılan oturumlar da
buna dahildir. Her iş numaralı ayrı bir bloktur: durum simgesi (▶️ çalışıyor, ❓ yanıtınızı bekliyor, ⏸ alt ajanı
çalışıyor), kısa başlık, model, klasör, cihaz ve turun başından bu yana geçen süre. Aynı oturum kimliği iki kez yazılmaz, botun izlediği oturumlar `📌 bot işi` ile işaretlenir.
Botun eşleşmiş asistan oturumu (ve alt ajanları) listede hiç görünmez.

Eşleşmiş cihazlarda bellek 0.141.0 ile doğrudan açılan OpenCode, Claude Code, Codex ve agy
oturumlarının kanca özetleri `/calisan` ve `asistan-oc liste` içinde cihaz adıyla görünür.
`asistan-oc durum ot-…` salt okunur. Konu etiketleri ve varsa tanınan kısa sonuç gösterilir.
Bilgi mevcut kutu yayını ve yoklamasıyla normalde 5 dk 30 sn içinde gelir. Kapanış bildirimi
gelirse hemen, aksi halde 10 dk etkinlik görülmeyince çalışıyor sayılmaz. Kancası kapalı oturumlar
ve kurulumdan önceki turlar kapsama girmez.

Çalışıyor sayılmanın şartı: `busy` damgası 10 dakikadan yeni (`CALISAN_BAYAT_SN`), tur bitmemiş (`idle` busy'den
yeni değil), aktif liste türü çalışıyor ve OpenChamber durumu "bitti/boşta" demiyor. Bayat damgalı oturumlar
gösterilmez; emin olunamayan hiç gösterilmez. Bir sayfada en çok 5 iş vardır (`CALISAN_AZAMI`); ◀️ / ▶️ düğmeleri
aynı iletide sayfa değiştirir. Servis erişilemezse komut çökmez: gerçekten çalışan bot işleri listelenir ve tek satır `⚠️`
uyarısı eklenir.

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

## Cihaz seçimi

`bellek kutu` ile eşleşmiş başka cihaz varsa, bot tek yerde çalışsa da işler ona verilebilir; ek ayar gerekmez.

- `/cihaz` menüsü cihazların durumunu gösterir; düğmeye dokunmak **varsayılan cihazı** değiştirir (metinle:
  `/cihaz varsayilan <ad>`).
- Tek işlik seçim varsayılanı değiştirmez: `/cihaz <ad> [@ajan] [#proje] <iş>` ya da asistana "bunu sunucuda yap" demek.
- Durum tek iletide izlenir, sonuç aynı sohbete gelir; sonuca yanıt yazmak işi sürdürür. `/calisan` ve
  `asistan-oc liste` işin cihazını yazar. Yalnız Telegram'dan verilen işler bildirilir.
- **`/cihaz sifre`** öteki bir cihazın `sudo` parolasını girmenizi sağlar (bellek 0.146.0 ya da sonrası ve kurulu
  parola aracısı gerekir). Cihazı düğmeyle seçersiniz, bot hesabı ve SSH kimliğini gösterir, parolayı düz ileti olarak
  yazarsınız. Bot iletiyi okur okumaz siler, bağlantıyı ve yönetici yetkisini dener, yalnız **Kaydet**'e basarsanız mühürlü
  saklatır. Parola asistana, kasa kutusuna, durum dosyasına ve günlüğe girmez. **Kalan risk:** ileti silinmeden önce Telegram
  sunucusundan, bildirimlerden ve botun belleğinden geçer; bunu istemiyorsanız bilgisayarda `bellek cihaz parola` kullanın.
  Parola beklenirken bot başka cihaza devredilirse yalnız istem iletisine yazılan yanıt yakalanır (Telegram yanıt kutusunu
  kendiliğinden açar). Süre dolduktan, deneme ya da kayıt başarısız bittikten sonraki bir dakika içinde yazdıklarınız da parola
  sanılıp silinir; bilinen komutlar çalışır. Cihaz düğmesine
  basmadan önce ya da `/iptal` sonrasında yazılan ileti ise sıradan iletidir, asistana gider: parolayı yalnız istem gelince yazın.
  İleti silinemezse bot bunu söyler, siz silin. Adres sorusuna yazılan ileti de
  silinir, ama adres biçiminde bir parola (`ad@sözcük`) adres sanılıp süreç argümanına ve hata iletisine düşebilir.
- Cihaz kapalıysa bu söylenir ve iş 24 saat sırada bekler; o cihaz işi kabul etmezse (`bellek kutu izin`) ⛔ ile bildirilir.
  İş hiçbir durumda kendiliğinden başka cihaza geçmez.

## İki cihaz (isteğe bağlı)

Aynı bot iki cihazda kurulu olabilir; aynı anda yalnız biri Telegram'ı dinler. Ana cihaz kapanınca yedek devralır, ana
dönünce geri geçer. Devir ve geri dönüş sohbette bildirilir. Cihazlar farklı ağlarda olabilir: SSH kullanılmaz.

- **Kim dinliyor?** Hakem Telegram'dır. Her bot kendi nabzını kullanılmayan bir dil/kapsam için `setMyCommands` ile yazar,
  ötekininkini okur (menüde görünmez). Telegram'a 60 sn ulaşamayan bot dinlemeyi kendisi bırakır; yedek ana cihazdan 180 sn
  (düzgün kapanışta 45 sn) haber alamayınca devralır. Yarım kalan ileti yeniden çalıştırılmaz, bildirilir.
- **Öteki cihaza iş:** `/cihaz <ad> [@ajan] [#proje] <iş>`. İş `bellek kutu` ile özel kasa deposu üzerinden gider ve o
  cihazın kendi ajanı yapar. Tek ileti sırada → alındı → sürüyor durumunu izler, sonuç ayrı ileti olarak gelir. ⏹ durdurur;
  çakışma ya da kalan testte "Çözmeyi dene" çıkar; sonuca yanıt yazmak işi sürdürür. `#proje` yoksa iş salt okunurdur.
- **Cihaz seçilmezse** iş, varsayılan seçilmediyse o anda devrede olan cihazda açılır. Varsayılan her botta ayrı tutulur.
- **Ana kapalıyken** oradaki oturumlara ulaşılamaz; ona verilen iş 24 saat sırada bekler.
- Ana cihazın onay kodu ve düğmeleri yedekte geçmez.

Kurulum: önce iki cihazda [bellek kasa kutusu](https://github.com/turkerinal/bellek/blob/main/docs/kutu.tr.md) (`bellek kutu`
komutu olan sürüm) kurulur ve servisi çalışır. Sonra ayara, **önce ana cihazda**, `iki_cihaz` eklenir:

```json
{"iki_cihaz": {"rol": "ana", "ad": "laptop", "es_ad": "sunucu", "ajan": "claude"}}
{"iki_cihaz": {"rol": "yedek", "ad": "sunucu", "es_ad": "laptop", "ajan": "claude",
               "sohbet": {"chat_id": 1, "user_id": 1}}}
```

Adlar `bellek cihaz liste`dekilerle aynı olmalıdır. Yedek aynı token'ı kullanır (`0600`); kendisi eşleşemez, sohbeti ayardan
alır. Kapatırken önce yedeği durdurun. Yedekte token'ı okuyabilen herkes botu yönetebilir: token'ı yalnız güvendiğiniz
cihaza koyun, şüphede @BotFather'dan yenileyin.

## Kurulum

```sh
mkdir -p ~/.config/telegram-yonlendirici && chmod 700 ~/.config/telegram-yonlendirici
# 1) token (0600) — @BotFather → /newbot
install -m 600 /dev/null ~/.config/telegram-yonlendirici/token   # sonra token'ı bu dosyaya yazın
# 2) ayar: en az oturumların açılacağı dizin
echo '{"dizinler": ["/yol/proje"]}' > ~/.config/telegram-yonlendirici/ayar.json
# 3) servis (Linux, systemd kullanıcı birimi; Python, bu klasör ve kurulu arka uçların (opencode, claude, agy) yolu kurulumdan alınır)
python3 -m yonlendirici servis
systemctl --user daemon-reload && systemctl --user enable --now telegram-yonlendirici
# 4) denetim: her sorun için ne yapılacağını söyler (salt okunur; --cevrimdisi Telegram'a sormaz)
python3 -m yonlendirici kontrol
# 5) eşleştirme: kodu Telegram'da /start <kod> olarak yazın (botun @adı da yazılır)
python3 -m yonlendirici eslestir
```

systemd olmayan sistemlerde `python3 -m yonlendirici calistir` ön planda çalışır.

`kontrol` hiçbir dosyayı değiştirmez; sırayla Python sürümünü, `ayar.json`u (JSON hatası satırıyla, dizinlerin
varlığı), token dosyasını (varlık, `0600`, biçim; token yazdırılmaz), Telegram'ın token'ı kabul edip etmediğini
(`getMe`, botun @adı), arka uçları ve PATH'i, `asistan-oc`u, asistan yönergesini, agy asistan onayını, eşleşmeyi,
systemd servisini ve sesli mesaj önkoşullarını denetler. Her ✗ ve ⚠ satırının altında ne yapılacağı yazar; ✗ varsa
çıkış kodu 1'dir.

`asistan` ajanını `~/.config/opencode/agents/asistan.md` olarak, `asistan-oc` sarmalayıcısını `PATH`te
(`~/.local/bin/asistan-oc`) kurun. `python3 -m yonlendirici durum` eşleşmeyi, asistan oturumunu, izlenen işleri ve
yanıt bekleyen düğmeleri kısaca gösterir; `python3 -m yonlendirici` tek başına komutları listeler.

Komutlar: `/yeni <metin>`, `/aktif` (asistan oturumu, modeli, eforu), `/model` (grup → model → efor düğmeleri ya
da `/model claude-agent/opus high`; gruplar ve modeller sayfalıdır, kesilmez; bir arka ucun kataloğu okunamaz ya da boş
dönerse ya da son tam listede olan bir grup gelmezse menü ⚠️ ile söyler; asistan oturumu OpenCode, Claude Code CLI
(`claude-code`) ve Antigravity CLI (`agy`, ilk seçimde açık risk onayıyla) arasında geçebilir ve her arka uçtaki
asistan oturumunu yeniden kullanır; bir iş iletisine yanıt olarak yazılan `/model` ve `/efor` o işin modelini
değiştirir ve iş oturumu yalnız kendi arka ucundaki modellere geçer, ötekiler 🚫 ile nedeni ve modelleriyle görünür), `/efor`, `/son`, `/yetki` — bunlar asistan oturumuna uygulanır (asistan oturumu yokken `/son`, `/aktif` ve düz `"dur"` yeni oturum açmaz); `/kota`,
`/calisan`, `/bekleyen`, `/pano`, `/oneriler`, `/kademe`, `/yardim [konu]`.

- Çalışan asistanı durdurmak için düz `"dur"` yazın; bir iş iletisine (veya öteki cihazdaki işin iletisine) yanıt olarak yazılan `"dur"` yalnız iş sürüyorsa ve gerçekten durdurulursa burada biter (asistana gitmez). İş zaten bitmişse ya da durdurma hata verirse (uzak işlerdeki bitmiş/hata bilgisi dahil) veya diğer her `"dur"` iletisinde bot çalışan asistan turunu (yanıtlanan eski asistan oturumu da çalışıyorsa onu da) hemen keser ve asistan oturumu varsa iletiyi normal bağlamıyla (ne olduğunu bot notuyla ekleyerek) asistana da iletir; böylece süren iş durdurulabilir veya bekleyen iş başlatılmaz. Asistan oturumu yoksa yeni oturum açılmaz ve `/calisan` ipucu verilir. Düz `"dur"` ve `"hayır"` otomatik onayı da keser. Sesli mesajla söylenen `"dur"` botta doğrudan kesme yapmaz, normal mesaj olarak asistana iletilir. Eski `/dur` ve `/durdur` komutları kaldırıldı; yazılırsa bot hiçbir oturum açmadan ya da asistana iletmeden `"dur"` yazılmasını hatırlatır.

- `/yardim` kısa bir özet ve komut listesidir; `/yardim izin`, `/yardim komut`, `/yardim yetki`, `/yardim ses`, `/yardim uzak`, `/yardim pano`
  o konuyu ayrıca anlatır. Eşleşince kısa bir karşılama ve bu özet gelir.
- `/bekleyen` yanıt bekleyen soruları (izin, komut onayı, kasa onayı, evet/hayır, tam yetki, bellek önerisi, form; en
  yeni 8 tanesi) metni, işi ve **çalışan düğmeleriyle** yeniden gösterir. OpenCode'da artık beklemeyen izin soruları
  ayıklanır; model seçimi sayılmaz. bellek'in kendi onayları yalnız adıyla yazılır, düğmesi kendi iletisindedir.
- Komutlar Türkçe harfle de yazılabilir (`/yardım`, `/çalışan`, `/öneriler`); `/help`, `/oneri`,
  `/bekleyenler` eş addır.
- Argümansız ve bilinen tek bir komuta çok yakın bir yazım hatası (`/kot`, `/yardm`, `/calsan`) asistana gitmez;
  bot doğru komutu dokunulabilir biçimde önerir. Başka `/` ile başlayan metinler komut sayılmaz, asistana mesaj
  olarak gider.

## Ayar (`~/.config/telegram-yonlendirici/ayar.json`)

| alan | anlam |
| --- | --- |
| `dizinler` | OpenChamber proje dizinleri; asistan oturumu ve asistanın açtığı işler ilkinde açılır (zorunlu) |
| `bellek_vault` | Güvenilir bellek kasasının yolu. `/pano` için zorunlu. Alan boşsa `/oneriler` ve `asistan-oc bellek` ilk proje dizinini kullanır. |
| `asistan_model`, `asistan_ajan`, `asistan_baslik` | asistan oturumunun modeli (varsayılan `opencode-go/deepseek-v4.1-flash`), ajanı (`asistan`) ve başlığı |
| `isler_aralik_sn` | `asistan_isler.jsonl` kuyruğunun ve izlenen işlerin yoklama aralığı (varsayılan 10 sn) |
| `is_sonucu_azami` | asistana iletilen iş sonucunun en uzun metni (varsayılan 6000 karakter) |
| `bekleme_uyari_sn`, `izleme_azami_sn` | "hâlâ çalışıyor" bildirimi (900 sn) ve en uzun izleme (6 sa) |
| `takip_saat`, `takip_aralik_sn` | yanıt sonrası takip süresi (6 sa; 0 kapatır) ve aralığı (20 sn) |
| `tam_yetki_saat`, `komut_azami_sn`, `komut_dogrudan_calistir` | tam yetki süresi (6 sa), botun çalıştırdığı komutun süre sınırı (300 sn; yalnız doğrudan çalıştırma açıkken) ve eski doğrudan çalıştırma yolu (varsayılan `false`) |
| `uzak_onay` | `true` (varsayılan): bellek'in uzak onay ayarını izler (bellek'te `bellek uzak-onay kur` ile açılmadıysa yine kapalı); `false`: bot uzak onaya hiç bakmaz |
| `kota_kaynaklari` | `/kota`da gösterilen kaynaklar ve sırası |
| `kademe_bildirim` | `true` (varsayılan): yeni iş modeli önerisini günde en çok bir kez bildirir |
| `evren_base` | `/kota`daki EvrenLLM kotasının adresi (kuruma özgü). Anahtar yalnız bu sunucuyu gösteren sağlayıcılardan alınır |
| `stt_python` | yedek Whisper (ya da `ses.model: "whisper"`): `stt_isci.py` için `faster-whisper` yüklü Python yolu (varsayılan `~/bellek-projects/video-yap/.venv/bin/python`) |
| `stt_systemd_run` | `true` ise STT işçisini `systemd-run --user` (`MemoryMax=4G`) geçici biriminde çalıştırır |
| `stt_azami_sn` | STT zaman aşımı (sn; varsayılan 300) |
| `stt_model` | `faster-whisper` model adı (varsayılan `mobiuslabsgmbh/faster-whisper-large-v3-turbo`) |
| `tts_url` | yerel EMA Lightning OpenAI-uyumlu TTS adresi (varsayılan `http://127.0.0.1:8890/v1/audio/speech`; yalnız loopback) |
| `sesli_yanit` | `true` ise sesli mesajla başlayan ve yazılı mesajda açıkça sesli yanıt istenen turların yanıtı (iş oturumuna iletilirse iş sonucu özeti de) ek olarak sesli mesaj (`sendVoice`) ile gönderilir |
| `tts_azami_karakter` | uzun seslendirmede parça boyu (varsayılan 1500; cümle sınırından bölünür, metin düşmez) |
| `tts_azami_sn` | TTS isteği zaman aşımı (sn; varsayılan 120) |
| `ffmpeg` | ses çözme ve OGG/Opus dönüşümü için `ffmpeg` yolu (varsayılan `/usr/bin/ffmpeg`) |
| `iki_cihaz` | iki cihaz düzeni; yoksa tek cihaz. Bkz. "İki cihaz" |
| `ses.model` | ana STT modeli: `"tinyasr"` (varsayılan; hata durumunda whisper'a düşer) veya `"whisper"` |
| `ses.arsiv` | isteğe bağlı yerel ses arşivi (`acik`, `dizin`); gölgeden bağımsız. Bkz. "Sessiz gölge STT kıyası, ses arşivi ve model seçimi" |
| `ses.golge` | sessiz gölge STT kıyası (`ses stt coz` / TinyASR); yoksa kapalı, blok varsa varsayılan açık |
| `ses.uzun_esik_sn`, `ses.parca_sn`, `ses.uzun_metin_karakter`, `ses.otomatik_azami_karakter` | uzun ses eşiği (120 sn), parça hedefi (90 sn), belge teslim eşiği (12000 krk) ve otomatik sesli yanıt üst sınırı (6000 krk). Bkz. "Uzun ses tanıma, uzun seslendirme ve Telegram sınırları" |

## Gizlilik

Bot sohbetleri uçtan uca şifreli değildir. Mesajlar ve oturum yanıtları Telegram sunucularından geçer. Token
yalnız `token` dosyasında durur, günlüğe ve hata iletilerine yazılmaz (ağ hatalarında yalnız hata türü yazılır).
OpenCode hata iletileri Telegram'a gider; adreslerdeki `kullanıcı:parola@` kısmı maskelenir. EvrenLLM anahtarı OpenCode kimlik
deposundan salt okunur okunur, diske yazılmaz.

## Test

`python3 -m unittest discover -s tests`
