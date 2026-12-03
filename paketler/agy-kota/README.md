# agy-kota

Antigravity CLI (`agy`) kotasını OpenChamber'ın **Ayarlar → Kullanım** sayfasında (üstbilgi, Work Status ve tepsi
dahil) gösteren OpenChamber uzantısı. Dört satır: Gemini ve Claude/GPT havuzlarının 5 saatlik ve haftalık kullanımı.

- Kaynak: `agy --sandbox -p "/usage"` (resmi komut, model çağrısı yapmaz, ~3 sn). Çıktı `grup<TAB>pencere<TAB>kalan%<TAB>sıfırlanma`.
- **Kullanılan** yüzde gösterilir: `kullanılan = 100 − kalan`, satırda `%N` yazar (%100 = kota bitti,
  %0 = hiç kullanılmadı). Çubuk %50'de sarı, %80'de kırmızı olur.
- Kimlik bilgisi, OAuth belirteci ya da ağ erişimi yoktur; Google ile yalnız resmi `agy` konuşur.
- Sonuç 30 sn önbelleklenir; `agy` kasada değil `/tmp/agy-kota` içinde çalışır; her zaman `--sandbox`.
- `agy` yolu: `AGY_BIN`, sonra `~/.local/bin/agy`, sonra `PATH`.
- Model başına sayaçlar (ör. "Gemini 4 Argon") çıktıda görünürse ek satır olarak çıkar.

Kurulum: OpenChamber → Ayarlar → Uzantılar → Uzantı ekle → bu klasör → "İzin ver ve etkinleştir"
(izin satırı: `agy` çalıştırır). Test: `node --test`.
