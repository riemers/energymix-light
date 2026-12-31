# Energymix Light

Home Assistant add-on die alleen de **grote stroomverbruikers** in kaart brengt (kachels, boilers, oven), op basis van het vermogen op L1, L2 en L3. Geen accu, geen prijzen, niets in te stellen als de fases vanzelf gevonden worden.

## Installeren

1. Instellingen → Add-ons → Add-on Store → ⋮ → **Repositories**
2. Voeg `https://github.com/riemers/energymix-light` toe
3. Installeer **Grote verbruikers** en start hem

Gebruik en uitleg: [DOCS.md](energymix_light/DOCS.md).

## Ontwikkelen

```bash
pip install -r energymix_light/requirements.txt -r energymix_light/requirements-dev.txt
pytest
cd energymix_light/app
HA_URL=http://homeassistant.local:8123 HA_TOKEN=... DB_PATH=dev.db python -m energymix_light   # http://localhost:8099
```

`detector.py` (stappen en aan/uit), `mapping.py` (groeperen en gokken), `teach.py` (inleren) en `sources.py` (fases vinden) zijn puur en los te testen. Verander je de herkenning, hoog dan `ALGO` in `engine.py` op: de geschiedenis wordt dan opnieuw bekeken.
