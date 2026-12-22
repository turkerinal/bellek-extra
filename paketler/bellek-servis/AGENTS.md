# bellek-servis — kurulum talimatı (LLM için)

Bu paket bellek kasasını arka planda denetler. bellek 0.133.0 ve sonrası onu Linux'ta (systemd kullanıcı oturumu olan)
**kendiliğinden kurar**; elle kurmanız gerekmez.

## Kesin kurallar

- Kullanıcı kapattıysa yeniden kurmayın. Kapatma: `./bellek extra kapat bellek-servis`, açma: `./bellek extra ac bellek-servis`.
- Bu klasörden ikinci bir kopya kurmayın: iki kopya aynı `bellek-servis.timer` birimini kullanır ve biri ötekini ezer.
- Root yok, `sudo` yok. Telegram belirtecini yazdırmayın.
- `teshis_zinciri` (yapay zekâ teşhisi) ve `otomatik_guncelleme` ayarlarını kullanıcı istemeden açmayın.

## Durum ve sınama

```sh
systemctl --user status bellek-servis.timer
journalctl --user -u bellek-servis.service -n 30
python3 -m unittest discover -t . -s tests -q     # bu klasörde; ağ gerekmez
```

Ayarlar ve denetimler: [README.md](README.md).
