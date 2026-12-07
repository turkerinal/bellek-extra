"""Bir mesajın hangi oturuma, hangi gerekçeyle teslim edildiği (bot.teslim'e geçen küçük kayıt).

Eski karar modeli yönlendirmesi kaldırıldı: her Telegram mesajı tek asistan oturumuna gider (bkz. bot.py
`yonlendir`). Bu sınıf yalnız botun kendi ürettiği mesajları (Çalıştır çıktısı, onay/tam yetki yanıtı) bir oturuma
teslim ederken kaynağı taşımak için kalır.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Karar:
    hedef: str  # oturum kimliği
    olasilik: float
    kaynak: str  # "komut", "onay", ... (yalnız günlükte)
