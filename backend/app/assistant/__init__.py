"""Model Builder Assistant — automasi terjadwal Downloader (DB livestream) -> Trimmer (analisis AI).

* ``store``   : konfigurasi + status (JSON di ``data/assistant``) dan override parameter AI per batch
* ``service`` : penjadwal, satu siklus automasi, hook unduhan selesai, ringkasan status
* ``router``  : endpoint ``/api/assistant/...``
"""
