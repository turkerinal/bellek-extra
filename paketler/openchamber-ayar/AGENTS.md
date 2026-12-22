# OpenChamber ayarları / OpenChamber settings

Bu paket bellek 0.121.0 ve üzerindeki isteğe bağlı ayar modülünü kullanır.
Kurulum adımlarını kullanıcının güvenilir kasa kökünde uygulayın.

1. `./bellek openchamber --json` ile durumu okuyun. `ek_yok` varsa durun:
   `bellek/ekler/openchamber/` içeren tam motor dağıtımı gerekir. Eklenti kodunu başka yerden kopyalamayın.
2. Sıkıştırma, sıcak tutma ve çakışan araçlarla ilgili değişiklikleri açıklayın.
   Otomatik ayarların bu cihazdaki tüm kasaları etkilediğini belirtin. Kullanıcının bu paketi istemesi onay sayılır; yeniden sormayın.
3. `./bellek openchamber --otomatik ac` ile etkinleştirin. `./bellek openchamber --oto --json`
   ile mevcut kullanıcı değişikliklerini koruyarak şimdi uygulayın. `kapali`, `yok`, `bekleyen` veya
   `ok: false` varsa nedeni bildirin. `BELLEK_OPENCHAMBER=0` önceliklidir.
4. `./bellek openchamber` ile doğrulayın. `--uygula` elle değiştirilmiş değerleri de yeniler ve
   genel skill ayarlarını değiştirir; kurulumda kullanmayın.

`./bellek openchamber --otomatik kapat` sonraki otomatik yazımları durdurur. Önceki ayarları geri yüklemez.
Dosyaları değiştirmeden önce alınan yedekler değişen dosyanın yanında `*.bellek-yedek-*` adıyla bulunur.

## English

Run the commands above from the trusted vault root. Check the bundled module first; if absent, stop and
use a full matching engine distribution. Explain the device-wide settings; the user's request for this package is
the approval, so do not ask again. Apply with `--oto --json`, preserving user edits. Report skipped or pending changes and
verify the result. Avoid `--uygula` during installation. Disabling automation leaves current settings intact.
